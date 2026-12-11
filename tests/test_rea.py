# SPDX-License-Identifier: CPAL-1.0
# Copyright (c) 2026 Blaine Bouvier. See LICENSE.
"""Broker boundary tests; fixture subprocesses are not claims about REA providers."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

from qlcore.rea import load_config, project, read_json, run_request, validate_request


FIXTURE = r'''
import json, pathlib, sys, time
a = sys.argv[1:]
command = a[0]
target = pathlib.Path(a[1]) if command != "doctor" else None
if target is not None and target.name == "slow.bin":
    print('{"started":true}', flush=True)
    time.sleep(10)
if target is not None and target.name == "large.bin":
    sys.stdout.write("x" * 1000000)
    sys.stdout.flush()
    time.sleep(10)
if target is not None and target.name == "changed.bin":
    target.write_bytes(b"changed by defective provider")
if command == "doctor" and "--provider" in a:
    print(json.dumps({"healthy": False, "code": "provider_unavailable", "limitations": ["not installed"]}))
    raise SystemExit(1)
if "--evidence_output" in a:
    p = pathlib.Path(a[a.index("--evidence_output") + 1])
    p.write_text(json.dumps({"records": [{"complete_text": "verified fixture bytes", "limitations": ["fixture only"]}]}))
print(json.dumps({"ok": True, "argv": a, "normalized_result": {"observation": "fixture", "limitations": ["static evidence only"]}}))
'''


class RequestTests(unittest.TestCase):
    def test_shapes_are_pure_and_do_not_require_paths(self):
        request = validate_request({"action": "analyze_javascript", "purpose": "Inspect QCS adapter", "target": "missing-app", "source_paths": ["src/main.js"]})
        self.assertEqual(request["target"], "missing-app")
        self.assertEqual(validate_request({"action": "evidence_read", "purpose": "Check QL evidence", "run_id": "a" * 32, "file": "evidence"})["limit"], 4096)

    def test_authority_and_type_rejections(self):
        base = {"action": "inspect_artifact", "purpose": "Inspect QL release", "target": "release.bin"}
        cases = [
            {**base, "action": "execute"}, {**base, "command": "rm -rf /"},
            {**base, "target": "../secret"}, {**base, "target": "/etc/passwd"},
            {**base, "target": "https://example.com/model"}, {**base, "target": "~/.ssh"},
            {**base, "target": ""}, {**base, "purpose": ""},
            {**base, "target": "x\n--install"},
            {"action": "analyze_javascript", "purpose": "Inspect QCS adapter", "target": "app", "source_paths": ["--evidence_output=/tmp/escape.json"]},
            {"action": "analyze_javascript", "purpose": "Inspect QCS adapter", "target": "app", "source_paths": ["--provider"]},
            {"action": "decompile", "purpose": "Inspect QL parser", "target": "ql", "function": "--install", "provider": "ghidra"},
            {"action": "decompile", "purpose": "Inspect QL parser", "target": "ql", "function": "main", "provider": []},
            {"action": "doctor", "purpose": "Inspect QL readiness", "provider": []},
            {"action": "evidence_read", "purpose": "Read QL evidence", "run_id": "a" * 32, "file": "stdout", "offset": True},
        ]
        for request in cases:
            with self.subTest(request=request), self.assertRaises(ValueError):
                validate_request(request)

    def test_projection_preserves_valid_json_and_marks_omissions(self):
        result = project({"normalized_result": {"rows": ["x" * 1000] * 1000}, "limitations": ["partial source coverage"]}, 512)
        self.assertTrue(result["is_projection"])
        self.assertTrue(result["omitted_paths"])
        self.assertLessEqual(len(json.dumps(result, ensure_ascii=False)), 512)


class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name).resolve()
        self.analysis = self.root / "analysis"
        self.analysis.mkdir(mode=0o700)
        self.script = self.root / "fixture.py"
        self.script.write_text(FIXTURE)
        self.config_path = self.root / "config.json"
        self.config = {"schema": 1, "command": [sys.executable, str(self.script)],
                       "analysis_root": str(self.analysis), "work_root": str(self.root / "work"),
                       "evidence_root": str(self.root / "evidence")}
        self.config_path.write_text(json.dumps(self.config))
        (self.analysis / "ql.bin").write_bytes(b"Quantum Leap test artifact")

    def tearDown(self):
        self.temporary.cleanup()

    def cfg(self, **updates):
        self.config_path.write_text(json.dumps({**self.config, **updates}))
        return load_config(self.config_path)

    def request(self, action="inspect_artifact", target="ql.bin", **extra):
        return {"action": action, "purpose": "Diagnose Quantum Leap fixture", "target": target, **extra}

    def test_retains_full_evidence_and_validated_page(self):
        cfg = self.cfg()
        result = run_request(cfg, self.request())
        self.assertEqual(result["status"], "ok")
        self.assertTrue(result["capture_complete"])
        self.assertIsNone(result["analysis_complete"])
        self.assertTrue(result["target_unchanged"])
        self.assertIn("evidence", result["artifacts"])
        self.assertEqual((self.analysis / "ql.bin").read_bytes(), b"Quantum Leap test artifact")
        page = run_request(cfg, {"action": "evidence_read", "purpose": "Review original QL evidence", "run_id": result["run_id"], "file": "evidence", "offset": 0, "limit": 16384})
        self.assertTrue(page["whole_file_in_page"])
        self.assertEqual(json.loads(page["text"])["records"][0]["complete_text"], "verified fixture bytes")
        self.assertEqual(Path(result["artifacts"]["stdout"]["path"]).stat().st_mode & 0o777, 0o600)

    def test_retained_evidence_tampering_is_rejected(self):
        cfg = self.cfg()
        result = run_request(cfg, self.request())
        Path(result["artifacts"]["evidence"]["path"]).write_text("changed")
        with self.assertRaisesRegex(ValueError, "manifest"):
            run_request(cfg, {"action": "evidence_read", "purpose": "Review QL record", "run_id": result["run_id"], "file": "evidence"})

    def test_target_symlink_and_nested_symlink_refused(self):
        outside = self.root / "private.txt"
        outside.write_text("not authorized")
        (self.analysis / "link").symlink_to(outside)
        cfg = self.cfg()
        with self.assertRaises(ValueError):
            run_request(cfg, self.request(target="link"))
        with self.assertRaisesRegex(ValueError, "symlinks"):
            run_request(cfg, self.request(target="."))

    def test_literal_arguments_do_not_become_shell(self):
        name = "artifact; touch PWN.bin"
        (self.analysis / name).write_bytes(b"artifact")
        result = run_request(self.cfg(), self.request(target=name))
        self.assertEqual(result["status"], "ok")
        raw = json.loads(Path(result["artifacts"]["stdout"]["path"]).read_text())
        self.assertIn(str(self.analysis / name), raw["argv"])
        self.assertFalse((self.root / "work" / result["run_id"] / "PWN.bin").exists())

    def test_decompile_requires_local_allowlist(self):
        request = self.request("decompile", function="main", provider="ghidra")
        with self.assertRaisesRegex(ValueError, "not allowed"):
            run_request(self.cfg(), request)
        result = run_request(self.cfg(allowed_providers=["ghidra"]), request)
        self.assertEqual(result["status"], "ok")

    def test_failed_doctor_retains_diagnostic_not_global_veto(self):
        cfg = self.cfg()
        result = run_request(cfg, {"action": "doctor", "purpose": "Check optional QL analysis provider", "provider": "ghidra"})
        self.assertEqual(result["status"], "tool_failed")
        self.assertTrue(result["capture_complete"])
        self.assertIn("provider_unavailable", Path(result["artifacts"]["stdout"]["path"]).read_text())
        self.assertEqual(run_request(cfg, self.request())["status"], "ok")

    def test_output_limit_is_incomplete_not_success(self):
        (self.analysis / "large.bin").write_bytes(b"fixture")
        result = run_request(self.cfg(max_output_bytes=1024), self.request(target="large.bin"))
        self.assertEqual(result["status"], "output_limit")
        self.assertFalse(result["capture_complete"])
        self.assertLessEqual(sum(v["bytes"] for k, v in result["artifacts"].items() if k in ("stdout", "stderr")), 1024)

    def test_timeout_is_incomplete_with_preserved_partial_output(self):
        (self.analysis / "slow.bin").write_bytes(b"fixture")
        result = run_request(self.cfg(timeout_seconds=1), self.request(target="slow.bin"))
        self.assertEqual(result["status"], "timeout")
        self.assertFalse(result["capture_complete"])
        self.assertIn('"started":true', Path(result["artifacts"]["stdout"]["path"]).read_text())

    def test_changed_input_cannot_be_reported_as_success(self):
        (self.analysis / "changed.bin").write_bytes(b"fixture")
        result = run_request(self.cfg(), self.request(target="changed.bin"))
        self.assertEqual(result["status"], "input_changed")
        self.assertFalse(result["target_unchanged"])

    def test_target_budgets_and_root_overlap(self):
        with self.assertRaisesRegex(ValueError, "budget"):
            run_request(self.cfg(max_target_bytes=1), self.request())
        (self.analysis / "one").mkdir()
        (self.analysis / "one" / "two").mkdir()
        with self.assertRaisesRegex(ValueError, "max_target_files"):
            run_request(self.cfg(max_target_files=1), self.request(target="one"))
        with self.assertRaisesRegex(ValueError, "non-overlapping"):
            self.cfg(work_root=str(self.analysis / "nested"))

    def test_duplicate_json_and_invalid_configuration_rejected(self):
        self.config_path.write_text('{"schema":1,"schema":2}')
        with self.assertRaisesRegex(ValueError, "duplicate"):
            read_json(self.config_path)
        with self.assertRaises(ValueError):
            self.cfg(command="rea --json")


if __name__ == "__main__":
    unittest.main()
