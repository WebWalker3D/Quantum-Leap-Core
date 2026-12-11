# SPDX-License-Identifier: CPAL-1.0
# Copyright (c) 2026 Blaine Bouvier. See LICENSE.
"""Exact, CPU-only Ziggy token accounting and assistant-target preparation.

Only the two pinned Qwen tokenizer files may be downloaded. No model code or
weights are loaded. The official chat template is rendered in a Jinja sandbox;
the complete conversation is tokenized once, then checked against the exact
inference prefix. A boundary mismatch or overlong example fails closed instead
of losing answer tokens. Public input is simple three-message text SFT only.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import math
import os
from pathlib import Path
import tempfile
from typing import Any
import urllib.request

MODEL_ID = "Qwen/Qwen3-1.7B"
PINNED_REVISION = "70d244cc86ccca08cf5af4e1e306ecf908b1ad5e"
ASSET_HASHES = {
    "tokenizer.json": "aeb13307a71acd8fe81861d94ad54ab689df773318809eed3cbe794b4492dae4",
    "tokenizer_config.json": "d5d09f07b48c3086c508b30d1c9114bd1189145b74e982a265350c923acd8101",
}
MAX_ASSET_BYTES = 16 * 1024 * 1024
MODEL_CONTEXT_LENGTH = 32768  # Model card; tokenizer_config advertises more.


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _download_asset(name: str, directory: Path) -> Path:
    """Download one allowlisted immutable asset, checking bytes before publish."""
    if name not in ASSET_HASHES:
        raise ValueError("unsupported tokenizer asset")
    url = f"https://huggingface.co/{MODEL_ID}/resolve/{PINNED_REVISION}/{name}"
    directory.mkdir(parents=True, exist_ok=True)
    with urllib.request.urlopen(url, timeout=60) as response:
        data = response.read(MAX_ASSET_BYTES + 1)
    if len(data) > MAX_ASSET_BYTES:
        raise ValueError(f"tokenizer asset too large: {name}")
    if hashlib.sha256(data).hexdigest() != ASSET_HASHES[name]:
        raise ValueError(f"tokenizer asset checksum mismatch: {name}")
    target = directory / name
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=directory, prefix=".ziggy-", delete=False) as f:
            temporary = Path(f.name)
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temporary, target)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return target


def validate_messages(messages: Any, reserved: tuple[str, ...] = ()) -> None:
    """Reject schema/control-token injection before chat rendering.

    These are curated training strings, not arbitrary runtime conversations.
    Literal model delimiters must be described in words in the corpus rather
    than interpreted as a new role, a tool call, or a hidden reasoning block.
    """
    if not isinstance(messages, list) or len(messages) != 3:
        raise ValueError("expected exactly system, user, assistant messages")
    for message, role in zip(messages, ("system", "user", "assistant")):
        if not isinstance(message, dict) or set(message) != {"role", "content"}:
            raise ValueError("each message requires only role and content")
        if message["role"] != role:
            raise ValueError("expected exactly system, user, assistant messages")
        content = message["content"]
        if not isinstance(content, str) or not content.strip():
            raise ValueError("message content must be nonempty text")
        if any(token in content for token in reserved):
            raise ValueError("literal tokenizer control token in training content")
    # The official template strips leading newlines from the last answer.
    # Reject them, rather than silently changing a caller's target text.
    if messages[-1]["content"].startswith("\n"):
        raise ValueError("assistant content must not start with a newline")


def mask_completion(full_ids: list[int], prefix_ids: list[int], eos_id: int,
                    max_length: int | None = None) -> dict[str, Any]:
    """Mask a verified token boundary, supervise one EOS, and never truncate.

    ``full_ids`` must already end exactly at the last assistant EOS. Keeping
    this pure makes incorrect prefix handling testable without dependencies.
    """
    if not prefix_ids or len(full_ids) <= len(prefix_ids):
        raise ValueError("missing inference prefix or assistant target")
    if full_ids[:len(prefix_ids)] != prefix_ids:
        raise ValueError("chat-template token prefix mismatch; refusing unsafe labels")
    if full_ids[-1] != eos_id or eos_id in full_ids[len(prefix_ids):-1]:
        raise ValueError("assistant target requires exactly one final EOS")
    if len(full_ids) - len(prefix_ids) < 2:
        raise ValueError("assistant target contains no content tokens")
    if max_length is not None:
        if isinstance(max_length, bool) or not isinstance(max_length, int) or max_length < 1:
            raise ValueError("max_length must be a positive integer")
        if len(full_ids) > max_length:
            raise ValueError(f"example has {len(full_ids)} tokens, exceeds {max_length}; no truncation")
    prompt_tokens = len(prefix_ids)
    return {
        "input_ids": list(full_ids),
        "attention_mask": [1] * len(full_ids),
        "labels": [-100] * prompt_tokens + full_ids[prompt_tokens:],
        "prompt_tokens": prompt_tokens,
        "answer_tokens": len(full_ids) - prompt_tokens,
        "total_tokens": len(full_ids),
    }


class QwenTokenizer:
    """Pinned Qwen3 tokenizer and its official non-thinking text template.

    ``source`` is MODEL_ID (download to cache if needed) or a directory with
    the exact pinned tokenizer.json and tokenizer_config.json. Local files
    must pass the same checksums as downloaded files. Other models/revisions
    require a deliberate code/fixture update, not a silently mutable setting.
    """

    def __init__(self, source: str | Path = MODEL_ID,
                 revision: str = PINNED_REVISION, *,
                 cache_dir: str | Path | None = None,
                 local_files_only: bool = False):
        if revision != PINNED_REVISION:
            raise ValueError("unsupported revision; use the pinned Ziggy base tokenizer")
        try:
            from tokenizers import Tokenizer
            from jinja2.sandbox import ImmutableSandboxedEnvironment
        except ImportError as exc:
            raise RuntimeError("install training/requirements-tokenizer.txt in a separate venv") from exc
        remote = str(source) == MODEL_ID
        directory = (Path(cache_dir).expanduser() if cache_dir else
                     Path.home() / ".cache" / "quantum-leap-core" / "ziggy-tokenizer" / revision)
        if not remote:
            directory = Path(source).expanduser()
            if not directory.is_dir():
                raise ValueError("source must be Qwen/Qwen3-1.7B or an existing tokenizer directory")
        for name, expected in ASSET_HASHES.items():
            path = directory / name
            if not path.is_file():
                if local_files_only or not remote:
                    raise FileNotFoundError(f"missing pinned tokenizer asset: {path}")
                _download_asset(name, directory)
            if path.stat().st_size > MAX_ASSET_BYTES or _digest(path) != expected:
                raise ValueError(f"tokenizer checksum mismatch: {path}")
        config = json.loads((directory / "tokenizer_config.json").read_text(encoding="utf-8"))
        self.tokenizer = Tokenizer.from_file(str(directory / "tokenizer.json"))
        self.tokenizer.no_padding()
        self.tokenizer.no_truncation()
        env = ImmutableSandboxedEnvironment(trim_blocks=True, lstrip_blocks=True,
                                          extensions=["jinja2.ext.loopcontrols"])
        self.template = env.from_string(config["chat_template"])
        self.eos_token = config["eos_token"]
        self.eos_id = self.tokenizer.token_to_id(self.eos_token)
        self.pad_id = self.tokenizer.token_to_id(config["pad_token"])
        if self.eos_id != 151645 or self.pad_id != 151643:
            raise ValueError("unexpected Qwen special-token mapping")
        self.reserved = tuple(value["content"] for value in config["added_tokens_decoder"].values())
        self.metadata = {
            "model": MODEL_ID,
            "revision": revision,
            "assets_sha256": dict(ASSET_HASHES),
            "enable_thinking": False,
            "loss": "assistant_content_and_eos_only",
            "prompt_includes_empty_think_block": True,
            "truncation": False,
            "packing": False,
            "tokenizers_version": importlib.metadata.version("tokenizers"),
            "jinja2_version": importlib.metadata.version("Jinja2"),
        }

    def render(self, messages: list[dict[str, str]], *, generation_prompt: bool) -> str:
        """Render the pinned official template; encode() validates the input."""
        return self.template.render(messages=messages, tools=None,
                                    add_generation_prompt=generation_prompt,
                                    enable_thinking=False)

    def encode(self, messages: list[dict[str, str]],
               max_length: int | None = None) -> dict[str, Any]:
        validate_messages(messages, self.reserved)
        full_text = self.render(messages, generation_prompt=False)
        prefix_text = self.render(messages[:-1], generation_prompt=True)
        if not full_text.startswith(prefix_text):
            raise ValueError("chat-template text prefix mismatch")
        if not full_text.endswith(self.eos_token + "\n"):
            raise ValueError("unexpected assistant turn termination")
        # Drop only the template's terminal newline. EOS remains a target;
        # no independently tokenized answer is concatenated to the prompt.
        full_ids = self.tokenizer.encode(full_text[:-1], add_special_tokens=False).ids
        prefix_ids = self.tokenizer.encode(prefix_text, add_special_tokens=False).ids
        limit = MODEL_CONTEXT_LENGTH if max_length is None else max_length
        if isinstance(limit, int) and limit > MODEL_CONTEXT_LENGTH:
            raise ValueError(f"max_length exceeds model context {MODEL_CONTEXT_LENGTH}")
        return mask_completion(full_ids, prefix_ids, self.eos_id, limit)


def batch_padding_report(lengths: list[int], batch_size: int = 8) -> dict[str, int | float]:
    """Report exact padded-token counts for given lengths, not GPU speedups.

    Sorting is a preparation estimate. A real trainer should shuffle length
    buckets between epochs, keep examples independent, and mask padding. This
    deliberately does not concatenate unrelated examples into causal context.
    """
    if isinstance(batch_size, bool) or not isinstance(batch_size, int) or batch_size < 1:
        raise ValueError("batch_size must be a positive integer")
    if not lengths or any(isinstance(n, bool) or not isinstance(n, int) or n < 1 for n in lengths):
        raise ValueError("lengths must be nonempty positive integers")
    def padded(order):
        return sum(max(order[i:i + batch_size]) * len(order[i:i + batch_size])
                   for i in range(0, len(order), batch_size))
    raw = sum(lengths)
    original, bucketed = padded(lengths), padded(sorted(lengths))
    return {
        "examples": len(lengths),
        "batch_size": batch_size,
        "batches": math.ceil(len(lengths) / batch_size),
        "real_tokens": raw,
        "original_order_padded_tokens": original,
        "length_sorted_padded_tokens": bucketed,
        "length_sorted_padding_fraction": (bucketed - raw) / bucketed,
        "saved_padding_tokens": original - bucketed,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, help="JSONL objects with messages; optional id")
    parser.add_argument("--tokenizer", default=MODEL_ID, help="pinned model ID or local asset directory")
    parser.add_argument("--cache-dir", type=Path)
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--max-length", type=int, default=4096)
    parser.add_argument("--batch-size", type=int, default=8)
    parser.add_argument("--export", type=Path, help="new JSONL file with pretokenized assistant-only labels")
    args = parser.parse_args()
    tokenizer = QwenTokenizer(args.tokenizer, cache_dir=args.cache_dir, local_files_only=args.offline)
    encoded = []
    for number, line in enumerate(args.input.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        row = json.loads(line)
        try:
            item = tokenizer.encode(row["messages"], max_length=args.max_length)
        except (KeyError, ValueError) as exc:
            raise ValueError(f"line {number}: {exc}") from exc
        item["id"] = row.get("id", f"line-{number}")
        encoded.append(item)
    lengths = [row["total_tokens"] for row in encoded]
    report = {
        "tokenizer": tokenizer.metadata,
        "input_sha256": _digest(args.input),
        "total_tokens": sum(lengths),
        "prompt_tokens": sum(row["prompt_tokens"] for row in encoded),
        "answer_tokens": sum(row["answer_tokens"] for row in encoded),
        "max_example_tokens": max(lengths) if lengths else 0,
        "padding": batch_padding_report(lengths, args.batch_size),
    }
    if args.export:
        with args.export.open("x", encoding="utf-8") as stream:
            for row in encoded:
                stream.write(json.dumps(row, separators=(",", ":"), ensure_ascii=False) + "\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
