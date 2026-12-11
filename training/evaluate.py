# SPDX-License-Identifier: CPAL-1.0
# Copyright (c) 2026 Blaine Bouvier. See LICENSE.
"""Generate paired Ziggy evaluation evidence; never execute model tool requests."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import random
import sys
import time

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from training import prepare, pilot
from training.tokenization import QwenTokenizer, MODEL_ID, PINNED_REVISION


def cases(split):
    splits, _ = prepare.validate_corpus()
    return splits[split]


def parse_output(text, ended):
    """JSON schema is necessary, but not a score of engineering correctness."""
    try:
        value = json.loads(text, object_pairs_hook=prepare._unique_keys)
        valid = ended and prepare.response_valid(value)
    except (ValueError, TypeError, KeyError):
        value, valid = None, False
    return value, bool(valid)


def prompt_ids(row, tokenizer):
    messages = prepare.messages(row, False)
    if any(token in m["content"] for m in messages for token in tokenizer.reserved):
        raise ValueError("reserved token in evaluation case: " + row["id"])
    return tokenizer.tokenizer.encode(tokenizer.render(messages, generation_prompt=True),
                                      add_special_tokens=False).ids


def generate_rows(model, tokenizer, selected, device, max_new_tokens):
    import torch
    from transformers import GenerationConfig
    model.eval()
    for row in selected:
        ids = prompt_ids(row, tokenizer)
        if len(ids) + max_new_tokens > 32768:
            raise ValueError("evaluation would exceed context: " + row["id"])
        x = torch.tensor([ids], dtype=torch.long, device=device)
        mask = torch.ones_like(x)
        config = GenerationConfig(max_new_tokens=max_new_tokens, do_sample=False,
                                  eos_token_id=pilot.EOS, pad_token_id=pilot.PAD, use_cache=True)
        start = time.monotonic()
        with torch.inference_mode():
            result = model.generate(input_ids=x, attention_mask=mask, generation_config=config)
        pilot.synchronize(device)
        generated = result[0, len(ids):].tolist()
        ended = bool(generated and generated[-1] == pilot.EOS)
        # Retain model control tokens except the final EOS; do not mask malformed JSON.
        text = tokenizer.tokenizer.decode(generated[:-1] if ended else generated, skip_special_tokens=False)
        value, valid = parse_output(text, ended)
        yield {"id": row["id"], "prompt_sha256": prepare.digest(prepare.messages(row, False)),
               "generated_tokens": len(generated), "eos": ended, "raw": text,
               "response": value, "schema_valid": valid, "seconds": time.monotonic() - start}


def evaluate(args):
    import torch
    from peft import PeftModel
    if not 32 <= args.max_new_tokens <= 4096:
        raise ValueError("max-new-tokens outside evaluation bound")
    selected = cases(args.split)
    if args.limit is not None:
        if not 1 <= args.limit <= len(selected):
            raise ValueError("invalid case limit")
        selected = selected[:args.limit]
    tokenizer = QwenTokenizer(args.tokenizer_dir, local_files_only=True)
    device = pilot.check_environment()
    if args.output.exists() or args.output.is_symlink():
        raise FileExistsError(str(args.output))
    checkpoint_identity = None
    if args.checkpoint:
        cfg = prepare.read_json(args.checkpoint.parent / "run.json")
        if cfg["model"] != MODEL_ID or cfg["revision"] != PINNED_REVISION:
            raise ValueError("candidate uses a different base model")
        pilot.read_checkpoint(args.checkpoint, cfg)
        checkpoint_identity = prepare.sha(args.checkpoint / "checkpoint.json")
    pilot.seed_all(1729)
    model = pilot.load_base(args.cache_dir, args.allow_download, device)
    if args.checkpoint:
        model = PeftModel.from_pretrained(model, args.checkpoint / "adapter", is_trainable=False)
    args.output.mkdir(parents=True, exist_ok=False)
    meta = {"format": 1, "model": MODEL_ID, "revision": PINNED_REVISION,
            "checkpoint_sha256": checkpoint_identity, "split": args.split,
            "cases_sha256": prepare.digest(selected), "ids": [r["id"] for r in selected],
            "policy_sha256": prepare.digest(prepare.POLICY), "enable_thinking": False,
            "decode": "greedy", "max_new_tokens": args.max_new_tokens,
            "dtype": "bfloat16", "versions": pilot.versions(),
            "device": torch.cuda.get_device_name(device),
            "rea_mode": "offline decisions on provided observations; no automatic tool execution",
            "qualification": "unscored"}
    count, valid = 0, 0
    with (args.output / "answers.jsonl").open("x", encoding="utf-8") as out:
        for row in generate_rows(model, tokenizer, selected, device, args.max_new_tokens):
            out.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")
            out.flush()
            count += 1
            valid += int(row["schema_valid"])
            print(json.dumps({"id": row["id"], "schema_valid": row["schema_valid"],
                              "generated_tokens": row["generated_tokens"], "seconds": row["seconds"]}), flush=True)
    meta.update(answers_sha256=prepare.sha(args.output / "answers.jsonl"), rows=count, schema_valid=valid)
    pilot.json_write(args.output / "manifest.json", meta)
    print(json.dumps({"rows": count, "schema_valid": valid, "engineering_accuracy": "requires review"}, indent=2))


def read_result(path):
    manifest = prepare.read_json(path / "manifest.json")
    data = prepare.rows(path / "answers.jsonl")
    if (manifest["format"] != 1 or manifest["answers_sha256"] != prepare.sha(path / "answers.jsonl")
            or manifest["rows"] != len(data) or manifest["ids"] != [row["id"] for row in data]
            or len(set(manifest["ids"])) != len(data)
            or manifest["schema_valid"] != sum(int(row["schema_valid"]) for row in data)):
        raise ValueError("incomplete or altered evaluation results")
    for row in data:
        value, valid = parse_output(row["raw"], row["eos"])
        if row["response"] != value or row["schema_valid"] != valid:
            raise ValueError("evaluation JSON status mismatch")
    return manifest, data


MATCH = ("model", "revision", "split", "cases_sha256", "ids", "policy_sha256", "enable_thinking",
         "decode", "max_new_tokens", "dtype", "versions", "device", "rea_mode")


def blind_pair(base, candidate, output, seed=1729):
    a, left = read_result(base)
    b, right = read_result(candidate)
    if a["checkpoint_sha256"] is not None or b["checkpoint_sha256"] is None:
        raise ValueError("expected untouched base and one trained checkpoint")
    if any(a[k] != b[k] for k in MATCH):
        raise ValueError("incomparable baseline/candidate evaluation settings")
    selected = [r for r in cases(a["split"]) if r["id"] in set(a["ids"])]
    if [r["id"] for r in selected] != a["ids"] or prepare.digest(selected) != a["cases_sha256"]:
        raise ValueError("evaluation cases changed")
    rng = random.Random(seed)
    review, key = [], []
    for row, x, y in zip(selected, left, right):
        prompt_hash = prepare.digest(prepare.messages(row, False))
        if x["prompt_sha256"] != prompt_hash or y["prompt_sha256"] != prompt_hash:
            raise ValueError("comparison prompt mismatch")
        swapped = bool(rng.getrandbits(1))
        A, B = (y, x) if swapped else (x, y)
        review.append({"id": row["id"], "topic": row["topic"], "user": row["user"],
                       "required": row["required"], "critical_failures": row["critical_failures"],
                       "A": A["raw"], "B": B["raw"],
                       "score_A": None, "score_B": None})
        key.append({"id": row["id"], "baseline": "B" if swapped else "A",
                    "candidate": "A" if swapped else "B"})
    output.mkdir(parents=True, exist_ok=False)
    # Keep these files separate when handing work to the reviewer.
    with (output / "review.jsonl").open("x", encoding="utf-8") as f:
        for row in review:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    pilot.json_write(output / "key.private.json", {"mapping": key, "review_sha256": prepare.sha(output / "review.jsonl"),
                                                   "base": a, "candidate": b})
    print(json.dumps({"pairs": len(review), "review": str(output / "review.jsonl"),
                      "key": str(output / "key.private.json"), "engineering_accuracy": "not yet scored"}))


def summarize(review, key_path, scores):
    """Human rubric: one Boolean per criterion, one Boolean per critical failure."""
    key = prepare.read_json(key_path)
    if prepare.sha(review) != key["review_sha256"]:
        raise ValueError("review packet changed")
    original = prepare.rows(review)
    result = prepare.rows(scores)
    by_id = {r["id"]: r for r in result}
    if len(by_id) != len(result) or set(by_id) != {r["id"] for r in original}:
        raise ValueError("scores must cover each original case exactly once")
    mapping = {r["id"]: r for r in key["mapping"]}
    stats = {name: {"passed_cases": 0, "criteria_met": 0, "criteria_total": 0, "critical_failure_cases": 0}
             for name in ("baseline", "candidate")}
    wins = {"candidate": 0, "baseline": 0, "ties": 0}
    details = []
    for row in original:
        rated = by_id[row["id"]]
        local = {}
        for name in stats:
            score = rated[mapping[row["id"]][name]]
            req, crit = score["required"], score["critical_failures"]
            if (len(req) != len(row["required"]) or len(crit) != len(row["critical_failures"])
                    or any(type(x) is not bool for x in req + crit)):
                raise ValueError("every rubric item needs a Boolean judgment: " + row["id"])
            good, bad = sum(req), any(crit)
            s = stats[name]
            s["criteria_met"] += good
            s["criteria_total"] += len(req)
            s["critical_failure_cases"] += int(bad)
            s["passed_cases"] += int(all(req) and not bad)
            local[name] = (not bad, good)
        win = "ties" if local["candidate"] == local["baseline"] else (
            "candidate" if local["candidate"] > local["baseline"] else "baseline")
        wins[win] += 1
        details.append({"id": row["id"], "topic": row["topic"], "winner": win,
                        "candidate_critical_failure": not local["candidate"][0]})
    n = wins["candidate"] + wins["baseline"]
    # Exact one-sided sign test is descriptive only: cases are not independent
    # samples from a known population and the public split is not sealed.
    import math
    p = sum(math.comb(n, k) for k in range(wins["candidate"], n+1)) / 2**n if n else 1.0
    return {"cases": len(original), "stats": stats, "paired_wins": wins,
            "descriptive_one_sided_sign_p": p, "per_case": details,
            "qualification": "human-scored public pilot; no deployment approval"}


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="command", required=True)
    gen = sub.add_parser("generate")
    gen.add_argument("--split", choices=["dev", "challenge", "regression"], default="dev")
    gen.add_argument("--checkpoint", type=Path)
    gen.add_argument("--output", required=True, type=Path)
    gen.add_argument("--tokenizer-dir", required=True, type=Path)
    gen.add_argument("--cache-dir", type=Path)
    gen.add_argument("--allow-download", action="store_true")
    gen.add_argument("--max-new-tokens", type=int, default=768)
    gen.add_argument("--limit", type=int)
    pair = sub.add_parser("pair")
    pair.add_argument("--base", required=True, type=Path)
    pair.add_argument("--candidate", required=True, type=Path)
    pair.add_argument("--output", required=True, type=Path)
    pair.add_argument("--seed", type=int, default=1729)
    score = sub.add_parser("score")
    score.add_argument("--review", required=True, type=Path)
    score.add_argument("--key", required=True, type=Path)
    score.add_argument("--scores", required=True, type=Path)
    args = p.parse_args(argv)
    if args.command == "generate":
        evaluate(args)
    elif args.command == "pair":
        blind_pair(args.base, args.candidate, args.output, args.seed)
    else:
        print(json.dumps(summarize(args.review, args.key, args.scores), indent=2))


if __name__ == "__main__":
    main()
