# SPDX-License-Identifier: CPAL-1.0
# Copyright (c) 2026 Blaine Bouvier. See LICENSE.
"""Cheap label/length guards, plus opt-in real pinned-tokenizer golden tests.

Run the integration cases with ZIGGY_TOKENIZER_DIR set to the asset directory
and training/requirements-tokenizer.txt installed. Tests never download files.
"""
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest

from training.tokenization import (
    ASSET_HASHES, PINNED_REVISION, QwenTokenizer, batch_padding_report,
    mask_completion, validate_messages,
)


MESSAGES = [
    {"role": "system", "content": "You are Ziggy."},
    {"role": "user", "content": "QLS6 credit?"},
    {"role": "assistant", "content": '{"status":"answer","checks":[],"answer":"Consume application events."}'},
]


class CompletionMaskTests(unittest.TestCase):
    def test_prompt_is_masked_and_eos_is_supervised(self):
        item = mask_completion([1, 2, 3, 4, 99], [1, 2, 3], 99, 5)
        self.assertEqual(item["labels"], [-100, -100, -100, 4, 99])
        self.assertEqual(item["attention_mask"], [1] * 5)
        self.assertEqual((item["prompt_tokens"], item["answer_tokens"], item["total_tokens"]), (3, 2, 5))

    def test_token_boundary_merge_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "prefix mismatch"):
            mask_completion([1, 20, 4, 99], [1, 2], 99)

    def test_no_silent_truncation(self):
        with self.assertRaisesRegex(ValueError, "no truncation"):
            mask_completion([1, 2, 3, 99], [1, 2], 99, 3)

    def test_missing_or_interior_eos_rejected(self):
        for full in ([1, 2, 3], [1, 2, 99, 3, 99]):
            with self.subTest(full=full), self.assertRaisesRegex(ValueError, "EOS"):
                mask_completion(full, [1, 2], 99)

    def test_empty_target_rejected(self):
        for full in ([1, 2], [1, 2, 99]):
            with self.subTest(full=full), self.assertRaises(ValueError):
                mask_completion(full, [1, 2], 99)

    def test_invalid_length_limit_rejected(self):
        for limit in (True, 0, -1, 3.5):
            with self.subTest(limit=limit), self.assertRaises(ValueError):
                mask_completion([1, 2, 3, 99], [1, 2], 99, limit)


class MessageSchemaTests(unittest.TestCase):
    def test_simple_training_conversation(self):
        validate_messages(MESSAGES)

    def test_wrong_roles_and_added_fields_rejected(self):
        for update in ({"role": "user"}, {"reasoning_content": "unverified trace"}):
            changed = [dict(m) for m in MESSAGES]
            changed[-1].update(update)
            with self.subTest(update=update), self.assertRaises(ValueError):
                validate_messages(changed)

    def test_reserved_tokens_rejected_in_all_roles(self):
        for index in range(3):
            changed = [dict(m) for m in MESSAGES]
            changed[index]["content"] += "<|im_start|>"
            with self.subTest(role=index), self.assertRaisesRegex(ValueError, "control token"):
                validate_messages(changed, ("<|im_start|>",))

    def test_template_content_rewrite_is_not_silent(self):
        changed = [dict(m) for m in MESSAGES]
        changed[-1]["content"] = "\n" + changed[-1]["content"]
        with self.assertRaisesRegex(ValueError, "newline"):
            validate_messages(changed)


class PaddingTests(unittest.TestCase):
    def test_length_buckets_reduce_padding_for_mixed_lengths(self):
        report = batch_padding_report([10, 100, 20, 90, 30], batch_size=2)
        self.assertEqual(report["real_tokens"], 250)
        self.assertEqual(report["original_order_padded_tokens"], 410)
        self.assertEqual(report["length_sorted_padded_tokens"], 320)
        self.assertEqual(report["saved_padding_tokens"], 90)

    def test_one_example_per_batch_no_saving(self):
        report = batch_padding_report([10, 100, 20], batch_size=1)
        self.assertEqual(report["saved_padding_tokens"], 0)
        self.assertEqual(report["length_sorted_padding_fraction"], 0)

    def test_invalid_lengths_rejected(self):
        for lengths in ([], [0], [-1], [True], [1.5]):
            with self.subTest(lengths=lengths), self.assertRaises(ValueError):
                batch_padding_report(lengths)


@unittest.skipUnless(os.environ.get("ZIGGY_TOKENIZER_DIR"),
                     "set ZIGGY_TOKENIZER_DIR for pinned tokenizer integration tests (no download)")
class PinnedTokenizerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # An explicitly requested integration run fails on missing dependencies
        # or corrupt assets; it must not report a misleading successful skip.
        cls.directory = Path(os.environ["ZIGGY_TOKENIZER_DIR"])
        cls.codec = QwenTokenizer(cls.directory, local_files_only=True)

    def test_official_chat_template_golden_tokens_and_mask(self):
        item = self.codec.encode(MESSAGES)
        expected = [151644, 8948, 198, 2610, 525, 73761, 4577, 13, 151645, 198,
                    151644, 872, 198, 3588, 50, 21, 6668, 30, 151645, 198,
                    151644, 77091, 198, 151667, 271, 151668, 271, 4913, 2829,
                    3252, 9217, 2198, 49383, 8899, 28503, 9217, 3252, 1109,
                    31323, 3766, 4357, 1189, 92, 151645]
        self.assertEqual(item["input_ids"], expected)
        self.assertEqual(item["labels"], [-100] * 27 + expected[27:])
        self.assertEqual(item["answer_tokens"], 17)
        self.assertEqual(self.codec.metadata["revision"], PINNED_REVISION)
        self.assertEqual(self.codec.metadata["assets_sha256"], ASSET_HASHES)

    def test_mask_excludes_empty_thinking_prefix(self):
        item = self.codec.encode(MESSAGES)
        target = self.codec.tokenizer.decode(item["labels"][item["prompt_tokens"]:],
                                             skip_special_tokens=False)
        self.assertEqual(target, MESSAGES[-1]["content"] + "<|im_end|>")

    def test_unicode_and_multiline_targets_preserved(self):
        changed = [dict(m) for m in MESSAGES]
        changed[1]["content"] = "QL root: /home/Blåine/site; RTT = 0.1 ms.\nWhich limit?"
        changed[2]["content"] = json.dumps({"answer": "Credit → throughput.\n界 = boundary."}, ensure_ascii=False)
        item = self.codec.encode(changed)
        target = self.codec.tokenizer.decode(item["labels"][item["prompt_tokens"]:],
                                             skip_special_tokens=False)
        self.assertEqual(target, changed[-1]["content"] + "<|im_end|>")

    def test_actual_length_bound_is_exact(self):
        self.assertEqual(self.codec.encode(MESSAGES, max_length=44)["total_tokens"], 44)
        with self.assertRaisesRegex(ValueError, "no truncation"):
            self.codec.encode(MESSAGES, max_length=43)
        with self.assertRaisesRegex(ValueError, "model context"):
            self.codec.encode(MESSAGES, max_length=131072)

    def test_all_official_control_tokens_rejected(self):
        for token in self.codec.reserved:
            changed = [dict(m) for m in MESSAGES]
            changed[1]["content"] += token
            with self.subTest(token=token), self.assertRaisesRegex(ValueError, "control token"):
                self.codec.encode(changed)

    def test_corrupted_local_assets_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            (Path(directory) / "tokenizer.json").write_text("{}", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "checksum mismatch"):
                QwenTokenizer(directory, local_files_only=True)

    def test_unknown_revision_rejected(self):
        with self.assertRaisesRegex(ValueError, "unsupported revision"):
            QwenTokenizer(self.directory, revision="0" * 40, local_files_only=True)


if __name__ == "__main__":
    unittest.main()
