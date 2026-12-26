"""Deployment checks that need neither Docker nor any installed credentials."""

import json
import re
from pathlib import Path

from fastapi.testclient import TestClient
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware
import yaml

from processlab.access import create_credentials

ROOT = Path(__file__).resolve().parents[1]
DEPLOY = ROOT / "deploy"


def test_build_locks_match_source_dependencies():
    lines = (DEPLOY / "wheels.lock").read_text().splitlines()
    specs = [line for line in lines if not line.startswith("#")]
    assert [s.split()[0] for s in specs] == (
        ROOT / "requirements.lock"
    ).read_text().splitlines()
    assert all(
        re.fullmatch(r"[\w.-]+==[\d.]+( --hash=sha256:[a-f0-9]{64})+", s) for s in specs
    )
    packages = json.loads((ROOT / "web/package-lock.json").read_text())["packages"]
    for name, package in packages.items():
        if name:
            assert package["resolved"].startswith("https://registry.npmjs.org/")
            assert package["integrity"].startswith("sha512-")


def test_only_tls_listener_is_published_and_secret_mounts_are_disjoint():
    services = yaml.safe_load((DEPLOY / "compose.yaml").read_text())["services"]
    app, proxy = services["app"], services["proxy"]
    assert app["ports"] == ["127.0.0.1:8443:8443"]
    assert proxy["network_mode"] == "service:app" and "ports" not in proxy
    assert app["user"] == "10001:10001" and proxy["user"] == "10002:10002"
    assert "runtime:/app/.runtime" in app["volumes"]
    for service in (app, proxy):
        assert service["read_only"] and service["cap_drop"] == ["ALL"]
        mounts = [v for v in service["volumes"] if isinstance(v, dict)]
        assert all(m["read_only"] and not m["bind"]["create_host_path"] for m in mounts)
        paths = {Path(m["target"]).name for m in mounts}
        if service is app:
            assert paths == {"drivewatch.json"}
        else:
            assert paths == {"privkey.pem", "fullchain.pem", "nginx.conf"}
    nginx = (DEPLOY / "nginx.conf").read_text()
    assert "proxy_set_header X-Forwarded-Proto https;" in nginx
    assert "proxy_set_header X-Forwarded-For $remote_addr;" in nginx
    assert "proxy_set_header Host $http_host;" in nginx
    assert "proxy_set_header Origin $http_origin;" in nginx


def test_uvicorn_obeys_only_the_configured_proxy(tmp_path, monkeypatch):
    file = tmp_path / "users.json"
    credentials = create_credentials(file)
    monkeypatch.setenv("DRIVEWATCH_ENV", "controlled")
    monkeypatch.setenv("DRIVEWATCH_AUTH_FILE", str(file))
    monkeypatch.setenv("PROCESS_DB", str(tmp_path / "test.sqlite3"))
    monkeypatch.setenv("PROCESS_WATCH_SECONDS", "0")
    from processlab.server import create_app

    dockerfile = (ROOT / "Dockerfile").read_text()
    trusted = re.search(r"--forwarded-allow-ips=([^\s]+)", dockerfile)[1]
    assert trusted == "127.0.0.1"
    assert "--host 127.0.0.1 --port 8731 --workers 1 --proxy-headers" in dockerfile
    app = ProxyHeadersMiddleware(create_app(), trusted_hosts=trusted)
    origin = "https://drivewatch.test:8443"
    auth = ("operator", credentials["operator"])
    headers = {"X-Forwarded-Proto": "https", "Origin": origin}
    for peer, status in (("192.0.2.4", 403), ("127.0.0.1", 200)):
        with TestClient(
            app, client=(peer, 3000), base_url="http://drivewatch.test:8443"
        ) as client:
            assert client.get("/health/live").json() == {"status": "live"}
            assert client.get("/metrics", auth=auth).status_code == 403
            assert (
                client.get("/metrics", auth=auth, headers=headers).status_code == status
            )
            response = client.post("/api/advance", auth=auth, headers=headers)
            assert response.status_code == status
            if status == 200:
                assert response.json()["tick"] == 1
