# SPDX-License-Identifier: CPAL-1.0
# Copyright (c) 2026 Blaine Bouvier. See LICENSE.
"""Tests for the evidence attached to Ziggy's generated exercises."""
import copy
import importlib.util
import json
from pathlib import Path
import random
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("ziggy_witnesses", ROOT / "training/witnesses.py")
w = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(w)


class WitnessTests(unittest.TestCase):
    def test_geometry_count_boundary_and_format_ceiling(self):
        self.assertEqual(w.geometry(64 * w.GiB)["block_bytes"], 65536)
        next_byte = w.geometry(64 * w.GiB + 1)
        self.assertEqual(next_byte["block_bytes"], 131072)
        self.assertEqual(next_byte["blocks"], 524289)
        maximum = w.geometry(64 * w.TiB)
        self.assertEqual(maximum["blocks"], 1048576)
        self.assertFalse(maximum["default_quota_fits"])
        self.assertEqual(w.geometry(64 * w.TiB + 1), {"valid": False})
        for invalid in (-1, True, 2.5):
            with self.assertRaises(ValueError):
                w.geometry(invalid)

    def test_empty_geometry_and_partial_final_block(self):
        self.assertEqual(w.geometry(0)["blocks"], 0)
        result = w.ranges({"size": 65553, "offset": 65536, "length": 17})
        self.assertEqual(result["indices"], [1])
        self.assertEqual(result["lengths"], [17])
        self.assertEqual(result["verified_bytes"], 17)

    def test_range_crosses_whole_verified_blocks(self):
        result = w.ranges({"size": 131072, "offset": 65535, "length": 2})
        self.assertEqual(result["indices"], [0, 1])
        self.assertEqual(result["verified_bytes"], 131072)
        self.assertEqual(result["returned_bytes"], 2)
        large = w.ranges({"size": 64 * w.TiB, "offset": 64 * w.MiB - 1, "length": 2})
        self.assertEqual(large["verified_bytes"], 128 * w.MiB)
        self.assertEqual(large["returned_bytes"], 2)

    def test_range_rejects_return_limit_overflow_and_out_of_file(self):
        for spec in ({"size": 32 * w.MiB, "offset": 0, "length": 8 * w.MiB + 1},
                     {"size": 5, "offset": 4, "length": 2},
                     {"size": 5, "offset": 6, "length": 0},
                     {"size": 5, "offset": -1, "length": 1}):
            with self.assertRaises(ValueError):
                w.ranges(spec)

    def test_demand_bounds_are_independent(self):
        self.assertTrue(w.admissible([2 * w.MiB] * 4))
        self.assertFalse(w.admissible([64 * w.KiB] * 5))
        self.assertFalse(w.admissible([4 * w.MiB, 4 * w.MiB, 1]))
        self.assertTrue(w.admissible([64 * w.MiB]))
        self.assertFalse(w.admissible([64 * w.MiB, 1]))
        for invalid in ([], [0], [-1], [True], [64 * w.MiB + 1]):
            self.assertFalse(w.admissible(invalid))

    def test_schedule_preserves_order_and_both_admission_bounds(self):
        rng = random.Random(71)
        for _ in range(100):
            lengths = [rng.choice((64 * w.KiB, w.MiB, 2 * w.MiB, 8 * w.MiB, 64 * w.MiB))
                       for _ in range(rng.randrange(1, 20))]
            result = w.solve({"type": "schedule", "lengths": lengths})
            self.assertEqual([i for group in result["batches"] for i in group], list(range(len(lengths))))
            for group in result["batches"]:
                self.assertLessEqual(len(group), 4)
                total = sum(lengths[i] for i in group)
                self.assertTrue(total <= 8 * w.MiB or len(group) == 1)
            for left, right in zip(result["batches"], result["batches"][1:]):
                proposed = left + right[:1]
                total = sum(lengths[i] for i in proposed)
                self.assertTrue(len(proposed) > 4 or total > 8 * w.MiB)

    def test_both_record_lanes_and_control_cost_count(self):
        result = w.record_budget(w.RECORD_BASE)
        self.assertEqual(result["data_available"], 512)
        self.assertEqual(result["data_needed"], 420)
        self.assertTrue(result["arithmetic_fits"])
        feedback_exhausted = w.record_budget({**w.RECORD_BASE, "feedback_used": 1048500})
        self.assertEqual(feedback_exhausted["feedback_available"], 12)
        self.assertFalse(feedback_exhausted["arithmetic_fits"])
        more_controls = w.record_budget({**w.RECORD_BASE, "payload_bytes": 500000, "control_records": 20})
        self.assertFalse(more_controls["arithmetic_fits"])

    def test_epoch_crossing_does_not_restore_lifetime_and_margin_is_unused(self):
        base = {**w.RECORD_BASE, "data_used": 32767, "feedback_used": 0}
        before = w.record_budget(base)["data_available"]
        after = w.record_budget({**base, "data_used": 32768})["data_available"]
        self.assertEqual(before - after, 1)
        at_margin = w.record_budget({**base, "data_used": 1048512, "payload_bytes": 0,
                                     "control_records": 0, "feedback_records": 0})
        self.assertEqual(at_margin["data_available"], 0)
        self.assertFalse(at_margin["arithmetic_fits"])
        with self.assertRaises(ValueError):
            w.record_budget({**base, "data_used": 1048577})

    def test_window_rate_never_exceeds_any_supplied_resource(self):
        result = w.flow({**w.FLOW_BASE, "streams": 32, "cwnd": w.MiB, "disk_bps": 10_000_000})
        self.assertEqual(result["bound_bps"], 10_000_000)
        self.assertEqual(result["limits"], ["disk"])
        short = w.flow({**w.FLOW_BASE, "rtt_ms": 50})
        long = w.flow({**w.FLOW_BASE, "rtt_ms": 100})
        self.assertEqual(short["bound_bps"], 2 * long["bound_bps"])
        with self.assertRaises(ValueError):
            w.flow({**w.FLOW_BASE, "rtt_ms": 0})

    def test_sparse_reuse_does_not_become_contiguous_prefix(self):
        sparse = w.receipt({"lengths": [65536] * 4,
                            "states": ["literal", "literal", "reused", "reused"]})
        self.assertEqual(sparse["resumed_bytes"], 131072)
        self.assertEqual(sparse["resumed_from"], 0)
        self.assertEqual(sparse["encoded_size"] + sparse["resumed_bytes"], sparse["size"])
        incomplete = w.receipt({"lengths": [65536] * 4,
                                "states": ["reused", "literal", "missing", "reused"]})
        self.assertFalse(incomplete["all_blocks_verified"])
        self.assertEqual(incomplete["durable_prefix"], 131072)
        self.assertLess(incomplete["encoded_size"] + incomplete["resumed_bytes"], incomplete["size"])

    def test_actual_planner_exercises_never_install_or_preflight(self):
        with patch("qlcore.installer.install", side_effect=AssertionError("must not install")), \
                patch("qlcore.installer.preflight", side_effect=AssertionError("must not preflight")):
            result = w.installer_plan(["--components", "qcs", "--services", "qcs", "--service-mode", "install"])
            self.assertTrue(result["valid"])
            self.assertEqual(result["components"], ["qcs", "tools"])
            self.assertEqual(result["service_mode"], "install")
            self.assertEqual(w.installer_plan(["--components", "qcs", "--skip-tools"]),
                             {"valid": False, "error": "dependency"})
            self.assertEqual(w.installer_plan(["--state-dir", "{root}/runtime/state"]),
                             {"valid": False, "error": "path_overlap"})

    def test_expected_result_mutation_is_detected(self):
        cases = copy.deepcopy(w.CASES)
        case = next(c for c in cases if c["spec"]["type"] == "flow")
        case["expected"]["bound_bps"] += 1
        with patch.object(w, "CASES", cases), self.assertRaisesRegex(AssertionError, "witness mismatch"):
            w.build_rows()

    def test_checked_in_answers_cannot_drift_from_witness(self):
        with tempfile.TemporaryDirectory() as directory:
            files = {split: Path(directory) / (split + ".jsonl") for split in w.FILES}
            for split, rows in w.build_rows().items():
                files[split].write_text(w.serialized(rows), encoding="utf-8")
            with patch.object(w, "FILES", files):
                report = w.verify()
                self.assertEqual(report["train"]["rows"], 51)
                train = [json.loads(line) for line in files["train"].read_text().splitlines()]
                train[0]["response"]["answer"] = "Unsupported invented result"
                files["train"].write_text(w.serialized(train), encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "stale or changed witness corpus"):
                    w.verify()

    def test_evaluation_solutions_are_not_supervised_examples(self):
        generated = w.build_rows()
        owner, ids, prompts = {}, set(), set()
        for split, rows in generated.items():
            for row in rows:
                self.assertNotIn(row["id"], ids)
                self.assertNotIn(row["user"], prompts)
                ids.add(row["id"])
                prompts.add(row["user"])
                self.assertEqual(owner.setdefault(row["family"], split), split)
                if split == "train":
                    self.assertIn("response", row)
                    self.assertNotIn("required", row)
                else:
                    self.assertNotIn("response", row)
                    self.assertIn("required", row)
                    self.assertIn("critical_failures", row)

    def test_checked_in_corpus_matches_all_reexecuted_witnesses(self):
        report = w.verify()
        self.assertEqual({k: v["rows"] for k, v in report.items()}, {"train": 51, "dev": 10, "challenge": 12})


if __name__ == "__main__":
    unittest.main()
