# QLAgent-1.7B: specialist curriculum

**Status: seed corpus, not trained or qualified.** Target base: [Qwen3-1.7B](https://huggingface.co/Qwen/Qwen3-1.7B). Goal: a Quantum Leap engineer that understands mechanisms, designs new extensions and diagnoses real failures. Training cannot guarantee deletion of all pretrained knowledge.

## Dataset

- 78 authored training examples, including 13 novel architectural design cases.
- Six development cases and twelve public challenge cases with required reasoning and critical-failure rubrics.
- [Exact source revisions](sources.json) for Core, QL and QCS.
- [Specialist policy](policy.txt) and bounded diagnostic-check vocabulary.

No external cybersecurity or competitive programming rows are included. Examples are authored against source contracts, not executed test results. The structural validator checks exact duplicates and family IDs, not semantic leakage or correctness; independent engineering review is still necessary. Public challenges are not a private final holdout.

~~~sh
python training/prepare.py
python training/prepare.py --export /tmp/qlagent-train.jsonl
~~~

## Expansion plan

1. Code/specification reconstruction: frame grammar, state transitions, ownership, arithmetic and security invariants.
2. Trace-based diagnosis: verified failures, sanitized logs, counters and durable receipts.
3. Numerical performance reasoning: BDP, credit, congestion, disk stalls and bounded resource use.
4. Hypothetical architecture: propose the affected layer, mechanism, invariants, compatibility, failure handling, tradeoffs and falsifiable tests.
5. Execute witnesses: small implementations, simulation, fault injection, cross-language vectors and measured comparisons. Only verified results become evidence.
6. Scope and safety: refuse unrelated requests, distinguish shipped features from proposals, and never bypass authorization, integrity or durability.

Expand unique mechanism and incident families rather than paraphrasing repeatedly. Teacher-generated designs require independent review and executable witnesses; long reasoning text is not evidence of correctness.

## Training and release gates

Use a separate, pinned GPU environment for assistant-only SFT on Qwen3-1.7B. Compare a LoRA pilot with full-weight specialization only after corpus expansion; measure both thinking modes. Prefer concise verified engineering rationales. Build an evaluation set withheld from all teacher and training prompts. Compare untouched base versus trained model on identical inputs, blind labels and score each rubric item. Require zero critical security/durability/authority failures, strong factual/operational accuracy, measurable improvement on genuinely unseen architecture problems, and post-quantization requalification. The seed is far too small to qualify a deployed model.

The deterministic local agent remains separate. A future model proposes bounded structured diagnostics; an independently implemented broker validates authority and parameters. Do not execute model-generated shell commands. No model is included, downloaded or trained by the installer.

Repository code and authored curriculum use CPAL-1.0; third-party model and data licensing remains separate.
