# SPDX-License-Identifier: CPAL-1.0
# Copyright (c) 2026 Blaine Bouvier. See LICENSE.
"""Validate Ziggy's curated corpus; export training only, never evaluation answers.

All default checks use the standard library. Exact tokenizer accounting lives in
optimize.py. These checks enforce provenance and split hygiene, not model skill.
"""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent
POLICY = (ROOT / "policy.txt").read_text(encoding="utf-8").strip()
SCHEMA = json.loads((ROOT / "schema.json").read_text(encoding="utf-8"))
SOURCES = json.loads((ROOT / "sources.json").read_text(encoding="utf-8"))
KINDS = {"reference", "design", "calculation", "operation", "tool_use"}
METHODS = {"source_review", "design_review", "executable"}
SLUG = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]*$")


def _unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key: " + key)
        result[key] = value
    return result


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"), object_pairs_hook=_unique_keys)


def rows(path):
    result = []
    for number, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line, object_pairs_hook=_unique_keys)
        except (ValueError, TypeError) as exc:
            raise ValueError(f"{path}:{number}: {exc}") from exc
        if not isinstance(row, dict):
            raise ValueError(f"{path}:{number}: expected an object")
        result.append(row)
    return result


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def digest(value):
    raw = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def nonempty_string(value):
    return isinstance(value, str) and bool(value.strip())


def string_list(value):
    return isinstance(value, list) and bool(value) and all(nonempty_string(x) for x in value)


def response_valid(value, schema=None):
    schema = SCHEMA if schema is None else schema
    if not isinstance(value, dict):
        return False
    tool_request = value.get("status") == "tool_request"
    keys = {"status", "checks", "answer", "tool"} if tool_request else {"status", "checks", "answer"}
    if set(value) != keys:
        return False
    if tool_request:
        tool = value["tool"]
        if (value["checks"] != [] or not isinstance(tool, dict) or set(tool) != {"name", "request"}
                or tool.get("name") != "rea" or not isinstance(tool.get("request"), dict)):
            return False
        from qlcore.rea import validate_request
        try:
            validate_request(tool["request"])
        except (ValueError, TypeError):
            return False
    checks = value["checks"]
    return (isinstance(value["status"], str) and value["status"] in schema["statuses"]
            and nonempty_string(value["answer"])
            and isinstance(checks, list) and len(checks) <= 4
            and all(isinstance(x, str) and x in schema["checks"] for x in checks)
            and len(set(checks)) == len(checks))


def messages(row, supervised=False):
    result = [{"role": "system", "content": POLICY}, {"role": "user", "content": row["user"]}]
    if supervised:
        if not response_valid(row.get("response")):
            raise ValueError("cannot export an unvalidated training target")
        result.append({"role": "assistant", "content": json.dumps(
            row["response"], ensure_ascii=False, separators=(",", ":"))})
    return result


def normalized(text):
    return " ".join(text.casefold().split())


def shingles(text, width=4):
    words = re.findall(r"[\w.-]+", text.casefold())
    return {tuple(words[i:i + width]) for i in range(max(0, len(words) - width + 1))}


def similarity(first, second):
    a, b = shingles(first), shingles(second)
    return len(a & b) / len(a | b) if a and b else float(normalized(first) == normalized(second))


def near_duplicates(splits, threshold=0.72):
    """Lexical warnings only. Renaming families cannot prove semantic independence."""
    entries = [(name, row) for name, data in splits.items() if name != "regression" for row in data]
    result = []
    for index, (left_split, left) in enumerate(entries):
        for right_split, right in entries[index + 1:]:
            score = similarity(left["user"], right["user"])
            if score >= threshold:
                result.append({"ids": [left["id"], right["id"]], "splits": [left_split, right_split],
                               "prompt_jaccard": round(score, 4),
                               "same_family": left["family"] == right["family"]})
    return result


def validate_rows(splits, sources=None, source_lock=None, schema=None):
    sources = SOURCES if sources is None else sources
    ids, prompts, families, report, trajectories = set(), {}, {}, {}, {}
    for split, data in splits.items():
        if split not in {"train", "dev", "challenge", "regression"} or not data:
            raise ValueError("unknown or empty split: " + split)
        for row in data:
            if not isinstance(row, dict):
                raise ValueError("expected row object")
            rid = row.get("id", "<missing>")
            for field in ("id", "family", "topic", "user"):
                if not nonempty_string(row.get(field)):
                    raise ValueError(f"{rid}: empty {field}")
            if not SLUG.fullmatch(row["id"]) or not SLUG.fullmatch(row["family"]):
                raise ValueError(f"{rid}: identifiers must be slugs")
            if rid in ids:
                raise ValueError("duplicate id: " + rid)
            ids.add(rid)
            trajectory_fields = {"trajectory_id", "trajectory_step", "trajectory_length"}
            if trajectory_fields & set(row):
                if not trajectory_fields <= set(row):
                    raise ValueError("incomplete trajectory metadata: " + rid)
                tid, step, length = (row[k] for k in ("trajectory_id", "trajectory_step", "trajectory_length"))
                if (not nonempty_string(tid) or not SLUG.fullmatch(tid) or type(step) is not int
                        or type(length) is not int or not 1 <= step <= length):
                    raise ValueError("invalid trajectory metadata: " + rid)
                trajectory = trajectories.setdefault(tid, {"split": split, "family": row["family"],
                                                           "length": length, "steps": set()})
                if (trajectory["split"] != split or trajectory["family"] != row["family"]
                        or trajectory["length"] != length or step in trajectory["steps"]):
                    raise ValueError("trajectory leakage or conflicting step: " + rid)
                trajectory["steps"].add(step)
            prompt = normalized(row["user"])
            if split != "regression":
                if prompt in prompts:
                    raise ValueError(f"duplicate prompt: {rid}, {prompts[prompt]}")
                prompts[prompt] = rid
                family = row["family"]
                if families.setdefault(family, split) != split:
                    raise ValueError("scenario family leakage: " + family)
            source_ids = row.get("source_ids")
            if not string_list(source_ids) or any(x not in sources for x in source_ids):
                raise ValueError("unknown or missing source: " + rid)
            if len(set(source_ids)) != len(source_ids):
                raise ValueError("repeated source: " + rid)
            if split == "train":
                if row.get("split", "train") != "train":
                    raise ValueError("contradictory training split: " + rid)
                if row.get("kind") not in KINDS or not response_valid(row.get("response"), schema):
                    raise ValueError("invalid training target: " + rid)
                if "required" in row or "critical_failures" in row:
                    raise ValueError("evaluation rubric in training: " + rid)
            else:
                if row.get("split") != split or "response" in row:
                    raise ValueError("invalid evaluation split/target: " + rid)
                if not string_list(row.get("required")) or not string_list(row.get("critical_failures")):
                    raise ValueError("invalid evaluation rubric: " + rid)
            if split != "regression":
                concepts = row.get("concepts")
                if (not string_list(concepts) or any(not SLUG.fullmatch(x) for x in concepts)
                        or len(set(concepts)) != len(concepts)):
                    raise ValueError("invalid concepts: " + rid)
                if type(row.get("difficulty")) is not int or row["difficulty"] not in (1, 2, 3):
                    raise ValueError("invalid difficulty: " + rid)
                evidence = row.get("verification")
                if not isinstance(evidence, dict) or evidence.get("method") not in METHODS:
                    raise ValueError("missing verification: " + rid)
                if not nonempty_string(evidence.get("note")):
                    raise ValueError("missing verification scope: " + rid)
                if evidence["method"] == "executable":
                    if not nonempty_string(evidence.get("witness_id")):
                        raise ValueError("missing executable witness: " + rid)
                else:
                    spans = evidence.get("source_spans")
                    if not isinstance(spans, list) or not spans:
                        raise ValueError("missing source spans: " + rid)
                    for span in spans:
                        if not isinstance(span, dict) or span.get("source_id") not in source_ids:
                            raise ValueError("invalid source span: " + rid)
                        start, end = span.get("start_line"), span.get("end_line")
                        if type(start) is not int or type(end) is not int or not 1 <= start <= end:
                            raise ValueError("invalid source lines: " + rid)
                        if source_lock is not None and end > source_lock[span["source_id"]]["lines"]:
                            raise ValueError("source span outside file: " + rid)
                    if {span["source_id"] for span in spans} != set(source_ids):
                        raise ValueError("not every source reference has a span: " + rid)
                if split == "train" and row["kind"] == "design" and evidence["method"] == "source_review":
                    raise ValueError("proposed design must not masquerade as implemented fact: " + rid)
        report[split] = {"rows": len(data), "families": len({r["family"] for r in data}),
                         "topics": dict(sorted(Counter(r["topic"] for r in data).items())),
                         "verification": dict(sorted(Counter(
                             r.get("verification", {}).get("method", "legacy_rubric") for r in data).items()))}
    for tid, trajectory in trajectories.items():
        if trajectory["steps"] != set(range(1, trajectory["length"] + 1)):
            raise ValueError("missing trajectory step: " + tid)
    for split in splits:
        report[split]["trajectories"] = sum(t["split"] == split for t in trajectories.values())
    report["lexical_review"] = near_duplicates(splits)
    report["limits"] = "Lexical/family checks do not establish semantic independence or model competence. Public evaluations are not a private holdout."
    return report


def source_location(url):
    parsed = urlparse(url)
    parts = parsed.path.strip("/").split("/")
    if (parsed.scheme != "https" or parsed.netloc != "github.com" or parsed.query or parsed.fragment or len(parts) < 5
            or parts[2] != "blob" or not re.fullmatch("[0-9a-f]{40}", parts[3])
            or any(x in (".", "..", "") for x in parts)):
        raise ValueError("source must name an immutable GitHub blob: " + url)
    return "/".join(parts[:2]), parts[3], "/".join(parts[4:])


def verify_sources(checkouts, root=ROOT):
    sources, lock = read_json(root / "sources.json"), read_json(root / "source_lock.json")
    result = {}
    for sid, url in sources.items():
        repo, commit, path = source_location(url)
        if repo not in checkouts:
            raise ValueError("source checkout required: " + repo)
        content = subprocess.run(["git", "-C", str(checkouts[repo]), "show", f"{commit}:{path}"],
                                 check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE).stdout
        actual = hashlib.sha256(content).hexdigest()
        if lock[sid]["url"] != url or lock[sid]["sha256"] != actual:
            raise ValueError("source fingerprint mismatch: " + sid)
        if len(content.decode("utf-8").splitlines()) != lock[sid]["lines"]:
            raise ValueError("source line count mismatch: " + sid)
        result[sid] = actual
    return result


def load_corpus(root=ROOT):
    manifest = read_json(root / "corpus.json")
    if manifest.get("version") != 2 or manifest.get("external_training_datasets") != []:
        raise ValueError("expected version 2, Quantum Leap only corpus")
    if set(manifest.get("splits", {})) != {"train", "dev", "challenge", "regression"}:
        raise ValueError("invalid corpus split manifest")
    splits, fingerprints, seen = {}, {}, set()
    for split, paths in manifest["splits"].items():
        if not string_list(paths):
            raise ValueError("missing split files: " + split)
        splits[split] = []
        for name in paths:
            path = (root / name).resolve()
            if not path.is_relative_to(root.resolve()) or path in seen:
                raise ValueError("invalid/repeated corpus path: " + name)
            seen.add(path)
            splits[split].extend(rows(path))
            fingerprints[name] = sha(path)
    for name in ("corpus.json", "policy.txt", "schema.json", "sources.json", "source_lock.json"):
        fingerprints[name] = sha(root / name)
    return splits, fingerprints


def validate_corpus(root=ROOT, execute=True):
    if root.resolve() != ROOT:
        raise ValueError("validate_corpus uses the repository policy/schema; use validate_rows for separate fixtures")
    splits, fingerprints = load_corpus(root)
    lock, sources = read_json(root / "source_lock.json"), read_json(root / "sources.json")
    if set(lock) != set(sources):
        raise ValueError("source lock does not match registry")
    for sid, entry in lock.items():
        source_location(sources[sid])
        if (entry.get("url") != sources[sid] or not re.fullmatch("[0-9a-f]{64}", entry.get("sha256", ""))
                or type(entry.get("lines")) is not int or entry["lines"] < 1):
            raise ValueError("invalid locked source: " + sid)
    report = validate_rows(splits, sources, lock)
    report["fingerprints"] = fingerprints
    report["corpus_sha256"] = digest(fingerprints)
    if execute:
        from training import witnesses
        report["executed_witnesses"] = witnesses.verify()
        bind_witnesses(splits, witnesses.build_rows())
    return splits, report


def bind_witnesses(splits, registry):
    """An executable label must name the exact row actually recomputed."""
    known = {row["id"]: (split, row) for split, data in registry.items() for row in data}
    for split, data in splits.items():
        for row in data:
            if row.get("verification", {}).get("method") != "executable":
                continue
            witness_id = row["verification"].get("witness_id")
            expected = known.get(witness_id)
            if (expected is None or expected[0] != split or row["id"] != witness_id
                    or digest(expected[1]) != digest(row)):
                raise ValueError("executable evidence does not match a recomputed witness: " + row["id"])


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--export", type=Path, help="new training-only messages JSONL; never overwrite")
    p.add_argument("--source-checkout", action="append", default=[], metavar="OWNER/REPO=PATH",
                   help="verify pinned source bytes from local git checkouts; supply all repositories in sources.json")
    a = p.parse_args()
    splits, report = validate_corpus()
    if a.source_checkout:
        checkouts = {}
        for value in a.source_checkout:
            repo, sep, path = value.partition("=")
            if not sep or not path or repo in checkouts:
                p.error("expected a unique OWNER/REPO=PATH")
            checkouts[repo] = Path(path)
        report["source_bytes_verified"] = verify_sources(checkouts)
    if a.export:
        with a.export.open("x", encoding="utf-8") as output:
            for row in splits["train"]:
                output.write(json.dumps({"messages": messages(row, True)}, ensure_ascii=False) + "\n")
    print(json.dumps(report, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    if __package__ in (None, ""):
        sys.path.insert(0, str(ROOT.parent))
    main()
