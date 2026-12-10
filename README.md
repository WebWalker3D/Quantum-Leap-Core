# Quantum Leap Core

**Install once. Measure the host. Adapt locally.**

Quantum Leap Core is the Linux-first distribution and local management layer
for [Quantum Leap](https://github.com/WebWalker3D/Quantum-Leap) and
[Quantum Content Server](https://github.com/WebWalker3D/QLHttp-Server) (QCS).
Its purpose is to make the ecosystem usable without manually assembling
individual packages, identities, configurations and services.

**Status: 0.1.0 development foundation.** Core installs pinned Python runtimes,
provisions a private localhost QCS console, inventories the host, measures
bounded UDP receive-buffer candidates, and applies the selected buffer to its
own QCS sockets. General Quantum Leap transport tuning, browser integration,
signed standalone bundles and system-wide optimization are not implemented.

## What Core installs

| Component | Function |
|---|---|
| Quantum Leap 6.2.3 | Pinned host tools (QLCP, QLConnect, QLStatus, QLServe, QLTrust, QLKeygen, QLPing, QLDisconnect, QLDoctor) |
| Quantum Content Server 0.1.0 | Native QLH1 content server with a local, read-only management page |
| qlcore | Setup, hardware inventory, calibration, diagnostics, local QCS server and client |
| QLAgent | Periodic local calibration; qlcore agent / qlagent; optional user service |
| Local trust | Separate server/client ML-DSA-65 identities, mutually pinned; explicit hybrid suite 2 |

Core is an orchestration layer, not a fork of the transport or QCS. The native
Rust engine and PHP/JS runtime bundles are not part of this Python foundation.

## Quick start (Linux)

Prerequisites: Python 3.11+ with venv, Git, and network access during
installation. A compatible cryptography provider/wheel is required. Run as a
normal user, not root. No global pip installation, firewall modification or
system-wide kernel tuning is performed.

~~~sh
git clone https://github.com/WebWalker3D/Quantum-Leap-Core.git
cd Quantum-Leap-Core
bash install.sh
source "${XDG_DATA_HOME:-$HOME/.local/share}/quantum-leap-core/runtime/bin/activate"
qlcore doctor
qlcore status
~~~

The installer creates an isolated virtual environment, installs exact upstream
Git commits in [requirements-runtime.txt](requirements-runtime.txt), provisions
the local QCS console, calibrates, and runs configuration diagnostics. Source
revisions and the cryptography version are pinned; this is not yet a complete
hash-locked, signed offline distribution.

Run in two terminals with the environment activated:

~~~sh
# Terminal 1: local QCS server
qlcore serve

# Terminal 2: inspect the verified QLH1 response
qlcore fetch / > dashboard.html
# Open dashboard.html in a conventional browser to view a local snapshot.
qlcore status
~~~

For continuous calibration, run qlcore agent in a third terminal, or use the
optional systemd **user** services:

~~~sh
qlcore services --enable
systemctl --user status qlcore-qcs.service qlcore-agent.service
journalctl --user -u qlcore-agent.service
qlcore services --disable
~~~

To install and start services in one step on a system with a running user
systemd manager, use **bash install.sh --enable-services**. These units do not
require root or enable systemd linger. On systems without a user manager, use
the foreground commands. The installer otherwise leaves both services stopped
until explicitly started.

### Local console

QCS binds UDP **127.0.0.1:49444**, accepts only the generated pinned local
client, and explicitly selects hybrid X25519 + ML-KEM-768 suite 2. The Core
server/client wrappers use the actual QCS QLH1 API and Quantum Leap session API.
There is no conventional HTTP listener and no public web hosting. The upstream
QCS CLI defaults to a different suite; use qlcore fetch with this service.

The page reports host capabilities and the most recent calibration. It never
serves private keys, peer databases or arbitrary filesystem paths. CGI and PHP
are disabled. Feather's native ql:// support is future work.

### Use the actual Quantum Leap tools

The same virtual environment provides the existing upstream tools:

~~~sh
ql --version
QLDoctor --json
QLKeygen --export-public my-host.qlpub
QLTrust add remote --address 192.0.2.20 --port 49400 --public remote.qlpub --suite 2
QLConnect remote
QLStatus remote --json
QLCP model.gguf remote:model.gguf --protocol 7
QLDisconnect remote
~~~

Replace the documentation address with a reachable authorized peer. Exchange
public pins independently; configure the peer listener and export permissions
explicitly as described in the [upstream two-host guide](https://github.com/WebWalker3D/Quantum-Leap/blob/main/docs/TOOLS_6_2.md).
Core does not automatically enroll peers, open ports, or grant remote writes.
These tools use their own existing QL_HOME or default configuration; the
management console has separate identities.

## Host calibration

| Input | 0.1.0 behavior |
|---|---|
| CPU architecture, available CPUs, NUMA, crypto flags | Inventory only |
| Total/available memory and filesystem space | Inventory only |
| Interface state, MTU, reported speed | Inventory only |
| Kernel socket receive limit | Inventory only |
| UDP receive queue | Three 128-packet loopback trials for each of five bounded candidates |
| Candidate selection | Best worst-case received packet count; smallest request wins ties |
| Application | Sets SO_RCVBUF on Core's QCS sockets, before/between associations |
| Periodic recalibration | Every 900 seconds by default; minimum 300 seconds |

~~~sh
qlcore profile
qlcore tune
qlcore status
qlcore agent --interval 900
~~~

Calibration sends no traffic outside loopback and writes a local JSON profile.
It is a reproducible queue-capacity probe, **not** a measurement of WAN
goodput, remote RTT, congestion fairness, or inference performance. Linux may
double or cap the requested socket-buffer size; the actual effective value is
reported. The optimizer does not change packet sizes, credits, cryptography,
trust, key lifetime, durability rules, or the congestion controller. Existing
QLCP and QLServe sockets are not tuned by Core 0.1.

## Local state and maintenance

Default runtime: $XDG_DATA_HOME/quantum-leap-core/runtime (fallback
~/.local/share/quantum-leap-core/runtime).

Default state: $XDG_STATE_HOME/quantum-leap-core (fallback
~/.local/state/quantum-leap-core).

The state directory is owner-only. Private identities and pins live under
identities/; server/client TOML files, scope and port are preserved on
reinitialization. profile.json is diagnostic/calibration state. Only site/
is served. Use qlcore --state /private/path consistently for an isolated
development instance and init --port 49500 for a new port.
Existing settings and mismatched identities are not silently overwritten.

There are no automatic updates. To reinstall, disable user services, stop
foreground processes, back up private state securely, and move the existing
runtime directory aside before re-running the installer. Restore the same
runtime path, run doctor and the live fetch, then reenable services.
Do not delete private state as a routine upgrade step. The installer refuses
to overwrite an existing runtime; a failed installation may leave an incomplete
runtime directory to inspect and move aside before retrying.

## Development and tests

~~~sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-runtime.txt .
python -m unittest discover -s tests -v
~~~

Tests cover bounded calibration, atomic profile publication, private state,
persistent identities, and an actual local QCS transfer over suite 2.
CI checks installer syntax. No WAN performance claims are made.

## Roadmap

1. Qualify clean Linux x86-64 and ARM64 hosts; package verified, self-contained,
   rollback-capable distributions.
2. Define an upstream tuning API for per-connection socket settings,
   performance counters and resource budgets without weakening wire invariants.
3. Introduce adaptive flow credit, pacing and path-aware controllers upstream.
4. Add per-peer profiles, controlled A/B trials, regression rollback and
   workload hints for QLF7/SRP/4 and QCS; compare WAN goodput and fairness.
5. Integrate Feather for native QLHttp management; qualify model-runtime
   verified tensor demand paging separately.
6. Expand platform support and optional approved multi-host coordination.

See [SECURITY.md](SECURITY.md) for threat boundaries and disclosure.

## License

[Common Public Attribution License Version 1.0 (CPAL-1.0)](LICENSE).
Quantum Leap Core by **Blaine Bouvier**. Copyright (c) 2026 Blaine Bouvier.
See [ATTRIBUTION.md](ATTRIBUTION.md) for project and upstream attribution.
