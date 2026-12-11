# SPDX-License-Identifier: CPAL-1.0
# Copyright (c) 2026 Blaine Bouvier. See LICENSE.
"""Opt-in integration against installed REA; never install or run a target.

Set REA_COMMAND to an installed executable command, for example an absolute
node_modules/.bin/rea path. Arguments are parsed with shlex, never a shell.
Only the tiny authored fixture is inspected. No provider, registration, model,
or proprietary license is installed. This is separate from mocked boundary tests.
"""
import hashlib
import json
import os
from pathlib import Path
import shlex
import subprocess
import tempfile
import unittest

from qlcore.rea import load_config, run_request, TESTED_REA_VERSION

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests/fixtures/rea"


@unittest.skipUnless(os.environ.get("REA_COMMAND"),
                     "set REA_COMMAND to an installed REA for live integration; tests never install it")
class ReaLiveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        command = shlex.split(os.environ["REA_COMMAND"])
        if not command:
            raise ValueError("REA_COMMAND must name an installed executable")
        cls.temporary = tempfile.TemporaryDirectory(prefix="ziggy-rea-live-")
        cls.addClassCleanup(cls.temporary.cleanup)
        directory = Path(cls.temporary.name).resolve()
        config_file = directory / "rea.json"
        config_file.write_text(json.dumps({
            "schema": 1, "command": command, "analysis_root": str(FIXTURE),
            "work_root": str(directory / "work"),
            "evidence_root": str(directory / "evidence"),
            "timeout_seconds": 30, "javascript_timeout_ms": 15000,
            "javascript_heap_mb": 128, "javascript_max_nodes": 512,
            "max_target_bytes": 1048576, "max_target_files": 10,
            "max_output_bytes": 1048576, "max_evidence_bytes": 1048576,
            "max_summary_chars": 4096, "allowed_providers": [],
        }), encoding="utf-8")
        cls.config = load_config(config_file)
        cls.version = subprocess.run([*command, "--version"], text=True,
                                     capture_output=True, check=True, timeout=15).stdout.strip()
        purpose = "Verify static evidence on the synthetic Quantum Leap fixture, not production code."
        cls.inspection = run_request(cls.config, {
            "action": "inspect_artifact", "purpose": purpose, "target": "."})
        cls.javascript = run_request(cls.config, {
            "action": "analyze_javascript", "purpose": purpose, "target": "."})
        cls.doctor = run_request(cls.config, {
            "action": "doctor", "purpose": "Observe REA readiness without installing providers or changing registration."})

    def assert_capture(self, result):
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["exit_code"], 0)
        self.assertIs(result["capture_complete"], True)
        self.assertIs(result["target_unchanged"], True)
        self.assertIsNone(result["analysis_complete"])
        for item in result["artifacts"].values():
            path = Path(item["path"])
            self.assertEqual(path.stat().st_size, item["bytes"])
            self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), item["sha256"])

    def test_actual_package_version(self):
        self.assertEqual(self.version, TESTED_REA_VERSION)

    def test_artifact_inspection_preserves_identity_and_unknowns(self):
        self.assert_capture(self.inspection)
        output = json.loads(Path(self.inspection["artifacts"]["stdout"]["path"]).read_text())
        summary = output["summary"]
        self.assertEqual(summary["normalized_result"]["parent_operation"], "inspect_artifact")
        self.assertEqual(Path(summary["subject"]["local_path"]), FIXTURE)
        self.assertTrue(summary["subject"]["identity"]["sha256"])
        self.assertTrue(summary["normalized_result"]["unknowns"])
        self.assertTrue(summary["limitations"])

    def test_javascript_recovers_credit_function_and_source_locations(self):
        self.assert_capture(self.javascript)
        bundle = json.loads(Path(self.javascript["artifacts"]["evidence"]["path"]).read_text())
        record = next(r for r in bundle["records"] if r["operation"] == "analyze_javascript_application")
        graph = record["normalized_result"]["semantic_graph"]
        source = FIXTURE / "quantum-leap-client.js"
        expected_hash = hashlib.sha256(source.read_bytes()).hexdigest()
        nodes = graph["nodes"]
        credit = next(n for n in nodes if n["kind"] == "literal" and n["properties"].get("value") == 262144)
        function = next(n for n in nodes if n["kind"] == "function" and n["label"] == "canSendQLBytes")
        comparison = next(n for n in nodes if n["properties"].get("operator") == "<=")
        for node in (credit, function, comparison):
            self.assertEqual(node["identity"]["artifact_sha256"], expected_hash)
            self.assertEqual(node["identity"]["module_path"], source.name)
            location = node["evidence"]["location"]
            self.assertIs(location["available"], True)
            self.assertEqual(location["value"]["source"], source.name)
        lines = source.read_text().splitlines()
        credit_line = next(i for i, text in enumerate(lines, 1) if "const QL_STREAM_CREDIT =" in text)
        compare_line = next(i for i, text in enumerate(lines, 1) if "return nextBytes <=" in text)
        self.assertEqual(credit["identity"]["source_range"]["start"]["line"], credit_line)
        self.assertEqual(comparison["identity"]["source_range"]["start"]["line"], compare_line)
        self.assertTrue(graph["unknowns"])
        self.assertTrue(record["limitations"])
        # This asserts observed syntax, not a claimed automatic bug diagnosis.

    def test_retained_evidence_supports_bounded_hash_bound_pages(self):
        page = run_request(self.config, {
            "action": "evidence_read", "purpose": "Read the first bounded page of retained fixture evidence.",
            "run_id": self.javascript["run_id"], "file": "evidence", "offset": 0, "limit": 1024,
        })
        self.assertEqual(page["status"], "evidence_page")
        self.assertEqual(page["next_offset"], 1024)
        self.assertIs(page["eof"], False)
        self.assertIs(page["whole_file_in_page"], False)
        self.assertEqual(page["artifact"]["sha256"], self.javascript["artifacts"]["evidence"]["sha256"])

    def test_doctor_status_does_not_block_static_analysis(self):
        self.assertIs(self.doctor["capture_complete"], True)
        self.assertIn(self.doctor["status"], ("ok", "tool_failed"))
        output = json.loads(Path(self.doctor["artifacts"]["stdout"]["path"]).read_text())
        self.assertIsInstance(output["healthy"], bool)
        self.assertIsInstance(output["checks"], list)
        # Installed optional providers/registrations vary by machine. The
        # observed doctor exit code remains distinct from static tool success.
        self.assertEqual(self.doctor["status"], "ok" if self.doctor["exit_code"] == 0 else "tool_failed")
        self.assertEqual(self.javascript["status"], "ok")


if __name__ == "__main__":
    unittest.main()
