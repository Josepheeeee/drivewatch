"""A real staged handover, two pinned versions and rejection of partial inputs."""

import csv
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys

from fastapi.testclient import TestClient
import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/publish_shift.py"
spec = importlib.util.spec_from_file_location("publish_shift", SCRIPT)
shift = importlib.util.module_from_spec(spec)
spec.loader.exec_module(shift)


def _run(*args, ok=True):
    result = subprocess.run([sys.executable, "-B", str(SCRIPT), *args],
                            capture_output=True, text=True, timeout=60)
    if not ok:
        assert result.returncode != 0
        return result.stderr
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


@pytest.fixture(scope="module")
def published(tmp_path_factory):
    base = tmp_path_factory.mktemp("handover")
    source, target = base / "incoming", base / "released"
    (source / "ledger").mkdir(parents=True)
    for name in shift.MONITOR:
        shutil.copyfile(ROOT / "demo-data" / name, source / name)
    for file in (ROOT / "data/large-ledger").glob("*.csv"):
        shutil.copyfile(file, source / "ledger" / file.name)
    shutil.copyfile(ROOT / "data/large-referrals.csv", source / "referrals.csv")
    digest = _run("digest", source)
    info = json.loads(_run("publish", source, target, "--expected", digest))
    assert info["sha256"] == digest and not info["reused"]
    return source, target, info


@pytest.fixture
def isolated(tmp_path, published):
    source, target, info = published
    incoming = shutil.copytree(source, tmp_path / "incoming")
    out = shutil.copytree(target, tmp_path / "releases")
    return incoming, out, info["sha256"]


def test_verified_replay_includes_every_tick_and_reuses_original_version(published):
    source, target, info = published
    batch = Path(info["path"])
    assert batch.parent == target.resolve() / "versions"
    assert info["line_windows"] == 120 and info["replay_frames"] == 49
    assert (info["replay_completed"], info["replay_defects"]) == (2957, 87)
    assert (info["jobs"], info["postings"], info["referrals"]) == (2748, 2746, 2)
    assert info["review_items_at_start"] == 9
    stamps = [(path.stat().st_ino, path.stat().st_mtime_ns)
              for path in (target / "CURRENT", batch / "units.csv")]
    check = json.loads(_run("verify", target, "--expected", info["sha256"]))
    second = json.loads(_run("publish", source, target))
    assert check == second == {**info, "reused": True}
    assert stamps == [(path.stat().st_ino, path.stat().st_mtime_ns)
                      for path in (target / "CURRENT", batch / "units.csv")]


def test_bad_source_keeps_last_release_and_refuses_reuse_of_corrupt_target(isolated):
    source, target, key = isolated
    pointer = target / "CURRENT"
    version = target / "versions" / key
    assert "摘要不符" in _run("publish", source, target, "--expected", "0" * 64, ok=False)
    (source / "ledger/postings.csv").unlink()
    with pytest.raises(ValueError, match="postings.csv 缺失"):
        shift.publish(source, target)
    (source / "ledger/postings.csv").symlink_to(version / "ledger/postings.csv")
    with pytest.raises(ValueError, match="符号链接"):
        shift.publish(source, target)
    (source / "ledger/postings.csv").unlink()
    shutil.copyfile(version / "ledger/postings.csv", source / "ledger/postings.csv")
    assert pointer.read_text().strip() == key and shift.inventory(version)["sha256"] == key
    with (version / "devices.csv").open("ab") as stream:
        stream.write(b"\n")
    with pytest.raises(ValueError, match="版本摘要不符"):
        shift.publish(source, target)
    with pytest.raises(ValueError, match="版本摘要不符"):
        shift.verify(target)


@pytest.mark.parametrize("bad", ["gap", "cross_day", "budget_day", "bad_amount", "late_referral"])
def test_invalid_shifts_never_replace_current(isolated, bad):
    source, target, key = isolated
    if bad == "gap":
        for name in shift.MONITOR:
            path = source / name
            with path.open(encoding="utf-8-sig") as f:
                records = list(csv.reader(f))
            with path.open("w", encoding="utf-8", newline="") as f:
                csv.writer(f).writerows([r for r in records if r[1:3] != ["37", "L02"]])
    elif bad in ("cross_day", "budget_day"):
        path = source / ("plans.csv" if bad == "cross_day" else "ledger/budget.csv")
        path.write_bytes(path.read_bytes().replace(b"2026-05-29", b"2026-05-30", 1))
    elif bad == "bad_amount":
        file = source / "ledger/postings.csv"
        rows = file.read_text().splitlines()
        prefix, value = rows[-1].rsplit(",", 1)
        rows[-1] = prefix + "," + str(int(value) + 1)
        file.write_text("\n".join(rows) + "\n")
    else:
        with (source / "referrals.csv").open("a") as stream:
            stream.write("48,L01,quality,NO-SUCH-DRIVE,JC-7588,HD-3588\n")
    with pytest.raises(ValueError):
        shift.publish(source, target)
    assert (target / "CURRENT").read_text().strip() == key
    assert {p.name for p in (target / "versions").iterdir()} == {key}
    assert not list(target.glob(".staging-*"))


def test_failure_between_new_directory_and_pointer_keeps_last_version(isolated, monkeypatch):
    source, target, key = isolated
    (source / "referrals.csv").unlink()
    before = (target / "CURRENT").read_bytes()

    def interrupt(*args):
        raise OSError("test interruption")

    monkeypatch.setattr(shift.os, "replace", interrupt)
    with pytest.raises(OSError, match="test interruption"):
        shift.publish(source, target)
    assert (target / "CURRENT").read_bytes() == before
    assert shift.inventory(target / "versions" / key)["sha256"] == key


def test_new_version_preserves_pinned_inputs_and_separates_review_versions(isolated, monkeypatch, tmp_path):
    source, target, key = isolated
    old_version = target / "versions" / key
    for name in ("PROCESS_WATCH_SECONDS", "PROCESS_MODEL", "DRIVEWATCH_AUTH_FILE", "DRIVEWATCH_ENV"):
        monkeypatch.delenv(name, raising=False)
    for name, value in shift.environment(old_version).items():
        monkeypatch.setenv(name, value)
    db = tmp_path / "isolated.sqlite3"
    monkeypatch.setenv("PROCESS_DB", str(db))
    from processlab.server import create_app

    with TestClient(create_app(db)) as client:
        first = client.get("/api/dashboard").json()["report"]
        assert len(first["links"]) == 2
        item = first["reviews"][-1]
        review = dict(id=item["id"], version=0, tick=0, state="follow_up", note="复核原始凭证")
        assert client.post("/api/review", json=review).status_code == 200
        (source / "referrals.csv").unlink()
        new = json.loads(_run("publish", source, target))
        assert new["sha256"] != key and new["referrals"] == 0
        assert (target / "CURRENT").read_text().strip() == new["sha256"]
        assert shift.inventory(old_version)["sha256"] == key
        pinned = client.get("/api/dashboard").json()["report"]
        assert pinned["dataset_id"] == first["dataset_id"]
        assert pinned["reviews"][-1]["version"] == 1

    for name, value in new["env"].items():
        monkeypatch.setenv(name, value)
    with TestClient(create_app(db)) as client:
        latest = client.get("/api/dashboard").json()["report"]
        assert latest["dataset_id"] == new["dataset_id"] != first["dataset_id"]
        assert latest["links"] == [] and latest["id"] == new["first_report"]
        assert not {r["id"] for r in first["reviews"]}.intersection(r["id"] for r in latest["reviews"])
        assert all(r["version"] == 0 for r in latest["reviews"])
        assert client.post("/api/review", json=review).status_code == 409


def test_reject_builtin_locations_and_detect_copy_race(isolated, monkeypatch):
    source, target, key = isolated
    with pytest.raises(ValueError, match="独立发布目录"):
        shift.publish(source, ROOT / "data")
    with pytest.raises(ValueError, match="相同或嵌套"):
        shift.publish(source, source / "versions")
    (source / "referrals.csv").unlink()
    orig = shift.shutil.copyfileobj

    def mutate(src, dst):
        orig(src, dst)
        if Path(src.name).name == "plans.csv":
            with (source / "units.csv").open("ab") as stream:
                stream.write(b"\n")

    monkeypatch.setattr(shift.shutil, "copyfileobj", mutate)
    with pytest.raises(ValueError, match="复制期间"):
        shift.publish(source, target)
    assert (target / "CURRENT").read_text().strip() == key
