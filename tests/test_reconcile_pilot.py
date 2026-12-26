"""Run the v3 cross-check without application packages or a working-directory dependency."""

import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]


class ReconcilePilot(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name)

    def run_script(self, *args):
        return subprocess.run(
            [
                sys.executable,
                "-I",
                "-S",
                "-B",
                str(ROOT / "scripts/reconcile_pilot.py"),
                *args,
            ],
            cwd=self.data,
            capture_output=True,
            text=True,
            timeout=10,
        )

    def test_all_postings_and_budget_boundaries(self):
        proc = self.run_script()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        doc = json.loads(proc.stdout)
        self.assertTrue(doc["ok"] and doc["synthetic"])
        self.assertEqual(
            doc["counts"],
            dict(
                jobs=2748,
                first_jobs=2652,
                approved_rework=96,
                postings=2746,
                posted_drives=2650,
                delayed=806,
                delay_days={"0": 1940, "1": 525, "2": 218, "3": 63},
                verified_csv=7,
            ),
        )
        self.assertEqual(
            doc["ledger"],
            dict(
                labor="47313.41",
                material="36763.81",
                equipment="20984.07",
                booked="105061.29",
                other="37051.44",
                spent="142112.73",
                budget="156000.00",
                balance="13887.27",
            ),
        )
        self.assertEqual(doc["unposted"], {"JC-7590": "51.75", "JC-7629": "57.16"})
        self.assertEqual(
            [
                (r["job"], r["posted"], r["pending"], r["submitted"], r["expected"])
                for r in doc["referrals"]
            ],
            [
                ("JC-7588", "37.84", "IMP-871", "37.84", "37.84"),
                ("JC-7627", "36.54", "MAT-872", "13.08", "13.93"),
            ],
        )
        self.assertEqual(
            doc["counterfactuals"],
            {
                "posting_date_rate": dict(
                    changed_postings=53, net_minus_booked="67.09"
                ),
                "round_after_sum": dict(changed_postings=625, net_minus_booked="-1.87"),
                "half_even_by_component": dict(
                    changed_postings=281, net_minus_booked="-2.89"
                ),
            },
        )
        self.assertEqual(
            doc["plan"],
            dict(
                units=320,
                old_price="40.27",
                old_material="13.93",
                price="45.00",
                material="18.66",
                old_forecast="154999.13",
                old_headroom="1000.87",
                forecast="156512.73",
                delta="1513.60",
                overrun="512.73",
                ceiling="43.39",
                at_ceiling_left="2.47",
                next_cent_overrun="0.73",
                capacity=308,
                at_capacity_left="27.27",
                next_drive_overrun="17.73",
            ),
        )
        self.assertEqual(
            doc["if_unposted_additional_to_plan"],
            dict(
                reserve="108.91",
                forecast="156621.64",
                overrun="621.64",
                ceiling="43.05",
            ),
        )
        self.assertFalse(list(self.data.iterdir()))

    def change(self, name, before, after, refresh=True):
        source = ROOT / "data"
        ledger = shutil.copytree(source / "large-ledger", self.data / "large-ledger")
        shutil.copyfile(
            source / "large-referrals.csv", self.data / "large-referrals.csv"
        )
        file = ledger / name
        raw = file.read_bytes()
        self.assertEqual(raw.count(before), 1)
        file.write_bytes(raw.replace(before, after))
        if refresh:
            # A consistent file digest must not hide an accounting error.
            path = ledger / "manifest.json"
            meta = json.loads(path.read_text())
            meta["sha256"][name] = hashlib.sha256(file.read_bytes()).hexdigest()
            path.write_text(json.dumps(meta))

    def failure(self, match):
        proc = self.run_script("--data", str(self.data))
        self.assertNotEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout, "")
        doc = json.loads(proc.stderr)
        self.assertFalse(doc["ok"])
        self.assertIn(match, doc["error"])

    def test_cent_error_with_updated_digest(self):
        row = b"GL-7588,JC-7588,2026-05-29,3784"
        self.change("postings.csv", row, row[:-1] + b"5")
        self.failure("JC-7588")

    def test_unposted_minutes_count_toward_reserve(self):
        row = b"JC-7590,HD-3590,2026-05-29,L01,18,19"
        self.change("jobs.csv", row, row[:-1] + b"8")
        self.failure("未过账")

    def test_missing_input_stops(self):
        self.failure("budget.csv")

    def test_digest_checks_unrelated_pending_receipts(self):
        self.change("pending.csv", b"IMP-878", b"IMP-888", refresh=False)
        self.failure("SHA-256")


if __name__ == "__main__":
    unittest.main()
