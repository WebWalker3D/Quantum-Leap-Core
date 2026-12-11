# SPDX-License-Identifier: CPAL-1.0
# Copyright (c) 2026 Blaine Bouvier. See LICENSE.
"""CPU qualification of Ziggy's exact training and paired evaluation paths."""
import copy
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest

from training import evaluate, optimize, pilot, prepare


def row(rid, ids, prompt):
    return {"id": rid, "input_ids": ids, "attention_mask": [1] * len(ids),
            "labels": [-100] * prompt + ids[prompt:],
            "prompt_tokens": prompt, "answer_tokens": len(ids) - prompt,
            "total_tokens": len(ids)}


def tiny_packet():
    rows = [row("a", [4, 6, 7, 9, 1], 3),
            row("b", [2, 3, 4, 8, 9, 12, 1], 3),
            row("c", [8, 7, 6, 5, 4, 1], 4),
            row("d", [6, 4, 8, 12, 15, 20, 22, 1], 3),
            row("e", [5, 2, 3, 4, 1], 2)]
    return pilot.Packet({r["id"]: r for r in rows}, [["a", "c"], ["b", "d"], ["e"]], "tiny-fixture", 2)


class RunnerValidation(unittest.TestCase):
    def test_record_validation(self):
        valid = row("a", [1, 2, 3, 4, pilot.EOS], 3)
        pilot.validate_record(valid)
        for field, value in (("labels", [1, -100, -100, 4, pilot.EOS]),
                             ("attention_mask", [1, 1, 1, 0, 1]),
                             ("input_ids", [1, 2, 3, 4, -1]),
                             ("answer_tokens", 1), ("prompt_tokens", 0)):
            bad = copy.deepcopy(valid)
            bad[field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                pilot.validate_record(bad)

    def test_each_epoch_exactly_once(self):
        packet = tiny_packet()
        plan = pilot.schedule(packet, 3, 2, 1729)
        self.assertEqual(len(plan), 6)
        for epoch in (1, 2, 3):
            ids = [rid for e, groups in plan if e == epoch for g in groups for rid in g]
            self.assertCountEqual(ids, packet.records.keys())
        self.assertEqual(plan, pilot.schedule(packet, 3, 2, 1729))

    def test_invalid_json_is_not_success(self):
        self.assertEqual(evaluate.parse_output('{"status":"answer","checks":[],"answer":"ok"}', True)[1], True)
        self.assertFalse(evaluate.parse_output('{"status":"answer","checks":[],"answer":"ok"}', False)[1])
        self.assertFalse(evaluate.parse_output('{"status":"answer","status":"answer","checks":[],"answer":"ok"}', True)[1])
        self.assertFalse(evaluate.parse_output('text', True)[1])

    def test_blind_pair_and_score(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            case = evaluate.cases("dev")[0]
            meta = {"format": 1, "model": pilot.MODEL_ID, "revision": pilot.PINNED_REVISION,
                    "split": "dev", "cases_sha256": prepare.digest([case]), "ids": [case["id"]],
                    "policy_sha256": prepare.digest(prepare.POLICY), "enable_thinking": False,
                    "decode": "greedy", "max_new_tokens": 768, "dtype": "bfloat16",
                    "versions": {}, "device": "fixture", "rea_mode": "offline",
                    "rows": 1, "schema_valid": 1}
            for name, checkpoint in (("base", None), ("candidate", "fixture")):
                path = root / name
                path.mkdir()
                value = {"status": "answer", "checks": [], "answer": name}
                answer = {"id": case["id"], "prompt_sha256": prepare.digest(prepare.messages(case, False)),
                          "raw": json.dumps(value), "response": value, "eos": True, "schema_valid": True}
                (path / "answers.jsonl").write_text(json.dumps(answer) + "\n")
                pilot.json_write(path / "manifest.json", dict(meta, checkpoint_sha256=checkpoint,
                                 answers_sha256=prepare.sha(path / "answers.jsonl")))
            evaluate.blind_pair(root / "base", root / "candidate", root / "review")
            review = root / "review/review.jsonl"
            key = root / "review/key.private.json"
            rating = {"id": case["id"]}
            mapping = prepare.read_json(key)["mapping"][0]
            rating[mapping["candidate"]] = {"required": [True] * len(case["required"]),
                                              "critical_failures": [False] * len(case["critical_failures"])}
            rating[mapping["baseline"]] = {"required": [False] * len(case["required"]),
                                             "critical_failures": [False] * len(case["critical_failures"])}
            scores = root / "scores.jsonl"
            scores.write_text(json.dumps(rating) + "\n")
            result = evaluate.summarize(review, key, scores)
            self.assertEqual(result["paired_wins"]["candidate"], 1)
            self.assertEqual(result["stats"]["candidate"]["passed_cases"], 1)
            with (root / "candidate/answers.jsonl").open("a") as f:
                f.write("\n")
            with self.assertRaises(ValueError):
                evaluate.read_result(root / "candidate")


@unittest.skipUnless(os.environ.get("ZIGGY_TOKENIZER_DIR"), "requires pinned tokenizer assets")
class RealPacketTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from training.tokenization import QwenTokenizer
        cls.tokenizer = QwenTokenizer(os.environ["ZIGGY_TOKENIZER_DIR"], local_files_only=True)

    def test_exact_packet_and_rehashed_corruption(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "packet"
            optimize.build(root, self.tokenizer)
            packet = pilot.load_packet(root, self.tokenizer)
            self.assertGreater(len(packet.records), 0)
            original = prepare.rows(root / "train.tokens.jsonl")
            bad = copy.deepcopy(original)
            bad[0]["labels"][0] = bad[0]["input_ids"][0]
            path = root / "train.tokens.jsonl"
            path.write_text("".join(json.dumps(x) + "\n" for x in bad))
            with self.assertRaisesRegex(ValueError, "checksum"):
                pilot.load_packet(root, self.tokenizer)
            manifest = prepare.read_json(root / "manifest.json")
            manifest["artifacts"]["train.tokens.jsonl"] = prepare.sha(path)
            pilot.json_write(root / "manifest.json", manifest)
            with self.assertRaisesRegex(ValueError, "assistant-only"):
                pilot.load_packet(root, self.tokenizer)

    def test_prompt_matches_prepared_training_prefix(self):
        splits, _ = prepare.validate_corpus()
        for example in splits["train"][:5]:
            encoded = self.tokenizer.encode(prepare.messages(example, True))
            self.assertEqual(evaluate.prompt_ids(example, self.tokenizer),
                             encoded["input_ids"][:encoded["prompt_tokens"]])


HAVE_ML = all(importlib.util.find_spec(x) is not None for x in ("torch", "transformers", "peft"))


@unittest.skipUnless(HAVE_ML, "requires CPU training dependencies")
class TinyQwenTests(unittest.TestCase):
    def setUp(self):
        import torch
        torch.set_num_threads(1)

    def model(self, dropout=0.0):
        from transformers import Qwen3Config, Qwen3ForCausalLM
        pilot.seed_all(1729)
        config = Qwen3Config(vocab_size=32, hidden_size=32, intermediate_size=64,
                             num_hidden_layers=2, num_attention_heads=4,
                             num_key_value_heads=2, head_dim=8, max_position_embeddings=64,
                             pad_token_id=0, eos_token_id=1, attention_dropout=0.0)
        config._attn_implementation = "eager"
        base = Qwen3ForCausalLM(config)
        return pilot.add_adapter(base, rank=4, alpha=8, dropout=dropout)

    def test_target_projection_loss_and_gradients(self):
        import torch
        import torch.nn.functional as F
        model = self.model()
        packet = tiny_packet()
        batch = pilot.collate([packet.records["a"], packet.records["d"]], "cpu", pad=0)
        self.assertEqual(batch["labels"][0, -1].item(), -100)
        self.assertEqual(batch["attention_mask"][0, -1].item(), 0)
        result = model(input_ids=batch["input_ids"], attention_mask=batch["attention_mask"], use_cache=False)
        standard = F.cross_entropy(result.logits[:, :-1].reshape(-1, 32).float(),
                                   batch["labels"][:, 1:].reshape(-1), ignore_index=-100, reduction="sum")
        standard.backward()
        gradients = {n: p.grad.clone() for n, p in pilot.trainable(model)}
        model.zero_grad(set_to_none=True)
        efficient = pilot.target_loss(model, batch)
        efficient.backward()
        torch.testing.assert_close(efficient, standard, rtol=1e-5, atol=1e-5)
        for name, param in pilot.trainable(model):
            torch.testing.assert_close(param.grad, gradients[name], rtol=1e-4, atol=1e-6)

    def test_token_weighted_accumulation_matches_combined_batch(self):
        import torch
        a, b = self.model(), self.model()
        packet = tiny_packet()
        subset = [packet.records["a"], packet.records["b"], packet.records["e"]]
        total = sum(r["answer_tokens"] for r in subset)
        for examples in (subset[:1], subset[1:]):
            (pilot.target_loss(a, pilot.collate(examples, "cpu", pad=0)) / total).backward()
        (pilot.target_loss(b, pilot.collate(subset, "cpu", pad=0)) / total).backward()
        for (_, x), (_, y) in zip(pilot.trainable(a), pilot.trainable(b)):
            torch.testing.assert_close(x.grad, y.grad, rtol=1e-4, atol=1e-6)

    def test_adapter_update_frozen_base_and_resume(self):
        import torch
        from peft import PeftModel
        from transformers import Qwen3ForCausalLM
        packet = tiny_packet()
        config = {"epochs": 3, "accumulation": 2, "seed": 1729, "max_grad_norm": 1.0}
        a, b = self.model(0.05), self.model(0.05)
        frozen = {n: p.detach().clone() for n, p in a.named_parameters() if not p.requires_grad}
        initial = {n: p.detach().clone() for n, p in pilot.trainable(a)}
        opt_a, opt_b = pilot.optimizer_for(a, 1e-3), pilot.optimizer_for(b, 1e-3)
        full = pilot.train_updates(a, opt_a, packet, config, pilot.new_state(), "cpu", pad=0)
        first = pilot.train_updates(b, opt_b, packet, config, pilot.new_state(), "cpu", pad=0, stop_after=1)
        with tempfile.TemporaryDirectory() as tmp:
            ck = pilot.save_checkpoint(Path(tmp), b, opt_b, config, first)
            state = pilot.read_checkpoint(ck, config)
            pilot.verify_resume_state(packet, config, state)
            pilot.seed_all(1729)
            base = Qwen3ForCausalLM(copy.deepcopy(b.get_base_model().config))
            resumed = PeftModel.from_pretrained(base, ck / "adapter", is_trainable=True)
            opt = pilot.optimizer_for(resumed, 1e-3)
            opt.load_state_dict(torch.load(ck / "optimizer.pt", weights_only=True, map_location="cpu"))
            final = pilot.train_updates(resumed, opt, packet, config, state, "cpu", pad=0)
            for (n, x), (m, y) in zip(pilot.trainable(a), pilot.trainable(resumed)):
                self.assertEqual(n, m)
                torch.testing.assert_close(x, y, rtol=0, atol=0)
            self.assertEqual(full["input_tokens"], final["input_tokens"])
            self.assertEqual(full["supervised_tokens"], final["supervised_tokens"])
            self.assertTrue(any(not torch.equal(initial[n], p) for n, p in pilot.trainable(a)))
            for n, p in a.named_parameters():
                if not p.requires_grad:
                    self.assertTrue(torch.equal(frozen[n], p))
            with (ck / "optimizer.pt").open("ab") as f:
                f.write(b"changed")
            with self.assertRaisesRegex(ValueError, "checksum"):
                pilot.read_checkpoint(ck, config)

    @unittest.skipUnless(os.environ.get("ZIGGY_TOKENIZER_DIR"), "requires pinned tokenizer assets")
    def test_real_template_generation_tiny_qwen(self):
        from transformers import Qwen3Config, Qwen3ForCausalLM
        from training.tokenization import QwenTokenizer
        tokenizer = QwenTokenizer(os.environ["ZIGGY_TOKENIZER_DIR"], local_files_only=True)
        config = Qwen3Config(vocab_size=151936, hidden_size=16, intermediate_size=32,
                             num_hidden_layers=1, num_attention_heads=4,
                             num_key_value_heads=2, head_dim=4, max_position_embeddings=4096,
                             pad_token_id=pilot.PAD, eos_token_id=pilot.EOS)
        config._attn_implementation = "eager"
        base = Qwen3ForCausalLM(config)
        model = pilot.add_adapter(base, rank=2, alpha=4, dropout=0)
        case = evaluate.cases("dev")[0]
        result = list(evaluate.generate_rows(model, tokenizer, [case], "cpu", 3))
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["id"], case["id"])
        self.assertEqual(result[0]["prompt_sha256"], prepare.digest(prepare.messages(case, False)))
        self.assertLessEqual(result[0]["generated_tokens"], 3)

    def test_loss_learns_tiny_fixture(self):
        import torch
        model = self.model()
        packet = tiny_packet()
        batch = pilot.collate(list(packet.records.values()), "cpu", pad=0)
        model.eval()
        with torch.no_grad():
            before = pilot.target_loss(model, batch).item()
        config = {"epochs": 10, "accumulation": 1, "seed": 1729, "max_grad_norm": 1.0}
        state = pilot.train_updates(model, pilot.optimizer_for(model, 0.01), packet, config,
                                    pilot.new_state(), "cpu", pad=0)
        self.assertEqual(state["next_update"], 30)
        model.eval()
        with torch.no_grad():
            after = pilot.target_loss(model, batch).item()
        self.assertLess(after, before)
        print(f"tiny-Qwen CPU fixture loss sum: {before:.6f} -> {after:.6f}")


if __name__ == "__main__":
    unittest.main()
