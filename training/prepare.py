# SPDX-License-Identifier: CPAL-1.0
# Copyright (c) 2026 Blaine Bouvier. See LICENSE.
"""Validate curriculum and export only supervised training conversations."""
import argparse
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
POLICY = (ROOT / "policy.txt").read_text().strip()
SCHEMA = json.loads((ROOT / "schema.json").read_text())
SOURCES = json.loads((ROOT / "sources.json").read_text())


def rows(path):
    return [json.loads(line) for line in Path(path).read_text().splitlines() if line.strip()]


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def response_valid(value):
    return (isinstance(value, dict) and set(value) == {"status", "checks", "answer"}
            and value["status"] in SCHEMA["statuses"]
            and isinstance(value["answer"], str) and bool(value["answer"].strip())
            and isinstance(value["checks"], list) and len(value["checks"]) <= 4
            and all(isinstance(x, str) and x in SCHEMA["checks"] for x in value["checks"])
            and len(set(value["checks"])) == len(value["checks"]))


def validate(train, dev, holdout):
    ids, prompts, families, report = set(), set(), {}, {}
    for split, path in (("train", train), ("dev", dev), ("holdout", holdout)):
        data = rows(path)
        if not data:
            raise ValueError("empty split: " + split)
        for row in data:
            rid, family, prompt = row["id"], row["family"], row["user"]
            if not all(isinstance(x, str) and x.strip() for x in (rid, family, prompt)):
                raise ValueError("empty identifier or prompt")
            normalized = " ".join(prompt.casefold().split())
            if rid in ids or normalized in prompts:
                raise ValueError("duplicate: " + rid)
            ids.add(rid)
            prompts.add(normalized)
            if families.setdefault(family, split) != split:
                raise ValueError("family leakage: " + family)
            if not row["source_ids"] or any(x not in SOURCES for x in row["source_ids"]):
                raise ValueError("unknown source: " + rid)
            if split == "train":
                if not response_valid(row["response"]):
                    raise ValueError("invalid response: " + rid)
            elif row["split"] != split or not row["required"] or not row["critical_failures"]:
                raise ValueError("invalid challenge rubric: " + rid)
        report[split] = {"rows": len(data), "sha256": sha(path)}
    return report


def messages(row, supervised=False):
    result = [{"role": "system", "content": POLICY}, {"role": "user", "content": row["user"]}]
    if supervised:
        result.append({"role": "assistant", "content": json.dumps(row["response"], ensure_ascii=False)})
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--train", type=Path, default=ROOT / "data/train.jsonl")
    p.add_argument("--dev", type=Path, default=ROOT / "data/dev.jsonl")
    p.add_argument("--holdout", type=Path, default=ROOT / "data/holdout.jsonl")
    p.add_argument("--export", type=Path)
    a = p.parse_args()
    print(json.dumps(validate(a.train, a.dev, a.holdout), indent=2))
    if a.export:
        with a.export.open("x", encoding="utf-8") as f:
            for row in rows(a.train):
                f.write(json.dumps({"messages": messages(row, True)}, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
