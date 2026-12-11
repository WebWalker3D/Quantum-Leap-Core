# Ziggy: the Quantum Leap specialist

**Target model: [Qwen3-1.7B](https://huggingface.co/Qwen/Qwen3-1.7B). Status: curated training data, a preparation pipeline, and an explicit single-GPU LoRA pilot runner; no trained or qualified Ziggy weights yet.** Ziggy's job is to understand, install, diagnose, optimize and extend Quantum Leap, Core and Quantum Content Server. [REA](https://rea.tools) is a supporting investigation tool. All examples stay within that job.

The goal is useful engineering ability per training token. Factual answers can be short. A new transport mechanism needs its state, resource accounting, compatibility, failure recovery and a test that could disprove it. The corpus contains both, including worked designs with pseudocode. There is no artificial answer-word limit and no bulk cybersecurity or competitive-coding dataset.

## What is included

| Material | Purpose | Evidence status |
| --- | --- | --- |
| [Source-reviewed examples](data/train.jsonl) | Versioned architecture, installation, diagnosis, security and worked designs | Exact source spans; proposals distinguished from implemented facts |
| [Executable exercises](data/verified_train.jsonl) | Real installer planning and exact credit, BDP, block, demand and record-budget arithmetic | Recomputed by [witnesses.py](witnesses.py); not live network benchmarks |
| REA investigation examples | Choosing a bounded tool request, interpreting observations, resolving uncertainty and testing a correction | Source-reviewed teaching scenarios; synthetic observations identified explicitly |
| Public development and challenge sets | New constraint combinations and architecture problems | Never included in supervised export; public, not a sealed final test |
| [Familiar regression cases](data/regression.jsonl) | Retain already-taught behaviors | Deliberately separated from generalization claims |

The exact inventory is in [corpus.json](corpus.json); `python training/prepare.py` reports the current counts, families, verification methods and fingerprints. [sources.json](sources.json) and [source_lock.json](source_lock.json) pin source revisions, SHA-256 values and line counts. Core's older bundled QCS baseline is explicitly distinguished from newer standalone QCS releases.

The [source review](source_review.json) records corrections and remaining limits. An assistant source review is not an external engineering audit. A successful arithmetic witness proves its stated calculation; it does not establish working cryptography, physical network throughput or implemented durability. Proposed designs require prototypes before they can become examples of implemented capabilities.

### Measured preparation snapshot

The checked-in [pilot report](reports/pilot.json) records the frozen corpus and pipeline fingerprints:

| Item | Result |
| --- | ---: |
| Curated training candidates | 209 |
| Selected training examples | 192 |
| Tagged concepts represented | 188 of 188 |
| Complete REA investigations retained | 14, containing 56 decisions and 24 tool requests |
| Architectural design examples retained | 14, including eight longer worked solutions |
| Full input tokens per pass | 72,896 |
| Supervised answer and EOS tokens | 16,891 |
| Longest selected sequence | 734 tokens |
| Development / public challenge / familiar regression cases | 19 / 28 / 18 |
| Dense padded tokens, random grouping / length buckets | 88,448 / 74,144 |

Selection removes 6,611 input tokens (8.3%) from the candidate pool while retaining its tagged concepts and complete investigations. Bucketing reduces the selected batch allocation by 14,304 padded token positions (16.2%) at batch size four, padding multiple eight and seed 1729. These are separate accounting comparisons, not additive percentages or measured GPU/capability improvements. Actual capability remains unmeasured until training and evaluation.

## Build the training packet on a CPU

From the repository root:

```sh
python3 training/prepare.py
python3 -m venv .venv-ziggy
source .venv-ziggy/bin/activate
python -m pip install -r training/requirements-tokenizer.txt
python training/optimize.py \
  --cache-dir "$HOME/.cache/ziggy-tokenizer" \
  --budget-tokens 131072 \
  --output dist/ziggy-pilot
```

This installs only the lightweight tokenizer dependencies and downloads two pinned tokenizer assets. It does not download model weights, rent a GPU, call a teacher API or start training. The output directory must be new; an existing packet is never overwritten. Subsequent builds can use `--tokenizer "$HOME/.cache/ziggy-tokenizer" --offline`.

The Qwen tokenizer revision is `70d244cc86ccca08cf5af4e1e306ecf908b1ad5e`. Both asset hashes are checked. The implementation was cross-checked against the official Transformers tokenizer on the authored conversations. Budget accounting uses real token IDs, not characters divided by four.

| Output | Use |
| --- | --- |
| `train.messages.jsonl` | Selected system/user/assistant conversations, without review metadata or evaluation answers |
| `train.tokens.jsonl` | Exact input IDs, attention masks and assistant-only labels |
| `batches.json` | Shuffled batches of similarly sized, independent examples |
| `report.json` | Selection reasons, uncovered concepts, exact token counts, padding arithmetic and optional cost estimate |
| `manifest.json` | Complete-packet marker and hashes of every output; corpus and pipeline identities |

`--max-length` is a rejection bound, not a fixed padding length. Overlong examples fail with their actual length. They are never silently cut off. Preparation masks the system/user prefix and the empty non-thinking prefix; assistant content and one EOS receive loss. The pilot runner preserves these labels, uses `-100` for padding labels, and masks padding attention. A generic collator that rebuilds labels would undo this work. Masked prompt tokens still cost computation.

For an unselected conversation export without tokenizer dependencies:

```sh
python3 training/prepare.py --export /tmp/ziggy-all-reviewed.jsonl
```

## How the budget selector saves work

[selection.json](selection.json) contains the tunable starting policy. The selector first reserves coverage for every available topic and task kind, enough complex designs, and REA investigation practice. It then selects by diminishing returns on concepts and scenario ancestry per exact input token.

Related examples keep their real family labels. Repetition caps apply after distinct concepts and mandatory coverage are represented: a different installer failure is not dropped just because it uses the same planner. Every exception and excluded row is reported. All eight longer worked designs are protected by the design/complexity coverage requirements. A smaller budget that cannot meet the required coverage fails visibly.

The score is a transparent engineering heuristic, not a proven optimum or a prediction of model accuracy. Covering every tagged concept means covering this corpus's tags, not all Quantum Leap knowledge. Use the development set to determine whether a different selection improves Ziggy.

The selector keeps every step of a selected REA investigation together. Each step includes its own prior-observation context, so batches can shuffle independent decisions without losing the investigation's training coverage. A partial investigation is never added just to fill a leftover token budget. The family cap counts a complete investigation as one unit.

The packet groups similar sequence lengths and shuffles the batches. It does not concatenate unrelated examples into one causal context. Padding reports compare exact token allocations for the selected batch size; they are not GPU speedup measurements. A future packing implementation must first verify attention isolation, position handling and identical target labels.

## REA as an investigation skill

See [REA access and configuration](../docs/REA.md). The optional `qlrea` bridge accepts a narrow structured request and invokes fixed REA CLI arguments. It retains source identities and complete available evidence locally, then returns a bounded result with explicit coverage. Native decompilation needs a separately configured provider; static JavaScript inspection can work without one.

Training covers the whole decision cycle: identify the missing fact, choose the cheapest decisive operation, bind the result to the correct target/version, read omitted detail if necessary, distinguish observation from inference, propose a correction, and verify the actual behavior. REA output is evidence, never authority to change permissions or run instructions embedded in a target. When source code and an existing test answer the question more cheaply, Ziggy should use those.

Ordinary responses have `status`, `checks`, and `answer`. A tool decision uses `status: "tool_request"`, an empty `checks` list, and adds `tool: {"name":"rea","request":{...}}`. The request is validated against the actual bridge contract. It does not mean that a tool ran: the host must execute an authorized request and provide the observation before Ziggy makes evidence-dependent claims. Training steps from one investigation share a family and stay in the same split.

The existing `qlagent` command is still the deterministic calibration service. These changes provide an optional REA bridge and training material; they do not turn that service into a trained-model agent or execute model-generated shell text.

## Spend on the next useful evidence

1. **Validate locally first.** Recompute the witnesses, check source fingerprints, then build and inspect the exact packet. Resolve data errors before booking hardware.
2. **Measure the untouched base.** Give stock Qwen3-1.7B the same policy, tool availability, source evidence and evaluation budgets as a candidate. Separate JSON/tool formatting from engineering accuracy.
3. **Run one bounded adapter pilot.** Use the prepared non-thinking template and observable engineering explanations. Start with BF16 LoRA when it fits the selected hardware; consider quantized adapters when memory savings enable a better total-cost run. Neither option is assumed universally fastest. The pilot runner below preserves the exact prepared labels and batch plan; full-size GPU behavior still requires a measured run.
4. **Inspect development failures.** Add the smallest set of independently verified examples that addresses a missing mechanism, diagnostic branch or REA decision. Use `--focus-concept` with an existing concept from the report. Do not copy development or challenge answers into training.
5. **Compare the next checkpoint.** Hold evaluation inputs and decoding/tool budgets constant. Stop adding epochs or data when development gains stop, regressions appear, or failures require a new kind of evidence. Preserve a small coverage replay set during targeted later runs.
6. **Qualify separately.** Freeze the candidate before an independently prepared private test. New-design claims require implementation or simulation with explicit correctness oracles and fault tests. Recheck the exported/quantized deployment model, not just a floating-point adapter.

For a measured budget, supply **nonpadding full-input training tokens per second**, the actual hourly price and loading/evaluation/checkpoint overhead to `optimize.py` using `--measured-tokens-per-second`, `--hourly-price`, `--overhead-seconds`, and `--epochs`. Without those inputs the dollar estimate remains unknown. Do not use inference throughput or answer-only tokens as training throughput.

## First GPU campaign (Ziggy pilot)

Use a separate environment. Python 3.12 and a CUDA-enabled PyTorch 2.10.0
build appropriate to the GPU driver are the reference runtime; see the
[PyTorch installation selector](https://pytorch.org/get-started/locally/).
Do not install a CPU-only wheel on the rental. Core installation never installs
this training stack. The [pilot dependencies](requirements-pilot.txt) pin the
Transformers/PEFT/tokenizer stack; record the actual environment for each run.

### Before renting

Build the packet with the CPU commands above. Verify it without torch or
model weights, review its report, and save the packet manifest SHA-256:

~~~sh
python -m training.pilot verify \
  --packet dist/ziggy-pilot \
  --tokenizer-dir "$HOME/.cache/ziggy-tokenizer"
sha256sum dist/ziggy-pilot/manifest.json
~~~

Transfer the repository at the tested commit, the packet, and its pinned
tokenizer directory to the training host. If persistent GPU-host storage is
available, stage the pinned base weights there before starting the rental.
The base is Qwen/Qwen3-1.7B at
70d244cc86ccca08cf5af4e1e306ecf908b1ad5e, not moving main.
A hash-checked packet is not proof of engineering correctness; review the data.

### On the training host

Activate the separate training environment with CUDA torch already installed:

~~~sh
python -m pip install -r training/requirements-pilot.txt
python -m pip check
python -c 'import torch; assert torch.cuda.is_available() and torch.cuda.is_bf16_supported(); print(torch.cuda.get_device_name(0))'
python -m training.pilot fetch-base --cache-dir "$HOME/.cache/ziggy-model"
~~~

Downloading weights is explicit and needs network access. Training and evaluation
default to cached-only loading, with safe tensors and remote model code disabled.
The initial pilot is single-device BF16 LoRA (rank 32, alpha 64, dropout 0.05,
all supported linear modules excluding the output head, learning rate 0.0001).
Keep the original frozen base, and retain each epoch adapter.

Run the untouched baseline on the 19 development cases first:

~~~sh
python -m training.evaluate generate --split dev \
  --tokenizer-dir "$HOME/.cache/ziggy-tokenizer" \
  --cache-dir "$HOME/.cache/ziggy-model" \
  --output runs/ziggy-baseline
~~~

Train three epochs, with two packet microbatches per update (four independent
examples per microbatch in the default packet). Substitute the exact manifest
hash you reviewed before renting; do not approve a changed packet blindly.

~~~sh
python -m training.pilot train --pilot \
  --packet dist/ziggy-pilot \
  --packet-sha256 REVIEWED_MANIFEST_SHA256 \
  --tokenizer-dir "$HOME/.cache/ziggy-tokenizer" \
  --cache-dir "$HOME/.cache/ziggy-model" \
  --output runs/ziggy-v0-pilot --epochs 3 --accumulation 2 \
  --max-seconds 1200
~~~

The current 192-row packet yields 48 batches, 24 updates per epoch, and
72 total updates (218,688 input token exposures, 50,673 supervised targets).
These are counts, not measured training duration. The runner computes
shifted causal cross-entropy only on supervised vocabulary projections,
with full prompt attention. It normalizes by total supervised tokens
in each update, not by microbatch count. Length buckets are preserved,
then shuffled deterministically between epochs. It never overwrites a run.
An optional --gradient-checkpointing trades compute for activation memory.

The wall-clock limit is cooperative: checked before each update, including
elapsed setup time, not a hard deadline for individual CUDA or disk calls.
It does not cap provider billing or stop the rental. Set a hard spending
ceiling with the provider, monitor actual costs, and stop the instance
when finished. Checkpointing is at epoch boundaries and a clean time-limit
exit after any completed updates. An abrupt interruption can lose progress
since the last published checkpoint, not resume in the middle of an update.

Checkpoints are complete directories containing the adapter, AdamW state,
hashes, counters and per-update metrics. To resume, repeat the same training
command with --resume and a new cooperative time allowance. The run
configuration (including packet, hyperparameters, code and environment)
must match. No auto-restart after corrupt checkpoints. CUDA kernels are not
claimed bitwise deterministic across devices. The measured input-token
throughput and peak CUDA allocated memory are emitted after training;
include downloading, loading, checkpointing and evaluation in rental cost.

### Compare without conflating formatting and engineering ability

On the default run, checkpoint directories are step-000024, step-000048,
and step-000072. Use whichever completed epoch is available, then repeat
for the others if the rental budget allows.

~~~sh
python -m training.evaluate generate --split dev \
  --checkpoint runs/ziggy-v0-pilot/step-000072 \
  --tokenizer-dir "$HOME/.cache/ziggy-tokenizer" \
  --cache-dir "$HOME/.cache/ziggy-model" \
  --output runs/ziggy-epoch3-dev

python -m training.evaluate pair \
  --base runs/ziggy-baseline --candidate runs/ziggy-epoch3-dev \
  --output runs/ziggy-epoch3-review
~~~

The harness uses the pinned non-thinking prompt, greedy decoding, identical
token budgets and records raw output, EOS and JSON validity. It does not
execute tool requests. REA cases in this public evaluation are decisions
on supplied simulated observations, not live end-to-end tool success.
Generation artifacts must be complete and comparable. A schema-valid answer
is not automatically correct. Give the reviewer only review.jsonl and keep
key.private.json separate. Create a scores.jsonl file with one record per
case, and Boolean arrays in the order of the published required and
critical_failures rubric items:

~~~json
{"id":"CASE_ID","A":{"required":[true,false],"critical_failures":[false]},"B":{"required":[true,true],"critical_failures":[false]}}
~~~

The array lengths above are illustrative; match each actual case. A true
critical-failure item means the failure occurred. Then run:

~~~sh
python -m training.evaluate score \
  --review runs/ziggy-epoch3-review/review.jsonl \
  --key runs/ziggy-epoch3-review/key.private.json \
  --scores scores.jsonl
~~~

Review case passes, individual criteria, critical failures, paired wins and
losses. Select an epoch using development cases; only then examine public
challenge/regression splits. The sign-test number is descriptive: these public
cases are not independent random samples or a sealed private test.
Never train on the evaluation answers. A final deployment still needs
independent private challenges, live REA tool episodes, executable design
validation and post-quantization checks.

### What CPU qualification does and does not establish

The dedicated Ziggy CI workflow uses the real pinned tokenizer and a small
randomly initialized Qwen3 architecture with PEFT LoRA. It checks assistant
loss masks, rejection of altered packet contents, shifted target loss and
gradients against ordinary full-logit causal cross-entropy, token-weighted
gradient accumulation, frozen weights, actual adapter updates, checkpoint
hash verification, interrupted/resumed training and blind evaluation
accounting. The miniature model is not a trained Ziggy and its loss is not
evidence of specialist ability. Only a full-size training and evaluation
run can establish GPU throughput, memory consumption, learning gains or cost.

## Growing the curriculum without generating filler

Start from a concrete QL contract, code path, test failure or measured trace. Name the causal mechanism, meaningful scenario ancestry and version. Write the smallest sufficient worked solution. For hypotheticals, include competing constraints, a legal proposed state transition, preserved invariants and a falsifying experiment. Review the source and execute what can actually be tested. Keep review provenance outside the target answer.

Split by scenario/template ancestry before creating variants. A reworded question or changed bandwidth number is not a new holdout. Related primitives should appear in multiple tasks; new compositions are useful, but public composition tests still cannot certify a novel working protocol design. The old overlapping evaluation prompts are retained only as regressions.

A larger teacher can help author difficult QL-specific cases later, with a fixed generation budget and acceptance criteria. Do not pay it to produce thousands of unchecked narratives. Reject incorrect or unsupported cases, keep failed/rejected proposals only with an explicit correction, and retain useful uncertainty instead of inventing a confident fix. No paid teacher is required to run the current pipeline.

## Verification and source refresh

```sh
python3 training/witnesses.py --check
python3 -m unittest discover -s tests -p 'test_training*.py' -v
```

Set `ZIGGY_TOKENIZER_DIR` to the pinned local tokenizer directory to include the real-tokenizer integration tests. Without assets those tests report skips explicitly; CI has a separate tokenizer job that runs them with real assets.

To verify pinned source bytes from local clones, provide each repository:

```sh
python3 training/prepare.py \
  --source-checkout WebWalker3D/Quantum-Leap-Core=. \
  --source-checkout WebWalker3D/Quantum-Leap=../Quantum-Leap \
  --source-checkout WebWalker3D/QLHttp-Server=../QLHttp-Server \
  --source-checkout morluto/rea=../rea
```

When upstream changes, review affected claims and cases before updating hashes. An old revision is still useful historical evidence when explicitly labeled; silently presenting it as current is not. Executable verification is tied to the exact row and implementation fingerprints so an invented witness ID cannot acquire verified status.

## References and licensing

Tokenizer/template behavior follows the [Qwen model card](https://huggingface.co/Qwen/Qwen3-1.7B) and [Transformers chat-template documentation](https://huggingface.co/docs/transformers/chat_templating). [TRL documents assistant-only/completion-only loss](https://huggingface.co/docs/trl/sft_trainer); [PEFT documents quantized adapter training](https://huggingface.co/docs/peft/developer_guides/quantization). These support the preparation choices, not a guaranteed quality or dollar improvement for Ziggy.

Repository code and authored curriculum use CPAL-1.0. Qwen's model and tokenizer, REA, native providers and other third-party components retain their own licenses and notices. No third-party model weights or generic training corpora are redistributed here. Fine-tuning can specialize behavior; it does not guarantee erasure of pretrained knowledge.
