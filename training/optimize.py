# SPDX-License-Identifier: CPAL-1.0
# Copyright (c) 2026 Blaine Bouvier. See LICENSE.
"""Build Ziggy's reproducible training packet within an exact input-token budget.

CPU only. Coverage-per-token is a transparent heuristic, not a claim of optimal
learning. Design/complexity floors prevent selecting only short easy answers.
"""
from __future__ import annotations

import argparse
from collections import Counter
import json
import math
from pathlib import Path
import random
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from training import prepare

ROOT = prepare.ROOT


def positive_int(value, name):
    if type(value) is not int or value < 1:
        raise ValueError(name + " must be a positive integer")


def features(row):
    result = {"topic:" + row["topic"], "kind:" + row["kind"]}
    if row["kind"] == "design":
        result.add("design")
    if row["difficulty"] == 3:
        result.add("complex")
    if row["topic"] == "rea":
        result.add("rea")
    if row["response"]["status"] == "tool_request":
        result.add("tool_request")
    return result


def select(data, costs, budget, *, max_per_family=3, min_design=10,
           min_complex=12, min_per_topic=1, min_rea=0, min_tool_requests=0,
           focus_concepts=()):
    """Budget whole investigations together; keep ordinary cases independent.

    This is a deterministic coverage heuristic. It never splits a trajectory to
    make a budget fit. Ancestry caps limit repeated concepts, not distinct causes.
    """
    for value, name in ((budget, "budget"), (max_per_family, "max_per_family"),
                        (min_per_topic, "min_per_topic")):
        positive_int(value, name)
    for value in (min_design, min_complex, min_rea, min_tool_requests):
        if type(value) is not int or value < 0:
            raise ValueError("coverage minima must be nonnegative integers")
    if not data or len({r["id"] for r in data}) != len(data):
        raise ValueError("selection requires nonempty, uniquely identified training data")
    if set(costs) != {r["id"] for r in data}:
        raise ValueError("token counts must match training IDs exactly")
    for cost in costs.values():
        positive_int(cost, "token cost")
    concepts_available = {c for row in data for c in row["concepts"]}
    focus = set(focus_concepts)
    if not focus <= concepts_available:
        raise ValueError("unknown focus concepts: " + ", ".join(sorted(focus - concepts_available)))
    requirements = {"topic:" + r["topic"]: min_per_topic for r in data}
    requirements.update({"kind:" + r["kind"]: 1 for r in data})
    requirements.update(design=min_design, complex=min_complex, rea=min_rea, tool_request=min_tool_requests)
    for feature, minimum in requirements.items():
        if sum(feature in features(row) for row in data) < minimum:
            raise ValueError("corpus lacks mandatory coverage: " + feature)

    grouped = {}
    for row in sorted(data, key=lambda r: r["id"]):
        key = "trajectory:" + row["trajectory_id"] if "trajectory_id" in row else "row:" + row["id"]
        grouped.setdefault(key, []).append(row)
    remaining = []
    for key, group in sorted(grouped.items()):
        if key.startswith("trajectory:"):
            group.sort(key=lambda r: r["trajectory_step"])
            expected_length = group[0]["trajectory_length"]
            if (len(group) != expected_length or len({r["family"] for r in group}) != 1
                    or [r["trajectory_step"] for r in group] != list(range(1, expected_length + 1))
                    or any(r["trajectory_length"] != expected_length for r in group)):
                raise ValueError("incomplete or inconsistent trajectory: " + key)
        remaining.append({"id": key, "rows": group, "cost": sum(costs[r["id"]] for r in group),
                          "concepts": {c for r in group for c in r["concepts"]},
                          "families": {r["family"] for r in group},
                          "features": Counter(f for r in group for f in features(r))})
    selected, selected_units, cap_exceptions = [], [], []
    family_counts, concept_counts, feature_counts = Counter(), Counter(), Counter()
    spent = 0

    def deficits():
        return {key: count - feature_counts[key] for key, count in requirements.items()
                if feature_counts[key] < count}

    def eligible(unit):
        distinct = any(concept_counts[c] == 0 for c in unit["concepts"])
        mandatory = any(feature_counts[k] < requirements.get(k, 0) for k in unit["features"])
        under_cap = all(family_counts[f] < max_per_family for f in unit["families"])
        return spent + unit["cost"] <= budget and (under_cap or distinct or mandatory)

    def include(unit):
        nonlocal spent
        if any(family_counts[f] >= max_per_family for f in unit["families"]):
            cap_exceptions.append({"unit": unit["id"], "ids": [r["id"] for r in unit["rows"]],
                                   "new_concepts": sorted(c for c in unit["concepts"] if concept_counts[c] == 0),
                                   "mandatory_coverage": sorted(k for k in unit["features"]
                                                                 if feature_counts[k] < requirements.get(k, 0))})
        selected.extend(unit["rows"])
        selected_units.append(unit["id"])
        remaining.remove(unit)
        spent += unit["cost"]
        family_counts.update(unit["families"])
        concept_counts.update(unit["concepts"])
        feature_counts.update(unit["features"])

    while missing := deficits():
        options = []
        for unit in remaining:
            gain = sum(min(missing.get(k, 0), count) for k, count in unit["features"].items())
            if gain and eligible(unit):
                options.append((gain / unit["cost"], -unit["cost"], unit["id"], unit))
        if not options:
            raise ValueError("selector cannot meet coverage within budget/family cap; increase them. Missing: "
                             + json.dumps(missing, sort_keys=True))
        include(max(options, key=lambda item: item[:3])[3])

    while True:
        options = []
        for unit in remaining:
            if not eligible(unit):
                continue
            concept_gain = sum((3 if c in focus else 1) / (1 + concept_counts[c]) ** 2
                               for c in unit["concepts"])
            family_gain = sum(1.5 / (1 + family_counts[f]) ** 2 for f in unit["families"])
            complexity_gain = 0.2 * sum(r["difficulty"] for r in unit["rows"])
            resemblance = max((prepare.similarity(row["user"], old["user"])
                              for row in unit["rows"] for old in selected
                              if old["family"] == row["family"]), default=0)
            penalty = 0.25 if resemblance >= 0.8 else 1
            score = (concept_gain + family_gain + complexity_gain) * penalty / unit["cost"]
            options.append((score, -unit["cost"], unit["id"], unit))
        if not options:
            break
        include(max(options, key=lambda item: item[:3])[3])
    selected.sort(key=lambda r: r["id"])
    excluded = []
    for unit in remaining:
        capped = (all(family_counts[f] >= max_per_family for f in unit["families"])
                  and all(concept_counts[c] > 0 for c in unit["concepts"]))
        reason = "family_cap_after_concept_coverage" if capped else (
            "token_budget_whole_trajectory" if len(unit["rows"]) > 1 else "token_budget")
        for row in unit["rows"]:
            excluded.append({"id": row["id"], "tokens": costs[row["id"]], "reason": reason})
    return selected, {
        "algorithm": "coverage floors then diminishing-returns concept/family value per exact input token; whole trajectories",
        "empirically_optimal": False, "budget_tokens": budget, "selected_tokens": spent,
        "unused_budget_tokens": budget - spent, "selected_rows": len(selected), "candidate_rows": len(data),
        "max_units_per_family": max_per_family, "family_cap_exceptions": cap_exceptions,
        "selected_trajectories": [key.removeprefix("trajectory:") for key in selected_units if key.startswith("trajectory:")],
        "coverage_minima": requirements, "coverage_actual": dict(sorted(feature_counts.items())),
        "focus_concepts": sorted(focus), "covered_concepts": sorted(concept_counts),
        "uncovered_concepts": sorted(concepts_available - set(concept_counts)),
        "excluded": sorted(excluded, key=lambda r: r["id"]),
    }


def length_batches(data, costs, batch_size=4, seed=1729):
    """Keep examples independent; shuffle similarly sized batches, not tokens."""
    positive_int(batch_size, "batch_size")
    if type(seed) is not int:
        raise ValueError("seed must be an integer")
    ordered = sorted((r["id"] for r in data), key=lambda rid: (costs[rid], rid))
    batches = [ordered[i:i + batch_size] for i in range(0, len(ordered), batch_size)]
    rng = random.Random(seed)
    for batch in batches:
        rng.shuffle(batch)
    rng.shuffle(batches)
    return batches


def padding_report(data, costs, batches, batch_size, seed):
    def padded(groups):
        # Match a conventional pad_to_multiple_of=8 collator.
        return sum(math.ceil(max(costs[rid] for rid in group) / 8) * 8 * len(group) for group in groups)
    shuffled = [r["id"] for r in data]
    random.Random(seed).shuffle(shuffled)
    random_batches = [shuffled[i:i + batch_size] for i in range(0, len(shuffled), batch_size)]
    raw = sum(costs[r["id"]] for r in data)
    bucketed, random_padded = padded(batches), padded(random_batches)
    return {"batch_size": batch_size, "pad_to_multiple_of": 8, "seed": seed,
            "nonpadding_tokens": raw, "random_batch_padded_tokens": random_padded,
            "length_bucket_padded_tokens": bucketed,
            "saved_padding_tokens": random_padded - bucketed,
            "bucket_padding_fraction": (bucketed - raw) / bucketed,
            "is_measured_gpu_speedup": False,
            "note": "Arithmetic for independent padded sequences. A trainer must honor batches, attention masks and -100 label padding. No cross-example packing."}


def cost_estimate(token_count, epochs, tokens_per_second=None, price_per_hour=None, overhead_seconds=0):
    positive_int(epochs, "epochs")
    if not math.isfinite(overhead_seconds) or overhead_seconds < 0:
        raise ValueError("overhead_seconds must be finite and nonnegative")
    if (tokens_per_second is None) != (price_per_hour is None):
        raise ValueError("provide both measured input tokens/sec and hourly price, or neither")
    result = {"epochs": epochs, "nonpadding_input_token_exposures": token_count * epochs}
    if tokens_per_second is None:
        result.update(estimated_cost_usd=None, note="Measure full-input nonpadding training tokens/sec on the actual model, GPU, precision, batch policy and optimizer before pricing. Prompt loss masking does not remove prompt compute.")
    else:
        if (not math.isfinite(tokens_per_second) or tokens_per_second <= 0
                or not math.isfinite(price_per_hour) or price_per_hour < 0):
            raise ValueError("invalid measured throughput or hourly price")
        seconds = token_count * epochs / tokens_per_second + overhead_seconds
        result.update(measured_input_tokens_per_second=tokens_per_second, hourly_price_usd=price_per_hour,
                      overhead_seconds=overhead_seconds, estimated_seconds=seconds,
                      estimated_cost_usd=seconds * price_per_hour / 3600,
                      note="Estimate from supplied representative training throughput. Overhead must include loading, evaluation and checkpointing; rental minimums, billing granularity and utilization can change the charge.")
    return result


def build(output, tokenizer, *, budget=131072, max_length=4096, max_per_family=3,
          min_design=10, min_complex=12, min_per_topic=1, batch_size=4, seed=1729,
          min_rea=32, min_tool_requests=16,
          focus_concepts=(), epochs=1, tokens_per_second=None, price_per_hour=None, overhead_seconds=0):
    output = Path(output)
    if output.exists():
        raise FileExistsError("use a new output directory: " + str(output))
    splits, validation = prepare.validate_corpus()
    train = splits["train"]
    encoded = {row["id"]: tokenizer.encode(prepare.messages(row, True), max_length=max_length) for row in train}
    costs = {rid: item["total_tokens"] for rid, item in encoded.items()}
    selected, selection = select(train, costs, budget, max_per_family=max_per_family,
                                 min_design=min_design, min_complex=min_complex,
                                 min_per_topic=min_per_topic, min_rea=min_rea,
                                 min_tool_requests=min_tool_requests, focus_concepts=focus_concepts)
    batches = length_batches(selected, costs, batch_size, seed)
    selected_ids = {row["id"] for row in selected}
    answer_tokens = sum(encoded[rid]["answer_tokens"] for rid in selected_ids)
    prompt_tokens = sum(encoded[rid]["prompt_tokens"] for rid in selected_ids)
    report = {
        "model_name": "Ziggy", "status": "training packet; no trained model or capability claim",
        "tokenizer": tokenizer.metadata, "corpus_sha256": validation["corpus_sha256"],
        "corpus_fingerprints": validation["fingerprints"], "selection": selection,
        "pipeline_fingerprints": {name: prepare.sha(ROOT.parent / name) for name in (
            "training/prepare.py", "training/optimize.py", "training/tokenization.py",
            "training/witnesses.py", "training/selection.json", "training/requirements-tokenizer.txt",
            "training/source_review.json", "training/rea_review.json", "training/rea_live_verification.json", "qlcore/installer.py",
            "qlcore/deployment.py", "qlcore/rea.py")},
        "tokens": {"all_candidates": sum(costs.values()), "selected_input": prompt_tokens + answer_tokens,
                   "selected_prompt": prompt_tokens, "selected_supervised_answer_and_eos": answer_tokens,
                   "max_selected_sequence": max(costs[rid] for rid in selected_ids),
                   "max_allowed_sequence": max_length, "silent_truncation": False},
        "padding": padding_report(selected, costs, batches, batch_size, seed),
        "cost": cost_estimate(prompt_tokens + answer_tokens, epochs, tokens_per_second, price_per_hour, overhead_seconds),
        "evaluation": {"included_in_supervised_export": False,
                       "dev_rows": len(splits["dev"]), "public_challenge_rows": len(splits["challenge"]),
                       "public_regression_rows": len(splits["regression"]),
                       "private_holdout": "not provided; create independently and withhold from training/teacher prompts"},
    }
    # All validation, execution and tokenization finish before writing a packet.
    output.mkdir(parents=True, exist_ok=False)
    def json_file(name, value):
        with (output / name).open("x", encoding="utf-8") as handle:
            json.dump(value, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
    with (output / "train.messages.jsonl").open("x", encoding="utf-8") as text_file, \
            (output / "train.tokens.jsonl").open("x", encoding="utf-8") as token_file:
        for row in selected:
            text_file.write(json.dumps({"id": row["id"], "messages": prepare.messages(row, True)}, ensure_ascii=False) + "\n")
            token_file.write(json.dumps({"id": row["id"], **encoded[row["id"]]}, separators=(",", ":")) + "\n")
    json_file("batches.json", {"seed": seed, "batch_size": batch_size, "independent_sequences": True,
                               "batches": batches})
    json_file("report.json", report)
    # A complete packet has a manifest. Fingerprints bind target labels, IDs,
    # ordering and report; never continue from a partial directory after error.
    json_file("manifest.json", {"format": 1, "model_name": "Ziggy", "corpus_sha256": validation["corpus_sha256"],
                                "pipeline_sha256": prepare.digest(report["pipeline_fingerprints"]),
                                "artifacts": {name: prepare.sha(output / name) for name in
                                              ("train.messages.jsonl", "train.tokens.jsonl", "batches.json", "report.json")}})
    return report


def main():
    from training.tokenization import QwenTokenizer, MODEL_ID
    defaults = prepare.read_json(ROOT / "selection.json")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--tokenizer", default=MODEL_ID)
    parser.add_argument("--cache-dir", type=Path)
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--budget-tokens", type=int, default=defaults["default_budget_tokens"])
    parser.add_argument("--max-length", type=int, default=defaults["max_sequence_tokens"])
    parser.add_argument("--max-per-family", type=int, default=defaults["max_per_family"])
    parser.add_argument("--min-design", type=int, default=defaults["minimum_design_cases"])
    parser.add_argument("--min-complex", type=int, default=defaults["minimum_difficulty_3_cases"])
    parser.add_argument("--min-rea", type=int, default=defaults["minimum_rea_cases"])
    parser.add_argument("--min-tool-requests", type=int, default=defaults["minimum_rea_tool_requests"])
    parser.add_argument("--batch-size", type=int, default=defaults["batch_size_for_padding_report"])
    parser.add_argument("--seed", type=int, default=defaults["seed"])
    parser.add_argument("--focus-concept", action="append", default=[])
    parser.add_argument("--epochs", type=int, default=1, help="cost accounting only; does not train")
    parser.add_argument("--measured-tokens-per-second", type=float)
    parser.add_argument("--hourly-price", type=float)
    parser.add_argument("--overhead-seconds", type=float, default=0)
    args = parser.parse_args()
    tokenizer = QwenTokenizer(args.tokenizer, cache_dir=args.cache_dir, local_files_only=args.offline)
    report = build(args.output, tokenizer, budget=args.budget_tokens, max_length=args.max_length,
                   max_per_family=args.max_per_family, min_design=args.min_design,
                   min_complex=args.min_complex, min_per_topic=defaults["minimum_per_topic"],
                   min_rea=args.min_rea, min_tool_requests=args.min_tool_requests,
                   batch_size=args.batch_size, seed=args.seed, focus_concepts=args.focus_concept,
                   epochs=args.epochs, tokens_per_second=args.measured_tokens_per_second,
                   price_per_hour=args.hourly_price, overhead_seconds=args.overhead_seconds)
    print(json.dumps({"output": str(args.output), "selection": report["selection"],
                      "tokens": report["tokens"], "padding": report["padding"], "cost": report["cost"]}, indent=2))


if __name__ == "__main__":
    main()
