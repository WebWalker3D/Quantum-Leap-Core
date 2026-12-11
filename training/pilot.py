# SPDX-License-Identifier: CPAL-1.0
# Copyright (c) 2026 Blaine Bouvier. See LICENSE.
"""Ziggy's bounded, single-device LoRA pilot. No GPU rental is performed."""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import fcntl
import importlib.metadata
import json
import math
import os
from pathlib import Path
import random
import re
import shutil
import sys
import tempfile
import time

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from training import prepare, optimize
from training.tokenization import MODEL_ID, PINNED_REVISION, ASSET_HASHES, QwenTokenizer

EOS, PAD = 151645, 151643
PACKET_FILES = {"train.messages.jsonl", "train.tokens.jsonl", "batches.json", "report.json"}
PACKET_FILE_LIMIT = 256 * 1024 * 1024


@dataclass
class Packet:
    records: dict
    batches: list
    identity: str
    batch_size: int


def validate_record(row, eos=EOS, vocab_limit=151936):
    fields = {"id", "input_ids", "attention_mask", "labels", "prompt_tokens",
              "answer_tokens", "total_tokens"}
    if set(row) != fields or not isinstance(row["id"], str) or not row["id"]:
        raise ValueError("invalid token record fields")
    ids, mask, labels = row["input_ids"], row["attention_mask"], row["labels"]
    if not all(isinstance(x, list) for x in (ids, mask, labels)):
        raise ValueError("token arrays required")
    n, p, a = row["total_tokens"], row["prompt_tokens"], row["answer_tokens"]
    if any(type(x) is not int for x in (n, p, a)) or not (p >= 1 and a >= 2 and p + a == n):
        raise ValueError("invalid prompt/answer lengths")
    if n > 32768 or len(ids) != n or len(mask) != n or len(labels) != n:
        raise ValueError("invalid token array lengths")
    if any(type(x) is not int or not 0 <= x < vocab_limit for x in ids):
        raise ValueError("token outside model vocabulary")
    if any(type(x) is not int or x != 1 for x in mask):
        raise ValueError("unpadded input must be fully attended")
    if any(type(x) is not int for x in labels) or labels != [-100] * p + ids[p:]:
        raise ValueError("assistant-only loss boundary is invalid")
    if ids[-1] != eos or eos in ids[p:-1]:
        raise ValueError("assistant target must end in exactly one EOS")


def checked_file(root, name):
    path = root / name
    if path.is_symlink() or not path.is_file() or path.stat().st_size > PACKET_FILE_LIMIT:
        raise ValueError("missing, symlinked or oversized packet file: " + name)
    return path


def load_packet(root, tokenizer):
    """Rebuild labels from the repository's actual selected training messages.

    A valid manifest alone does not establish that its token arrays are sound
    or that held-out cases were excluded. Re-tokenize every selected record and
    compare every ID, label and mask before loading model weights.
    """
    root = Path(root)
    manifest_path = checked_file(root, "manifest.json")
    manifest = prepare.read_json(manifest_path)
    if (manifest.get("format") != 1 or manifest.get("model_name") != "Ziggy"
            or set(manifest.get("artifacts", {})) != PACKET_FILES):
        raise ValueError("invalid or incomplete Ziggy packet manifest")
    for name, expected in manifest["artifacts"].items():
        if prepare.sha(checked_file(root, name)) != expected:
            raise ValueError("packet checksum mismatch: " + name)
    report = prepare.read_json(root / "report.json")
    splits, validated = prepare.validate_corpus()
    if manifest["corpus_sha256"] != validated["corpus_sha256"] or report["corpus_sha256"] != manifest["corpus_sha256"]:
        raise ValueError("packet corpus differs from current validated repository")
    if report["corpus_fingerprints"] != validated["fingerprints"]:
        raise ValueError("packet source fingerprints differ")
    fingerprints = report["pipeline_fingerprints"]
    if manifest["pipeline_sha256"] != prepare.digest(fingerprints):
        raise ValueError("pipeline fingerprint digest mismatch")
    repo = prepare.ROOT.parent
    for name, digest in fingerprints.items():
        path = (repo / name).resolve()
        if not path.is_relative_to(repo) or prepare.sha(path) != digest:
            raise ValueError("packet pipeline differs: " + name)
    meta = report["tokenizer"]
    if (meta["model"] != MODEL_ID or meta["revision"] != PINNED_REVISION
            or meta["assets_sha256"] != ASSET_HASHES or meta["enable_thinking"] is not False
            or meta["loss"] != "assistant_content_and_eos_only" or meta["truncation"] or meta["packing"]):
        raise ValueError("unsupported tokenizer or loss policy")
    known = {row["id"]: row for row in splits["train"]}
    records, messages = {}, {}
    for row in prepare.rows(root / "train.messages.jsonl"):
        rid = row["id"]
        if rid in messages or rid not in known or row["messages"] != prepare.messages(known[rid], True):
            raise ValueError("unrecognized or modified training message: " + rid)
        messages[rid] = row["messages"]
    for row in prepare.rows(root / "train.tokens.jsonl"):
        validate_record(row)
        rid = row["id"]
        if rid in records or rid not in messages:
            raise ValueError("unrecognized or duplicate token record: " + rid)
        expected = tokenizer.encode(messages[rid], max_length=report["tokens"]["max_allowed_sequence"])
        if row != {"id": rid, **expected}:
            raise ValueError("tokenization or label mismatch: " + rid)
        records[rid] = row
    if not records or set(records) != set(messages):
        raise ValueError("message/token IDs differ")
    for row in known.values():
        if row.get("trajectory_id") and row["id"] in records:
            if any(other.get("trajectory_id") == row["trajectory_id"] and other["id"] not in records
                   for other in known.values()):
                raise ValueError("partial investigation in selected packet")
    batches = prepare.read_json(root / "batches.json")
    batch_size, groups = batches["batch_size"], batches["batches"]
    if type(batch_size) is not int or not 1 <= batch_size <= 64 or batches["independent_sequences"] is not True:
        raise ValueError("invalid batch policy")
    if not isinstance(groups, list) or not groups or any(not isinstance(g, list) or not 1 <= len(g) <= batch_size for g in groups):
        raise ValueError("invalid batches")
    flat = [rid for group in groups for rid in group]
    if len(flat) != len(records) or set(flat) != set(records):
        raise ValueError("batch plan must cover every selected ID exactly once")
    costs = {rid: row["total_tokens"] for rid, row in records.items()}
    expected_groups = optimize.length_batches([known[rid] for rid in records], costs, batch_size, batches["seed"])
    if groups != expected_groups:
        raise ValueError("batch plan differs from pinned length-bucket procedure")
    n = sum(costs.values())
    a = sum(row["answer_tokens"] for row in records.values())
    if (report["selection"]["selected_rows"] != len(records)
            or report["tokens"]["selected_input"] != n
            or report["tokens"]["selected_prompt"] != n-a
            or report["tokens"]["selected_supervised_answer_and_eos"] != a):
        raise ValueError("packet token accounting mismatch")
    return Packet(records, groups, prepare.sha(manifest_path), batch_size)


def collate(rows, device, pad=PAD, multiple=8):
    """Pad each independent causal sequence; never rebuild assistant labels."""
    import torch
    width = math.ceil(max(len(row["input_ids"]) for row in rows) / multiple) * multiple
    def padded(key, value):
        return torch.tensor([row[key] + [value] * (width - len(row[key])) for row in rows],
                            dtype=torch.long, device=device)
    return {"input_ids": padded("input_ids", pad), "attention_mask": padded("attention_mask", 0),
            "labels": padded("labels", -100)}


def target_loss(model, batch):
    """Exact shifted causal CE on supervised positions only, in FP32.

    The Qwen3 decoder runs on the entire prompt+answer. Projecting only hidden
    states that predict supervised targets avoids allocating prompt logits.
    Only supported for the standard Qwen3 causal LM with ordinary LoRA.
    """
    import torch.nn.functional as F
    base = model.get_base_model() if hasattr(model, "get_base_model") else model
    if base.config.model_type != "qwen3":
        raise ValueError("target-only projection is qualified for Qwen3 only")
    hidden = base.model(input_ids=batch["input_ids"], attention_mask=batch["attention_mask"],
                        use_cache=False, return_dict=True).last_hidden_state
    labels = batch["labels"][:, 1:]
    valid = labels.ne(-100)
    if not valid.any():
        raise ValueError("batch has no shifted supervised targets")
    logits = base.lm_head(hidden[:, :-1, :][valid]).float()
    return F.cross_entropy(logits, labels[valid], reduction="sum")


def schedule(packet, epochs, accumulation, seed):
    """Shuffle existing buckets between epochs; never cross epoch boundaries."""
    if type(epochs) is not int or not 1 <= epochs <= 10 or type(accumulation) is not int or not 1 <= accumulation <= 64:
        raise ValueError("invalid epoch or accumulation count")
    result = []
    for epoch in range(1, epochs + 1):
        groups = [list(g) for g in packet.batches]
        rng = random.Random(seed + epoch)
        rng.shuffle(groups)
        for group in groups:
            rng.shuffle(group)
        for offset in range(0, len(groups), accumulation):
            result.append((epoch, groups[offset:offset + accumulation]))
    return result


def seed_all(seed):
    import torch
    random.seed(seed)
    torch.manual_seed(seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(seed)


def trainable(model):
    params = [(name, p) for name, p in model.named_parameters() if p.requires_grad]
    if not params or any("lora_" not in name for name, _ in params):
        raise ValueError("only LoRA parameters may be trainable")
    return params


def add_adapter(base, rank, alpha, dropout):
    from peft import LoraConfig, get_peft_model
    model = get_peft_model(base, LoraConfig(r=rank, lora_alpha=alpha,
                          lora_dropout=dropout, target_modules="all-linear",
                          bias="none", task_type="CAUSAL_LM"))
    trainable(model)
    return model


def synchronize(device):
    import torch
    if str(device).startswith("cuda"):
        torch.cuda.synchronize(device)


def new_state():
    return {"next_update": 0, "input_tokens": 0, "supervised_tokens": 0,
            "training_seconds": 0.0, "updates": []}


def train_updates(model, optimizer, packet, config, state, device, *,
                  deadline=None, stop_after=None, on_update=None, pad=PAD):
    """Commit updates only at optimizer boundaries; normalize by target tokens.

    Each accumulated microbatch uses its summed CE divided by the *whole
    update's* supervised token count. Unequal answer lengths therefore do not
    accidentally reweight short batches. Checkpoints only contain completed
    updates; a resumed update uses the same order and dropout seeds.
    """
    import torch
    plan = schedule(packet, config["epochs"], config["accumulation"], config["seed"])
    if not 0 <= state["next_update"] <= len(plan):
        raise ValueError("checkpoint step exceeds plan")
    params = [p for _, p in trainable(model)]
    model.train()
    for index in range(state["next_update"], len(plan)):
        if (deadline is not None and time.monotonic() >= deadline) or (stop_after is not None and index >= stop_after):
            break
        epoch, groups = plan[index]
        examples = [packet.records[rid] for group in groups for rid in group]
        target_count = sum(row["answer_tokens"] for row in examples)
        input_count = sum(row["total_tokens"] for row in examples)
        if target_count <= 0:
            raise ValueError("update has no supervised tokens")
        synchronize(device)
        started = time.monotonic()
        optimizer.zero_grad(set_to_none=True)
        loss_sum = 0.0
        for micro, group in enumerate(groups):
            seed_all(config["seed"] + index * 1009 + micro)
            batch = collate([packet.records[rid] for rid in group], device, pad=pad)
            loss = target_loss(model, batch)
            if not torch.isfinite(loss):
                raise FloatingPointError("nonfinite training loss")
            (loss / target_count).backward()
            loss_sum += float(loss.detach())
        norm = torch.nn.utils.clip_grad_norm_(params, config["max_grad_norm"], error_if_nonfinite=True)
        optimizer.step()
        optimizer.zero_grad(set_to_none=True)
        synchronize(device)
        seconds = time.monotonic() - started
        state["next_update"] = index + 1
        state["input_tokens"] += input_count
        state["supervised_tokens"] += target_count
        state["training_seconds"] += seconds
        metric = {"update": index + 1, "epoch": epoch, "input_tokens": input_count,
                  "supervised_tokens": target_count, "loss": loss_sum / target_count,
                  "grad_norm": float(norm), "seconds": seconds,
                  "input_tokens_per_second": input_count / max(seconds, 1e-9)}
        state["updates"].append(metric)
        end_epoch = index + 1 == len(plan) or plan[index + 1][0] != epoch
        if on_update is not None:
            on_update(metric, end_epoch, state)
    return state


def json_write(path, value):
    path.write_text(json.dumps(value, indent=2, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8")


def file_hashes(root):
    hashes = {}
    for path in sorted(root.rglob("*")):
        if path.is_symlink():
            raise ValueError("symlink in checkpoint")
        if path.is_file():
            name = str(path.relative_to(root))
            if name != "checkpoint.json":
                hashes[name] = prepare.sha(path)
    return hashes


def save_checkpoint(run, model, optimizer, config, state):
    """Publish a completed adapter+optimizer checkpoint by same-dir rename."""
    import torch
    run = Path(run)
    target = run / f"step-{state['next_update']:06d}"
    if target.exists() or target.is_symlink():
        raise FileExistsError("checkpoint already exists: " + str(target))
    tmp = Path(tempfile.mkdtemp(prefix=".checkpoint-", dir=run))
    try:
        model.save_pretrained(tmp / "adapter", safe_serialization=True)
        torch.save(optimizer.state_dict(), tmp / "optimizer.pt")
        json_write(tmp / "checkpoint.json", {"format": 1, "config_sha256": prepare.digest(config),
                                              "state": state, "artifacts": file_hashes(tmp)})
        if target.exists():
            raise FileExistsError(str(target))
        os.rename(tmp, target)
    finally:
        if tmp.exists():
            shutil.rmtree(tmp)
    return target


def read_checkpoint(path, config):
    path = Path(path)
    if path.is_symlink() or not path.is_dir() or (path / "checkpoint.json").is_symlink():
        raise ValueError("invalid checkpoint directory")
    data = prepare.read_json(path / "checkpoint.json")
    if (data.get("format") != 1 or data["config_sha256"] != prepare.digest(config)
            or data["artifacts"] != file_hashes(path)):
        raise ValueError("checkpoint provenance/checksum mismatch")
    if not {"adapter/adapter_config.json", "adapter/adapter_model.safetensors", "optimizer.pt"} <= set(data["artifacts"]):
        raise ValueError("checkpoint missing adapter or optimizer")
    state = data["state"]
    n = state["next_update"]
    if type(n) is not int or n < 1 or path.name != f"step-{n:06d}" or len(state["updates"]) != n:
        raise ValueError("checkpoint step metadata mismatch")
    if [x["update"] for x in state["updates"]] != list(range(1, n+1)):
        raise ValueError("checkpoint update history mismatch")
    if any(state[k] != sum(x[k] for x in state["updates"]) for k in ("input_tokens", "supervised_tokens")):
        raise ValueError("checkpoint token totals mismatch")
    return state


def latest_checkpoint(run):
    paths = sorted(p for p in run.iterdir() if re.fullmatch(r"step-[0-9]{6}", p.name))
    return paths[-1] if paths else None


def verify_resume_state(packet, config, state):
    plan = schedule(packet, config["epochs"], config["accumulation"], config["seed"])
    if state["next_update"] > len(plan):
        raise ValueError("checkpoint update exceeds plan")
    for metric, (epoch, groups) in zip(state["updates"], plan):
        examples = [packet.records[rid] for group in groups for rid in group]
        if (metric["epoch"] != epoch or metric["input_tokens"] != sum(x["total_tokens"] for x in examples)
                or metric["supervised_tokens"] != sum(x["answer_tokens"] for x in examples)):
            raise ValueError("checkpoint does not match packet schedule")


def versions():
    return {name: importlib.metadata.version(name) for name in
            ("torch", "transformers", "peft", "accelerate", "safetensors", "tokenizers")}


def check_environment():
    import torch
    if not torch.cuda.is_available() or not torch.cuda.is_bf16_supported():
        raise RuntimeError("a BF16-capable CUDA device is required; no implicit CPU fallback")
    if int(os.environ.get("WORLD_SIZE", "1")) != 1:
        raise RuntimeError("pilot supports exactly one training process")
    return torch.device("cuda:0")


def load_base(cache_dir, allow_download, device):
    import torch
    from transformers import AutoModelForCausalLM
    model = AutoModelForCausalLM.from_pretrained(
        MODEL_ID, revision=PINNED_REVISION, cache_dir=cache_dir,
        local_files_only=not allow_download, trust_remote_code=False,
        use_safetensors=True, torch_dtype=torch.bfloat16, attn_implementation="sdpa")
    if model.config.model_type != "qwen3" or model.config.vocab_size <= EOS:
        raise ValueError("unexpected base model configuration")
    if getattr(model.config, "_commit_hash", None) != PINNED_REVISION:
        raise ValueError("base revision could not be verified")
    model.config.use_cache = False
    return model.to(device)


def run_config(args, packet, device):
    import torch
    return {"format": 1, "model": MODEL_ID, "revision": PINNED_REVISION,
            "method": "BF16 LoRA; shifted assistant-only token-weighted SFT",
            "packet_sha256": packet.identity, "batch_size": packet.batch_size,
            "epochs": args.epochs, "accumulation": args.accumulation, "seed": args.seed,
            "rank": args.rank, "alpha": args.alpha, "dropout": args.dropout,
            "learning_rate": args.learning_rate, "max_grad_norm": 1.0,
            "optimizer": "AdamW constant LR; weight_decay=0.01",
            "gradient_checkpointing": args.gradient_checkpointing,
            "runner_sha256": prepare.sha(Path(__file__)), "versions": versions(),
            "device": str(device), "gpu": torch.cuda.get_device_name(device),
            "cuda": torch.version.cuda, "qualification": "pilot_only"}


def optimizer_for(model, lr):
    import torch
    return torch.optim.AdamW([p for _, p in trainable(model)], lr=lr, weight_decay=0.01)


def train_command(args):
    started = time.monotonic()
    if (not args.pilot or args.packet_sha256 is None or args.packet_sha256 != prepare.sha(args.packet / "manifest.json")):
        raise ValueError("explicit --pilot and matching reviewed --packet-sha256 are required")
    if (not 1 <= args.rank <= 128 or not 1 <= args.alpha <= 256
            or not 0 <= args.dropout < 1 or not math.isfinite(args.learning_rate)
            or not 0 < args.learning_rate <= 0.001 or not 1 <= args.epochs <= 10
            or not 1 <= args.accumulation <= 64 or args.seed < 0
            or not math.isfinite(args.max_seconds) or args.max_seconds <= 0):
        raise ValueError("training parameters outside pilot bounds")
    tokenizer = QwenTokenizer(args.tokenizer_dir, local_files_only=True)
    packet = load_packet(args.packet, tokenizer)
    device = check_environment()
    import torch
    from peft import PeftModel
    if args.resume:
        if args.output.is_symlink() or not args.output.is_dir():
            raise ValueError("resume requires an existing run directory")
    else:
        args.output.mkdir(parents=True, exist_ok=False)
    with (args.output / "run.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        config = run_config(args, packet, device)
        run_file = args.output / "run.json"
        if args.resume:
            if prepare.read_json(run_file) != config:
                raise ValueError("run configuration differs; use original settings")
        else:
            json_write(run_file, config)
        previous = latest_checkpoint(args.output)
        state = read_checkpoint(previous, config) if previous else new_state()
        verify_resume_state(packet, config, state)
        total = len(schedule(packet, args.epochs, args.accumulation, args.seed))
        deadline = started + args.max_seconds
        if state["next_update"] == total:
            print(json.dumps({"status": "already_complete", "checkpoint": str(previous)}))
            return
        if time.monotonic() >= deadline:
            print(json.dumps({"status": "time_limit_before_model_load", "checkpoint": str(previous) if previous else None}))
            return
        seed_all(args.seed)
        base = load_base(args.cache_dir, args.allow_download, device)
        if previous:
            model = PeftModel.from_pretrained(base, previous / "adapter", is_trainable=True)
        else:
            model = add_adapter(base, args.rank, args.alpha, args.dropout)
        if args.gradient_checkpointing:
            model.enable_input_require_grads()
            model.gradient_checkpointing_enable(gradient_checkpointing_kwargs={"use_reentrant": False})
        optimizer = optimizer_for(model, args.learning_rate)
        if previous:
            optimizer.load_state_dict(torch.load(previous / "optimizer.pt", map_location=device, weights_only=True))
        count = sum(p.numel() for _, p in trainable(model))
        torch.cuda.reset_peak_memory_stats(device)
        print(json.dumps({"status": "training", "trainable_parameters": count,
                          "total_updates": total, "starting_update": state["next_update"]}), flush=True)
        last = state["next_update"]
        def report(metric, end_epoch, current):
            nonlocal last
            print(json.dumps(metric, allow_nan=False), flush=True)
            if end_epoch:
                save_checkpoint(args.output, model, optimizer, config, current)
                last = current["next_update"]
        # A cooperative limit is checked before each optimizer update, not a
        # guarantee of provider billing or interruption of CUDA/filesystem calls.
        train_updates(model, optimizer, packet, config, state, device, deadline=deadline, on_update=report)
        if state["next_update"] > last:
            save_checkpoint(args.output, model, optimizer, config, state)
        report = {"status": "complete" if state["next_update"] == total else "time_limit",
                  "qualification": "pilot_only", "completed_updates": state["next_update"],
                  "total_updates": total, "input_tokens": state["input_tokens"],
                  "supervised_tokens": state["supervised_tokens"], "training_seconds": state["training_seconds"],
                  "input_tokens_per_second": state["input_tokens"] / max(state["training_seconds"], 1e-9),
                  "peak_cuda_allocated_bytes": torch.cuda.max_memory_allocated(device),
                  "wall_seconds_this_invocation": time.monotonic() - started,
                  "trainable_parameters": count, "checkpoint": str(latest_checkpoint(args.output)),
                  "evaluation_required": True}
        print(json.dumps(report, indent=2, allow_nan=False), flush=True)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="command", required=True)
    verify = sub.add_parser("verify", help="CPU-only exact packet validation")
    train = sub.add_parser("train", help="explicit single-GPU pilot")
    fetch = sub.add_parser("fetch-base", help="explicit download of pinned weights to cache; no training")
    for a in (verify, train):
        a.add_argument("--packet", required=True, type=Path)
        a.add_argument("--tokenizer-dir", required=True, type=Path)
    for a in (train, fetch):
        a.add_argument("--cache-dir", type=Path)
    train.add_argument("--output", required=True, type=Path)
    train.add_argument("--pilot", action="store_true")
    train.add_argument("--packet-sha256")
    train.add_argument("--allow-download", action="store_true")
    train.add_argument("--resume", action="store_true")
    train.add_argument("--epochs", type=int, default=3)
    train.add_argument("--accumulation", type=int, default=2)
    train.add_argument("--rank", type=int, default=32)
    train.add_argument("--alpha", type=int, default=64)
    train.add_argument("--dropout", type=float, default=0.05)
    train.add_argument("--learning-rate", type=float, default=1e-4)
    train.add_argument("--seed", type=int, default=1729)
    train.add_argument("--gradient-checkpointing", action="store_true")
    train.add_argument("--max-seconds", type=float, required=True,
                       help="cooperative wall-clock bound, includes setup; not a billing cap")
    args = p.parse_args(argv)
    os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
    if args.command == "verify":
        packet = load_packet(args.packet, QwenTokenizer(args.tokenizer_dir, local_files_only=True))
        print(json.dumps({"packet_sha256": packet.identity, "rows": len(packet.records),
                          "batches": len(packet.batches), "input_tokens": sum(x["total_tokens"] for x in packet.records.values()),
                          "supervised_tokens": sum(x["answer_tokens"] for x in packet.records.values())}, indent=2))
    elif args.command == "fetch-base":
        from huggingface_hub import snapshot_download
        print(snapshot_download(MODEL_ID, revision=PINNED_REVISION, cache_dir=args.cache_dir,
                                allow_patterns=["config.json", "generation_config.json",
                                                "*.safetensors", "*.safetensors.index.json", "LICENSE"]))
    else:
        train_command(args)


if __name__ == "__main__":
    main()
