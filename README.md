# Quantum Leap Core

**Install once. Measure the host. Adapt locally.**

Quantum Leap Core is the Linux-first distribution and local management layer
for [Quantum Leap](https://github.com/WebWalker3D/Quantum-Leap) and
[Quantum Content Server](https://github.com/WebWalker3D/QLHttp-Server) (QCS).
Its purpose is to make the ecosystem usable without manually assembling
individual packages, identities, configurations and services.

**Status: 0.2.0 configurable deployment foundation.** Core installs pinned Python runtimes,
provisions a private localhost QCS console, inventories the host, measures
bounded UDP receive-buffer candidates, and applies the selected buffer to its
own QCS sockets. General Quantum Leap transport tuning, browser integration,
signed standalone bundles and system-wide optimization are not implemented.

## Available components

| Component | Function |
|---|---|
| Quantum Leap 6.2.3 | Pinned host tools (QLCP, QLConnect, QLStatus, QLServe, QLTrust, QLKeygen, QLPing, QLDisconnect, QLDoctor) |
| Quantum Content Server 0.1.0 | Native QLH1 content server with a local, read-only management page |
| qlcore | Setup, hardware inventory, calibration, diagnostics, local QCS server and client |
| QLAgent | Periodic local calibration; qlcore agent / qlagent; optional user service |
| Local trust | Separate server/client ML-DSA-65 identities, mutually pinned; explicit hybrid suite 2 |

Core is always installed. Tools, QCS and the scheduled agent are selectable. QCS requires the upstream transport package, which includes its CLI tools; the installer reports that dependency rather than pretending it can omit them. The agent implementation is part of Core; skipping it disables the agent command and omits its service/optional launcher. Manual calibration remains available.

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
~~~

With a terminal and no arguments, the installer presents an interactive wizard
for locations, components, QCS settings, agent interval, calibration, user
services and optional launchers. It prints the complete plan before confirmation.
Press Enter to keep a default. Ctrl-C cancels before installation.
In a non-terminal session, no arguments use defaults without prompting. Any
explicit flags run unattended unless --interactive is supplied.

~~~sh
bash install.sh --help
bash install.sh --interactive
bash install.sh --dry-run --skip-qcs --services agent
~~~

### Installer options

| Option | Default / behavior |
|---|---|
| --prefix / --install-dir PATH | XDG data directory / quantum-leap-core/runtime |
| --state-dir PATH | XDG state directory / quantum-leap-core |
| --ql-home PATH | Existing QL_HOME or ~/.config/quantum-leap |
| --bin-dir PATH | Optional command launchers; none by default; no PATH modifications |
| --components LIST | tools,qcs,agent; all or none also accepted |
| --skip-tools / --skip-qcs / --skip-agent | Omit individual components; QCS requires tools |
| --qcs-bind ADDRESS | 127.0.0.1 or ::1; never a public interface |
| --qcs-port / --port N | 49444; 1024–65535 |
| --qcs-timeout SECONDS | 30; 1–300 |
| --qcs-max-body BYTES | 1048576; 65536–8388608 |
| --agent-interval SECONDS | 900; 300–86400 |
| --calibration auto/on/off | auto: initial calibration if QCS or agent selected |
| --skip-calibration | Skip initial calibration; does not erase an existing profile |
| --services none/qcs/agent/qcs,agent/all | none; only selected components may have services |
| --enable-services | Shortcut for all selected services |
| --service-mode install/enable/start/enable-start | enable-start; install writes units only, enable configures autostart, start starts now, enable-start does both |
| --service-prefix NAME | qlcore; use distinct prefixes for multiple installations |
| --init-tools-identity | Optional upstream QL identity creation/reuse; off by default |
| --pip-cache-dir PATH / --no-pip-cache | Custom cache or disable caching |
| --interactive / --non-interactive (or --yes) | Explicit wizard or unattended mode |
| --dry-run | Print validated plan; no filesystem or service changes |

Use the PYTHON environment variable to select the Python 3.11+ interpreter.
The installer uses that interpreter to create an isolated virtual environment,
installs only selected upstream packages from pinned revisions in
[requirements-runtime.txt](requirements-runtime.txt), and runs dependency and
configuration diagnostics. No source revisions or security options can be
silently weakened. The plan is saved as qlcore-install.json in the runtime;
Core commands and user service units automatically use the selected paths,
port and interval after installation.

### Example installations

**Custom full installation, two background services:**

~~~sh
bash install.sh --non-interactive \
  --prefix "$HOME/apps/quantum" \
  --state-dir "$HOME/.local/state/quantum-lab" \
  --ql-home "$HOME/.config/quantum-lab-peers" \
  --bin-dir "$HOME/.local/bin" \
  --qcs-bind 127.0.0.1 --qcs-port 49500 \
  --agent-interval 600 \
  --services qcs,agent --service-prefix quantum-lab
source "$HOME/apps/quantum/bin/activate"
qlcore doctor
qlcore status
qlcore fetch / > dashboard.html
~~~

**CLI-only installation; no QCS, agent, services or initial probes:**

~~~sh
bash install.sh --non-interactive --components tools --calibration off
~~~

**Agent and tools, no web server, only agent service:**

~~~sh
bash install.sh --components tools,agent --services agent --agent-interval 1800
~~~

Without QCS, the agent records diagnostics only; current tuning is not applied
to upstream QLCP/QLServe sockets.

**Local QCS without an agent service; write QCS unit without enabling it:**

~~~sh
bash install.sh --components qcs --services qcs --service-mode install
~~~

QCS automatically selects the required tools package. Use --components none
for Core only, without any upstream transport or QCS package. Commands for
unselected components fail explicitly. Core-only installs can still run
qlcore profile and manual qlcore tune.

Use separate non-overlapping runtime, state, QL home and launcher paths for
separate installations. Existing runtime directories, conflicting launchers,
different QCS settings and mismatched service definitions are not overwritten.

### Run and manage the selected components

Activate the default runtime (or your chosen prefix):

~~~sh
source "${XDG_DATA_HOME:-$HOME/.local/share}/quantum-leap-core/runtime/bin/activate"
qlcore status
qlcore doctor
~~~

Bash activation sets the selected QL_HOME and deactivation restores its previous
value. Optional launchers also set QL_HOME; if invoking an upstream absolute
path directly or using a different shell, set QL_HOME explicitly or pass
--home. Core's runtime manifest supplies its own state path regardless of
activation. Use --state PATH to override it deliberately.

If QCS and the agent were selected but services not started, run in separate
terminals:

~~~sh
qlcore serve
qlcore agent
~~~

Retrieve a dashboard snapshot in another terminal: qlcore fetch / > dashboard.html.
Open the HTML file in a conventional browser.

Manage selected user services independently:

~~~sh
qlcore services --select qcs --action install
qlcore services --select qcs --action start
qlcore services --select agent --action enable-start
qlcore services --select agent --action stop
qlcore services --select qcs,agent --action disable-stop
~~~

The earlier qlcore services --enable / --disable aliases remain supported.
The default unit names are qlcore-qcs.service and qlcore-agent.service; the
configured service prefix is persisted. Inspect with systemctl --user status
and journalctl --user -u UNIT. These units do not require root or enable
systemd linger. On hosts without a user systemd manager, choose install-only
or foreground mode. Install-only writes files without starting services.
The installer does not make QLServe public or auto-enroll a peer; use the
existing QLServe options and explicit pinned-peer setup for that purpose.

### Local console

QCS defaults to UDP **127.0.0.1:49444** (custom loopback bind and port supported), accepts only the generated pinned local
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
These tools use the configured QL_HOME when activated or launched through the optional launchers; the management console has separate identities.

## Host calibration

| Input | 0.2.0 behavior |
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

Calibration sends no traffic outside loopback and writes a local JSON profile. QCS uses the selected loopback family; without QCS the agent is diagnostic only.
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
is served. The installed runtime automatically selects its saved state; use qlcore --state /private/path for an explicit override. Choose QCS bind, port and settings during installation or init on a fresh state directory.
Existing settings and mismatched identities are not silently overwritten.

There are no automatic updates. To reinstall, disable and stop the selected user services, stop foreground processes, back up private state securely, and move the existing runtime directory aside before re-running the installer with the original options. Remove only the optional launcher files and service unit files that you created if changing their paths or definitions. Restore the same runtime path, run doctor and the live fetch if QCS is installed, then reenable services.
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

Tests cover installation plans, component dependency rules, custom service units, bounded calibration, atomic publication, private state, persistent identities and actual local QCS transfer over suite 2. CI exercises clean component-selective installations as well as installer syntax. No WAN performance claims are made.

## Ziggy: the Quantum Leap specialist

**Ziggy** is the developing Quantum Leap specialist based on **Qwen3-1.7B**. Its [curated training program](training/README.md) teaches installation, diagnosis, optimization and new engineering designs through Quantum Leap material. It includes versioned source evidence, executable installer/arithmetic exercises, worked designs, and REA investigations with separate evaluation cases.

The preparation tools select examples within an exact token budget, retain complex worked solutions, limit redundant variants, and prepare assistant-only labels and length-aware batches. See the curriculum for CPU-only build commands and the measured preparation report.

[REA access](docs/REA.md) is optional and configurable. The `qlrea` bridge provides bounded local inspections and retained evidence for a future Ziggy host. The existing `qlagent` command remains the deterministic calibration service. No trained Ziggy model is bundled, downloaded or activated by the installer.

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
