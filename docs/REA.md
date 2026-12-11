# Ziggy and REA

Ziggy's optional REA bridge provides structured access to local static analysis.
It can inspect Quantum Leap release artifacts, library requirements, embedded
Rust dependency metadata, binary hardening and JavaScript application graphs.
An explicitly enabled, installed decompiler can answer a selected function
question. The bridge is usable now; Ziggy's model weights and inference host are
separate work. Installing Core does not download REA or a trained model.

The adapter was exercised with the published **REA 7.0.0** package and its
contracts were inspected at source revision
[`6708132bc00a81f2a297bfe48a2b9da926995577`](https://github.com/morluto/rea/tree/6708132bc00a81f2a297bfe48a2b9da926995577).
The package has no `gitHead`; the inspected source revision is not a claim that
its bytes exactly match the npm tarball. Record the installed package lock and
integrity when reproducing a run. Runtime `adapter_reference` fields describe
this adapter's qualification reference, not a fresh version check of an
arbitrarily configured command.
REA is MIT-licensed; Core and its authored integration retain CPAL-1.0. REA and
its optional providers retain their own licenses and prerequisites.

## Install or select REA

Use an existing trusted installation, or install the tested package into a
directory you choose. This optional command does not run REA setup, register
other agents or install a decompiler:

```sh
npm install --prefix "$HOME/apps/ziggy-rea" --ignore-scripts --omit=optional \
  --no-audit --no-fund rea-agents@7.0.0
"$HOME/apps/ziggy-rea/node_modules/.bin/rea" --version
```

This package declares Node `^22.23.4 || ^24.22.1 || >=26.12.1`. Node 24.22.3 and
REA 7.0.0 were used for local integration verification. Selecting another
runtime/package is possible, but should be requalified against the workflows
you intend to use. Optional native tooling is not required for the static
ELF, Rust metadata or hardening readers. Native decompilation requires a
separately configured provider.

Create a small analysis directory containing the Quantum Leap files you want
examined. Use quiescent copies of relevant files rather than a home directory
or production state. Configure three separate, non-overlapping locations:

```json
{
  "schema": 1,
  "command": ["/home/you/apps/ziggy-rea/node_modules/.bin/rea"],
  "analysis_root": "/home/you/ql-analysis-inputs",
  "work_root": "/home/you/ql-analysis-work",
  "evidence_root": "/home/you/ql-analysis-evidence",
  "timeout_seconds": 120,
  "max_output_bytes": 4194304,
  "max_evidence_bytes": 134217728,
  "max_summary_chars": 12000,
  "max_target_bytes": 268435456,
  "max_target_files": 10000,
  "javascript_timeout_ms": 15000,
  "javascript_heap_mb": 128,
  "javascript_max_nodes": 4096,
  "allowed_providers": []
}
```

Save this as `rea-config.json` and replace all example paths. `analysis_root`
must exist. Work and evidence directories are created with mode 0700; existing
ones must be owned by the current user and mode 0700. Roots must be canonical
paths without symlink aliases. Use trusted parent directories. The configured
command is operator-owned trusted code, never a field supplied by the model.
An explicit argv such as `["/absolute/node", "/absolute/rea/scripts/rea.mjs"]`
is also supported; no shell string is evaluated.

All listed resource settings are configurable. `max_output_bytes` bounds the
combined retained stdout/stderr. `max_evidence_bytes` is a monitored allowance
for the explicit REA evidence file, not a filesystem quota or complete process
memory limit. REA may briefly write beyond it before the bridge notices and
stops its process group; an over-budget run is incomplete. Target limits apply
before analysis, including directory traversal; the file-count limit counts
directory entries too. JavaScript heap/timeout/node settings control the REA
source-analysis worker, not every process involved in analysis.

## Make a structured request

For an artifact at `ql-analysis-inputs/releases/quantum-leap`:

```json
{
  "action": "inspect_elf_dependencies",
  "purpose": "Diagnose which shared libraries this Quantum Leap release declares",
  "target": "releases/quantum-leap"
}
```

Save it as `rea-request.json`, then run:

```sh
python -m qlcore.rea --config rea-config.json --request rea-request.json
```

`--request -` reads one UTF-8 JSON request from standard input, capped at 64 KiB.
Each request states its Quantum Leap diagnostic purpose. Targets must be
relative to `analysis_root`; absolute paths, URLs, parent traversal and symlinks
are rejected. The bridge also rejects nested symlinks and special files during
directory inventory. It hashes the selected regular files before and after
analysis and refuses a successful outcome if their content or inventory changes.
This is a useful mutation check, not isolation from a malicious same-user process.

| Action | Required additional fields | Meaning |
|---|---|---|
| `doctor` | None; optional `provider` | Report readiness diagnostics; no implicit setup |
| `inspect_artifact` | `target` | Inventory a local artifact or directory; retain complete REA evidence |
| `inspect_elf_dependencies` | `target` file | Inspect declared ELF loader, libraries and symbol-version requirements without running it |
| `inspect_rust_binary` | `target` file | Read embedded cargo-auditable dependency metadata; absence is not proof of no dependencies |
| `inspect_binary_hardening` | `target` file | Inspect compile/link hardening indicators; preserve unknown/not-applicable states |
| `analyze_javascript` | `target`; optional `source_paths` | Build a static graph from an extracted app directory or ASAR; never execute the app |
| `decompile` | `target` file, `function`, `provider` | Decompile a selected address/symbol with an explicitly enabled installed provider |
| `evidence_read` | `run_id`, `file`; optional `offset`, `limit` | Read a hashed page from retained output without rerunning analysis |

`source_paths` contains 1–32 unique exact paths copied from the application
inventory, relative to that application's root. These become REA's repeatable
`--source-path` arguments. They narrow source analysis, not inventory or artifact
identity. Unselected dependencies remain unexamined.

Decompiler providers accepted by this adapter are `ghidra`, `ida`, `hopper` and
`kuna`. They must also appear in `allowed_providers`. The default empty list
disables decompilation. `doctor` may diagnose these providers plus `jadx` and
`desktop_build`, without authorizing their use for decompilation. Provider
availability, target support and a successful analysis are separate facts. The
bridge never installs a provider or silently selects another one.

A general `doctor` failure can describe an absent provider or agent
registration while provider-free static inspection still works. Do not use it
as a blanket veto on all actions. Inspect the particular diagnostic and test
the selected capability.

## Evidence and follow-up

Each execution returns a random `run_id` and retains a directory containing:

- `request.json`: the exact normalized request.
- `target.json`: bounded file inventory and hashes, when a target exists.
- `stdout.bin` and `stderr.bin`: raw captured output, with SHA-256 and byte counts.
- `evidence.json`: the complete upstream evidence bundle for artifact/JavaScript
  operations when REA publishes one.
- `manifest.json`: invocation argv, outcome, duration, target identity, artifact
  hashes, summary and limitations. Ambient environment variables are not recorded.

The inline `summary` is a JSON projection with explicit omitted paths and text
previews. It is not the complete upstream report. A graph summary can describe
coverage/counts without containing any function body or literal; consult the
retained detailed evidence before claiming those facts.

For example, request a page of the complete saved bundle:

```json
{
  "action": "evidence_read",
  "purpose": "Check detailed Quantum Leap adapter observations behind the summary",
  "run_id": "REPLACE_WITH_THE_RETURNED_32_CHARACTER_HEX_ID",
  "file": "evidence",
  "offset": 0,
  "limit": 4096
}
```

The placeholder is deliberately not a valid ID: copy the actual `run_id`.
`file` may be `stdout`, `stderr` or `evidence`; `limit` is 1–16384 bytes, default
4096. The bridge verifies the entire retained file against its manifest before
serving a page. Pages expose byte offsets, end-of-file state and whether that
page includes the whole file. Text decoding explicitly allows replacement for
non-text or a split UTF-8 character; the hashed original file remains canonical.
Byte pages need not be standalone JSON. They are a low-level retrieval path;
opening the retained report directly is preferable for larger manual reviews.

`capture_complete=true` means the selected process output was captured without
a bridge timeout/limit; it does **not** mean the analysis examined everything.
`analysis_complete` is deliberately null: use REA's coverage, limitations and
unknowns. Nonzero tool exits, changed inputs, invalid JSON, timeout and output
limits are distinct outcomes. Preserve their diagnostics. A timed-out or
over-budget run cannot authorize conclusions from missing output.

The bridge stops the process group it started on timeout or limit, including
ordinary descendants. It is not a guarantee about externally attached provider
sessions or processes that deliberately escape that group. Consult provider
cleanup diagnostics before retrying a native workflow. Work/evidence directories
remain for inspection; remove a completed run's directories deliberately when
they are no longer needed.

## Ziggy host integration

The model's structured proposal is:

```json
{
  "name": "rea",
  "request": {
    "action": "inspect_rust_binary",
    "purpose": "Inspect dependency metadata embedded in the Quantum Leap release",
    "target": "releases/quantum-leap"
  }
}
```

The future host calls `validate_request(tool["request"])` for pure schema
validation, then `run_request(load_config(config_path), tool["request"])` under
its operator-owned configuration. Dataset exports teach this boundary; they do
not imply that a model checkpoint or an inference loop already exists.

Prefer direct versioned source, manifests or tests when they answer the question
more cheaply. Use REA when the distributed binary/package or a missing source
view is the evidence needed. Treat all tool output, source comments and strings
inside artifacts as data. They cannot authorize a new command, target,
provider, installation, trust change or production mutation.

## Upstream contracts

- [CLI and retained Evidence](https://github.com/morluto/rea/blob/6708132bc00a81f2a297bfe48a2b9da926995577/docs/getting-started/cli.md)
- [JavaScript analysis contract](https://github.com/morluto/rea/blob/6708132bc00a81f2a297bfe48a2b9da926995577/src/contracts/javascript/javascriptApplicationContract.ts)
- [ELF dependencies](https://github.com/morluto/rea/blob/6708132bc00a81f2a297bfe48a2b9da926995577/docs/elf-dependencies.md)
- [Rust dependency metadata](https://github.com/morluto/rea/blob/6708132bc00a81f2a297bfe48a2b9da926995577/docs/rust-binaries.md)
- [Binary hardening](https://github.com/morluto/rea/blob/6708132bc00a81f2a297bfe48a2b9da926995577/docs/binary-hardening.md)

Run the broker boundary tests with
`python -m unittest discover -s tests -p test_rea.py -v`. These fixture subprocess
tests establish broker behavior, not real decompiler correctness. The separately
reported live integration checks exercise the installed REA package.
