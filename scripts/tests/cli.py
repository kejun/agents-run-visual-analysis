"""Exercise the public shell entry point with real inputs and isolated outputs."""

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
EXAMPLE = ROOT / "scripts" / "example"
TIMELINE = EXAMPLE / "timeline.f37d00ed.md"
META = EXAMPLE / "meta.f37d00ed.json"
CONTRACT = EXAMPLE / "input.f37d00ed.json"
EVENTS = EXAMPLE / "fixture-events.jsonl"


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


class TestCLI(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(prefix="agent-run cli ")
        self.addCleanup(scratch.cleanup)
        self.directory = Path(scratch.name)
        self.html = self.directory / "report.html"
        self.contract = self.directory / "report.contract.json"
        self.qa = self.directory / "report.qa.json"

    def run_report(self, *args, success=True, env=None):
        result = subprocess.run(
            [str(ROOT / "scripts" / "run.sh"), "--out", str(self.html), *map(str, args)],
            cwd=ROOT,
            env={**os.environ, "PYTHON": sys.executable, **(env or {})},
            capture_output=True,
            text=True,
            timeout=45,
        )
        self.assertEqual(result.returncode == 0, success, result.stdout + result.stderr)
        return result

    def test_documented_timeline_command(self):
        self.run_report("--timeline", TIMELINE, "--meta", META, "--date", "2026-11-20", "--tz", "+08:00")
        doc = read_json(self.contract)
        qa = read_json(self.qa)
        self.assertEqual(doc["run"]["id"], "f37d00ed")
        self.assertEqual(doc["run"]["startedAt"], "2026-11-20T17:10:33.187+08:00")
        self.assertEqual(len(doc["requests"]), 83)
        self.assertTrue(self.html.read_text(encoding="utf-8").startswith("<!DOCTYPE html>"))
        self.assertEqual(qa["svgCount"], 10)
        self.assertEqual(qa["fails"], [])
        self.assertIn(qa["mode"], ("browser", "static"))
        self.assertEqual(qa["status"], {"browser": "passed", "static": "degraded"}[qa["mode"]])

    def test_negative_timezone_and_explicitly_skipped_qa(self):
        self.run_report(
            "--timeline", TIMELINE, "--meta", META, "--date", "2026-11-20", "--tz", "-05:00", "--skip-qa"
        )
        self.assertEqual(read_json(self.contract)["run"]["startedAt"], "2026-11-20T17:10:33.187-05:00")
        qa = read_json(self.qa)
        self.assertEqual((qa["mode"], qa["status"]), ("skipped", "skipped"))

    def test_epoch_timestamp_preserved_with_and_without_calendar_date(self):
        start = datetime(2025, 11, 20, 9, 10, 33, 187000, tzinfo=timezone.utc)
        for calendar_args in ((), ("--date", "2026-11-20", "--tz", "+08:00")):
            with self.subTest(calendar_args=calendar_args):
                self.run_report("--events", EVENTS, *calendar_args, "--skip-qa")
                run = read_json(self.contract)["run"]
                started = datetime.fromisoformat(run["startedAt"])
                ended = datetime.fromisoformat(run["endedAt"])
                self.assertEqual(started, start)
                self.assertAlmostEqual((ended - started).total_seconds(), 60.300, places=3)

    def test_epoch_milliseconds_iso_and_clock_inputs(self):
        source = [json.loads(line) for line in EVENTS.read_text(encoding="utf-8").splitlines()]
        india_offset = timezone(timedelta(hours=5, minutes=30))
        format_cases = {
            "epoch milliseconds": (lambda value: value.timestamp() * 1000, (), "2025-11-20T09:10:33.187+00:00"),
            "ISO offset": (
                lambda value: value.astimezone(india_offset).isoformat(timespec="milliseconds"),
                ("--date", "2026-11-20"),
                "2025-11-20T14:40:33.187+05:30",
            ),
            "pure clock": (
                lambda value: value.strftime("%H:%M:%S.%f")[:-3],
                ("--date", "2026-11-20", "--tz", "-05:00"),
                "2026-11-20T09:10:33.187-05:00",
            ),
            "pure clock without date": (lambda value: value.strftime("%H:%M:%S.%f")[:-3], (), None),
        }
        sample = self.directory / "events.jsonl"
        for name, (encode, extra, expected) in format_cases.items():
            with self.subTest(name=name):
                events = [
                    {**event, "ts": encode(datetime.fromtimestamp(event["ts"], timezone.utc))}
                    for event in source
                ]
                sample.write_text("\n".join(map(json.dumps, events)), encoding="utf-8")
                self.run_report("--events", sample, *extra, "--skip-qa")
                run = read_json(self.contract)["run"]
                self.assertEqual(run["startedAt"], expected)
                self.assertAlmostEqual(run["spanSeconds"], 60.300, places=3)

    def test_rejects_clock_and_absolute_times_in_one_stream(self):
        events = EVENTS.read_text(encoding="utf-8").splitlines()
        first = json.loads(events[0])
        events[0] = json.dumps({**first, "ts": "09:10:33.187"})
        sample = self.directory / "ambiguous.jsonl"
        sample.write_text("\n".join(events), encoding="utf-8")
        self.run_report("--events", sample, "--date", "2025-11-20", "--skip-qa", success=False)
        self.assertFalse(self.html.exists())

    def test_rejects_input_output_collision_and_allows_separate_workdir(self):
        shutil.copyfile(CONTRACT, self.contract)
        original = self.contract.read_bytes()
        for sidecar_args in ((), ("--meta", META)):
            with self.subTest(sidecar_args=sidecar_args):
                self.run_report("--contract", self.contract, *sidecar_args, "--skip-qa", success=False)
                self.assertEqual(self.contract.read_bytes(), original)
                self.assertFalse(self.html.exists())
        analysis = self.directory / "analysis files"
        self.run_report("--contract", self.contract, "--meta", META, "--workdir", analysis, "--skip-qa")
        self.assertTrue(self.html.is_file())
        self.assertTrue((analysis / self.contract.name).is_file())
        self.assertTrue((analysis / self.qa.name).is_file())
        self.assertEqual(self.contract.read_bytes(), original)

    def test_sidecar_can_merge_into_contract_without_optional_metadata(self):
        contract = self.directory / "no-meta.json"
        source = read_json(CONTRACT)
        del source["meta"]
        contract.write_text(json.dumps(source), encoding="utf-8")
        sidecar = self.directory / "title.json"
        sidecar.write_text(json.dumps({"run": {"title": "Analysis from sparse input"}}), encoding="utf-8")
        self.run_report("--contract", contract, "--meta", sidecar, "--skip-qa")
        self.assertEqual(read_json(self.contract)["run"]["title"], "Analysis from sparse input")
        self.assertNotIn("meta", read_json(contract))

    def test_unverified_output_does_not_replace_previously_verified_files(self):
        saved = b"previous successful output\n"
        for existing in (self.html, self.contract, self.qa):
            existing.write_bytes(saved)
        selfcheck = self.directory / "failed_self_check.py"
        selfcheck.write_text("raise SystemExit(1)\n", encoding="utf-8")
        self.run_report("--contract", CONTRACT, success=False, env={"SELFCHECK": str(selfcheck)})
        for existing in (self.html, self.contract, self.qa):
            self.assertEqual(existing.read_bytes(), saved)

    def test_replacing_existing_outputs_preserves_access_modes(self):
        outputs = (self.html, self.contract, self.qa)
        for existing in outputs:
            existing.touch(mode=0o600)
        self.run_report("--contract", CONTRACT, "--skip-qa")
        for updated in outputs:
            self.assertEqual(updated.stat().st_mode & 0o777, 0o600)

    def test_forced_invalid_report_is_marked_diagnostic(self):
        invalid = self.directory / "invalid.json"
        invalid.write_text(json.dumps({**read_json(CONTRACT), "unexpected": True}), encoding="utf-8")
        self.run_report("--contract", invalid, "--force", "--skip-qa")
        qa = read_json(self.qa)
        self.assertEqual((qa["mode"], qa["status"]), ("skipped", "diagnostic"))
        self.assertIn("校验未通过", self.html.read_text(encoding="utf-8"))

    def test_browser_requirement_and_skip_cannot_be_combined(self):
        self.run_report("--contract", CONTRACT, "--require-browser", "--skip-qa", success=False)
        self.assertFalse(self.html.exists())

    def test_meet_browser_requirement_or_fail_without_publishing(self):
        self.run_report(
            "--contract", CONTRACT, "--require-browser", success=False,
            env={"PLAYWRIGHT_BROWSERS_PATH": str(self.directory / "uninstalled-browser")},
        )
        self.assertFalse(self.html.exists())
        self.assertFalse(self.qa.exists())


if __name__ == "__main__":
    unittest.main()
