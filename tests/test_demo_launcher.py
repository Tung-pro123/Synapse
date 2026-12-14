from contextlib import closing
import os
from pathlib import Path
import subprocess
import sqlite3
import sys
from tempfile import TemporaryDirectory
import unittest


class DemoLauncherTests(unittest.TestCase):
    def test_prepare_creates_independent_databases_and_refuses_reuse(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            existing = root / "current.sqlite3"
            existing.write_text("existing", encoding="utf-8")
            env = {**os.environ, "SYNAPSE_DASHBOARD_DB": str(existing)}

            def launch(run_id):
                return subprocess.run(
                    [sys.executable, "-m", "scripts.synapse_demo", "--root", tmp,
                     "--run-id", run_id, "--prepare-only"],
                    env=env, capture_output=True, text=True, encoding="utf-8",
                )

            for run_id in ("first", "second"):
                result = launch(run_id)
                self.assertEqual(result.returncode, 0, result.stderr)
                with closing(sqlite3.connect(root / run_id / "dashboard.sqlite3")) as db:
                    self.assertEqual(
                        db.execute("SELECT role,count(*) FROM users GROUP BY role ORDER BY role").fetchall(),
                        [("operator", 1), ("viewer", 2)],
                    )
                self.assertTrue((root / run_id / "kb" / "films.json").is_file())
            self.assertNotEqual(launch("first").returncode, 0)
            self.assertEqual(existing.read_text(encoding="utf-8"), "existing")
