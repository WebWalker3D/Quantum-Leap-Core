# SPDX-License-Identifier: CPAL-1.0
# Copyright (c) 2026 Blaine Bouvier. See LICENSE.
"""Data corruption, leakage, budget and export boundaries that can waste a run."""
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from training import optimize, prepare


def example(rid="one", *, family=None, topic="transport", kind="reference", difficulty=1,
            concepts=None, split="train"):
    row = {"id": rid, "family": family or rid, "topic": topic, "kind": kind,
           "difficulty": difficulty, "concepts": concepts or ["transport.credit"],
           "user": "Question about " + rid, "source_ids": ["session"],
           "verification": {"method": "design_review" if kind == "design" else "source_review",
                            "note": "Reviewed the pinned contract; no execution claimed.",
                            "source_spans": [{"source_id": "session", "start_line": 1, "end_line": 2}]}}
    if split == "train":
        row["response"] = {"status": "answer", "checks": [], "answer": "Mechanism for " + rid}
    else:
        row.update(split=split, required=["Explain the bound"], critical_failures=["Invents a benchmark"])
    return row


class CorpusTests(unittest.TestCase):
    def test_current_corpus_and_executable_evidence(self):
        splits, report = prepare.validate_corpus()
        self.assertGreater(report["train"]["rows"], 100)
        self.assertTrue(splits["dev"] and splits["challenge"])

    def test_duplicate_json_keys_are_not_silently_replaced(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "rows.jsonl"
            path.write_text('{"id":"first","id":"second"}\n')
            with self.assertRaisesRegex(ValueError, "duplicate JSON key"):
                prepare.rows(path)

    def test_case_whitespace_duplicate_prompt_rejected(self):
        a, b = example("a"), example("b")
        b["user"] = "  QUESTION   about A  "
        with self.assertRaisesRegex(ValueError, "duplicate prompt"):
            prepare.validate_rows({"train": [a, b]})

    def test_scenario_ancestry_cannot_cross_splits(self):
        with self.assertRaisesRegex(ValueError, "family leakage"):
            prepare.validate_rows({"train": [example("a", family="same-origin")],
                                   "dev": [example("b", family="same-origin", split="dev")]})

    def test_regression_overlap_is_explicit_and_allowed(self):
        train, familiar = example("a"), example("b", split="regression")
        familiar["user"], familiar["family"] = train["user"], train["family"]
        report = prepare.validate_rows({"train": [train], "regression": [familiar]})
        self.assertEqual(report["regression"]["rows"], 1)

    def test_eval_answers_never_accepted_as_training(self):
        row = example("a", split="challenge")
        row["response"] = example()["response"]
        with self.assertRaisesRegex(ValueError, "contradictory training split"):
            prepare.validate_rows({"train": [row]})
        with self.assertRaisesRegex(ValueError, "evaluation split/target"):
            prepare.validate_rows({"challenge": [row]})

    def test_every_declared_source_requires_a_real_span(self):
        row = example()
        row["source_ids"].append("security")
        with self.assertRaisesRegex(ValueError, "every source"):
            prepare.validate_rows({"train": [row]})
        row = example()
        with self.assertRaisesRegex(ValueError, "outside file"):
            prepare.validate_rows({"train": [row]}, source_lock={"session": {"lines": 1}})

    def test_malformed_response_does_not_escape_type_checks(self):
        row = example()["response"]
        for field, value in (("status", []), ("checks", [{}]), ("answer", 5)):
            mutated = {**row, field: value}
            self.assertFalse(prepare.response_valid(mutated))
        self.assertFalse(prepare.response_valid({**row, "checks": ["qlping", "qlping"]}))

    def test_proposal_cannot_be_labelled_as_implemented_fact(self):
        row = example(kind="design")
        row["verification"]["method"] = "source_review"
        with self.assertRaisesRegex(ValueError, "proposed design"):
            prepare.validate_rows({"train": [row]})

    def test_fabricated_or_changed_witness_is_rejected(self):
        row = example()
        row["verification"] = {"method": "executable", "witness_id": "one", "note": "actual result"}
        prepare.bind_witnesses({"train": [row]}, {"train": [copy.deepcopy(row)]})
        changed = copy.deepcopy(row)
        changed["response"]["answer"] = "invented result"
        with self.assertRaisesRegex(ValueError, "recomputed witness"):
            prepare.bind_witnesses({"train": [changed]}, {"train": [row]})
        with self.assertRaisesRegex(ValueError, "recomputed witness"):
            prepare.bind_witnesses({"train": [row]}, {"train": []})

    def test_sources_require_immutable_revision_and_no_traversal(self):
        good = "https://github.com/owner/repo/blob/" + "a" * 40 + "/docs/spec.md"
        self.assertEqual(prepare.source_location(good), ("owner/repo", "a" * 40, "docs/spec.md"))
        for bad in (good.replace("a" * 40, "main"), good + "?raw=1",
                    good.replace("docs/spec.md", "../spec.md")):
            with self.assertRaises(ValueError):
                prepare.source_location(bad)

    def test_trajectory_cannot_omit_a_step(self):
        row = example()
        row.update(trajectory_id="investigation", trajectory_step=1, trajectory_length=2)
        with self.assertRaisesRegex(ValueError, "missing trajectory step"):
            prepare.validate_rows({"train": [row]})

    def test_rea_tool_request_uses_real_bridge_schema(self):
        good = {"status": "tool_request", "checks": [], "answer": "Check readiness first.",
                "tool": {"name": "rea", "request": {"action": "doctor", "purpose": "Check QL diagnostic support"}}}
        self.assertTrue(prepare.response_valid(good))
        for field, value in (("action", "shell"), ("purpose", ""), ("shell", "run arbitrary command")):
            bad = copy.deepcopy(good)
            bad["tool"]["request"][field] = value
            self.assertFalse(prepare.response_valid(bad))
        bad = {**good, "status": "answer"}
        self.assertFalse(prepare.response_valid(bad))


class SelectionTests(unittest.TestCase):
    def fixture(self):
        return [example("fact"), example("design", kind="design", difficulty=3, concepts=["design.credit"]),
                example("math", kind="calculation", topic="performance", difficulty=2,
                        concepts=["performance.bdp"]),
                example("operation", kind="operation", topic="install", concepts=["install.service"])]

    def test_long_design_not_sacrificed_for_short_fact_count(self):
        data = self.fixture()
        costs = {r["id"]: 10 for r in data}
        costs["design"] = 100
        selected, report = optimize.select(data, costs, 130, min_design=1, min_complex=1)
        self.assertEqual({r["id"] for r in selected}, set(costs))
        self.assertEqual(report["selected_tokens"], 130)

    def test_too_small_budget_fails_instead_of_silent_coverage_loss(self):
        data = self.fixture()
        with self.assertRaisesRegex(ValueError, "cannot meet coverage"):
            optimize.select(data, {r["id"]: 10 for r in data}, 39, min_design=1, min_complex=1)

    def test_family_cap_preserves_distinct_branch_concepts(self):
        data = [example(str(i), family="one-template", concepts=["branch." + str(i)]) for i in range(5)]
        selected, report = optimize.select(data, {r["id"]: 10 for r in data}, 50,
                                          max_per_family=2, min_design=0, min_complex=0)
        self.assertEqual(len(selected), 5)
        self.assertEqual(report["uncovered_concepts"], [])
        self.assertEqual(len(report["family_cap_exceptions"]), 3)

    def test_family_cap_limits_repetition_after_coverage(self):
        data = [example(str(i), family="one-template") for i in range(5)]
        selected, report = optimize.select(data, {r["id"]: 10 for r in data}, 50,
                                          max_per_family=2, min_design=0, min_complex=0)
        self.assertEqual(len(selected), 2)
        self.assertEqual(report["unused_budget_tokens"], 30)

    def test_budget_keeps_complete_investigations(self):
        data = [example("standalone")]
        for step in (1, 2):
            row = example("trace" + str(step), family="trace", concepts=["rea.stage" + str(step)])
            row.update(trajectory_id="investigation", trajectory_step=step, trajectory_length=2)
            data.append(row)
        costs = {"standalone": 1, "trace1": 50, "trace2": 50}
        selected, _ = optimize.select(data, costs, 51, min_design=0, min_complex=0)
        self.assertEqual([r["id"] for r in selected], ["standalone"])
        selected, report = optimize.select(data, costs, 101, min_design=0, min_complex=0)
        self.assertEqual(len(selected), 3)
        self.assertEqual(report["selected_trajectories"], ["investigation"])
        with self.assertRaisesRegex(ValueError, "incomplete"):
            optimize.select(data[:2], {"standalone": 1, "trace1": 50}, 51, min_design=0, min_complex=0)

    def test_selection_deterministic_and_budget_is_exact(self):
        data = self.fixture()
        costs = {r["id"]: 11 for r in data}
        kwargs = {"min_design": 1, "min_complex": 1}
        a = optimize.select(data, costs, 45, **kwargs)
        b = optimize.select(list(reversed(data)), costs, 45, **kwargs)
        self.assertEqual(a, b)
        self.assertLessEqual(a[1]["selected_tokens"], 45)

    def test_token_counts_and_focus_are_validated(self):
        data = self.fixture()
        with self.assertRaises(ValueError):
            optimize.select(data, {"wrong": 10}, 100)
        with self.assertRaisesRegex(ValueError, "unknown focus"):
            optimize.select(data, {r["id"]: 10 for r in data}, 100, focus_concepts=["unseen"])

    def test_length_batches_do_not_duplicate_or_join_examples(self):
        data = [example(str(i)) for i in range(7)]
        costs = {str(i): 10 + 100 * i for i in range(7)}
        batches = optimize.length_batches(data, costs, 3)
        self.assertEqual(sorted(x for batch in batches for x in batch), sorted(costs))
        self.assertTrue(all(1 <= len(batch) <= 3 for batch in batches))
        report = optimize.padding_report(data, costs, batches, 3, 1729)
        self.assertGreaterEqual(report["length_bucket_padded_tokens"], sum(costs.values()))

    def test_price_requires_measured_throughput_and_full_input_tokens(self):
        self.assertIsNone(optimize.cost_estimate(1000, 2)["estimated_cost_usd"])
        with self.assertRaises(ValueError):
            optimize.cost_estimate(1000, 2, tokens_per_second=50)
        result = optimize.cost_estimate(1000, 2, 50, 2, overhead_seconds=60)
        self.assertEqual(result["estimated_seconds"], 100)
        self.assertAlmostEqual(result["estimated_cost_usd"], 2 / 36)

    def test_packet_never_exports_evaluation_or_replaces_existing_output(self):
        data = self.fixture()
        evaluation = [example("PRIVATE-RUBRIC", split="dev")]
        splits = {"train": data, "dev": evaluation, "challenge": evaluation, "regression": evaluation}
        class Tokenizer:
            metadata = {"model": "test-only"}
            def encode(self, messages, max_length):
                return {"input_ids": [1, 2, 3], "attention_mask": [1, 1, 1], "labels": [-100, 2, 3],
                        "prompt_tokens": 1, "answer_tokens": 2, "total_tokens": 3}
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "packet"
            with patch.object(prepare, "validate_corpus", return_value=(splits, {
                    "corpus_sha256": "test-only", "fingerprints": {}})):
                optimize.build(output, Tokenizer(), budget=12, min_design=1, min_complex=1,
                               min_rea=0, min_tool_requests=0)
            text = (output / "train.messages.jsonl").read_text()
            self.assertNotIn("PRIVATE-RUBRIC", text)
            manifest = json.loads((output / "manifest.json").read_text())
            for name, expected in manifest["artifacts"].items():
                self.assertEqual(prepare.sha(output / name), expected)
            labels = prepare.rows(output / "train.tokens.jsonl")[0]["labels"]
            self.assertEqual(labels, [-100, 2, 3])
            with self.assertRaises(FileExistsError):
                optimize.build(output, Tokenizer())


if __name__ == "__main__":
    unittest.main()
