# SPDX-License-Identifier: CPAL-1.0
# The contents of this file are subject to the Common Public Attribution License
# Version 1.0; you may not use this file except in compliance with the License.
# Obtain a copy at https://opensource.org/license/CPAL-1.0. Software is
# distributed on an "AS IS" basis, WITHOUT WARRANTY OF ANY KIND.
# The Original Code is Quantum Leap Core. The Original Developer is the Initial
# Developer. The Initial Developer is Blaine Bouvier.
# Copyright (c) 2026 Blaine Bouvier. All Rights Reserved.
# Contributor: none designated in this notice.

"""Interactive and unattended Quantum Leap Core installer."""
import argparse
import json
import os
from pathlib import Path
import shlex
import shutil
import socket
import stat
import subprocess
import sys

from .deployment import valid_prefix

ALL = {"tools", "qcs", "agent"}
TOOLS = ("quantum-leap", "ql", "qlcp", "QLCP", "qlstatus", "QLStatus",
         "qlconnect", "QLConnect", "qldisconnect", "QLDisconnect", "qlkeygen",
         "QLKeygen", "qltrust", "QLTrust", "qlserve", "QLServe", "qlping",
         "QLPing", "qldoctor", "QLDoctor")
QCS = ("qcs", "quantum-content-server")


def absolute(value):
    result = Path(os.path.abspath(os.path.expanduser(str(value))))
    if any(ord(c) < 32 for c in str(result)):
        raise ValueError("control characters are not allowed in paths")
    return result


def default_prefix():
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "quantum-leap-core/runtime"


def default_state():
    return Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "quantum-leap-core"


def default_ql_home():
    return Path(os.environ.get("QL_HOME") or Path.home() / ".config/quantum-leap")


def parser():
    p = argparse.ArgumentParser(prog="install.sh", description=__doc__)
    p.add_argument("--prefix", "--install-dir", type=Path, default=default_prefix(), help="isolated runtime directory")
    p.add_argument("--state-dir", type=Path, default=default_state(), help="private Core configuration, identities and profiles")
    p.add_argument("--ql-home", type=Path, default=default_ql_home(), help="QL tools configuration directory in activation and optional launchers")
    p.add_argument("--bin-dir", type=Path, help="optional user command launchers; no PATH edits")
    p.add_argument("--components", default="tools,qcs,agent", help="comma-separated tools,qcs,agent; all or none (Core always installed)")
    for name in sorted(ALL):
        p.add_argument("--skip-" + name, action="store_true", help="omit " + name)
    p.add_argument("--qcs-bind", choices=["127.0.0.1", "::1"], default="127.0.0.1", help="private IPv4 or IPv6 loopback only")
    p.add_argument("--qcs-port", "--port", type=int, default=49444)
    p.add_argument("--qcs-timeout", type=int, default=30, help="QCS idle timeout, 1–300 seconds")
    p.add_argument("--qcs-max-body", type=int, default=1048576, help="QCS body cap, 65536–8388608 bytes")
    p.add_argument("--agent-interval", type=int, default=900, help="300–86400 seconds")
    p.add_argument("--calibration", choices=["auto", "on", "off"], default="auto", help="initial benchmark; auto runs when QCS or agent selected")
    p.add_argument("--skip-calibration", action="store_true", help="alias for --calibration off")
    service = p.add_mutually_exclusive_group()
    service.add_argument("--services", default="none", help="none, qcs, agent, qcs,agent, all")
    service.add_argument("--enable-services", action="store_true", help="select all installed services")
    p.add_argument("--service-mode", choices=["install", "enable", "start", "enable-start"], default="enable-start", help="write units only, enable, start, or both")
    p.add_argument("--service-prefix", default="qlcore", help="unique systemd user unit name prefix")
    p.add_argument("--init-tools-identity", action="store_true", help="explicitly provision or reuse the QL tools identity")
    p.add_argument("--pip-cache-dir", type=Path, help="custom dependency download cache")
    p.add_argument("--no-pip-cache", action="store_true")
    ui = p.add_mutually_exclusive_group()
    ui.add_argument("--interactive", action="store_true")
    ui.add_argument("--non-interactive", "--yes", action="store_true")
    p.add_argument("--dry-run", action="store_true", help="print validated plan without modifying the host")
    return p


def prompt(label, current):
    answer = input(f"{label} [{current}]: ").strip()
    return answer if answer else current


def yes(label, current=False):
    result = prompt(label + " (y/n)", "y" if current else "n").lower()
    if result not in ("y", "yes", "n", "no"):
        raise ValueError("answer y or n")
    return result in ("y", "yes")


def wizard(a):
    print("Quantum Leap Core — custom setup\nPress Enter to keep a default. Ctrl-C cancels before installation.")
    a.prefix = prompt("Runtime directory", str(a.prefix))
    a.state_dir = prompt("Private Core state directory", str(a.state_dir))
    a.components = prompt("Components: tools,qcs,agent / all / none", a.components)
    # QCS needs the transport package, which includes the upstream tools.
    selected = parse_components(a)
    if "tools" in selected:
        a.ql_home = prompt("QL tools home", str(a.ql_home))
        a.init_tools_identity = yes("Create or reuse the QL tools identity now", a.init_tools_identity)
    if "qcs" in selected:
        a.qcs_bind = prompt("QCS loopback bind: 127.0.0.1 or ::1", a.qcs_bind)
        a.qcs_port = int(prompt("QCS UDP port", str(a.qcs_port)))
        a.qcs_timeout = int(prompt("QCS idle timeout (seconds)", str(a.qcs_timeout)))
        a.qcs_max_body = int(prompt("QCS max body (bytes)", str(a.qcs_max_body)))
    if "agent" in selected:
        a.agent_interval = int(prompt("Calibration interval (seconds)", str(a.agent_interval)))
    a.calibration = prompt("Initial calibration: auto/on/off", a.calibration)
    if selected & {"qcs", "agent"}:
        a.services = prompt("Systemd user services: none/qcs/agent/qcs,agent/all", a.services)
        if a.services != "none" or a.enable_services:
            a.service_mode = prompt("Service action: install/enable/start/enable-start", a.service_mode)
            a.service_prefix = prompt("Service unit prefix", a.service_prefix)
    launch = prompt("Optional launcher directory (none or absolute path)", str(a.bin_dir or "none"))
    a.bin_dir = None if launch == "none" else launch
    cache = prompt("Pip download cache: default/none/custom path", str(a.pip_cache_dir or ("none" if a.no_pip_cache else "default")))
    a.no_pip_cache = cache == "none"
    a.pip_cache_dir = None if cache in ("none", "default") else cache
    return a


def parse_components(a):
    if a.components == "all":
        result = set(ALL)
    elif a.components == "none":
        result = set()
    else:
        result = set(a.components.split(","))
        if not result <= ALL:
            raise ValueError("components must be tools,qcs,agent, all or none")
    for name in ALL:
        if getattr(a, "skip_" + name):
            result.discard(name)
    if "qcs" in result:
        if a.skip_tools:
            raise ValueError("QCS requires the Quantum Leap transport package, including its tools; use --skip-qcs with --skip-tools")
        result.add("tools")
    return result


def launch_names(selected):
    return ("qlcore",) + (("qlagent",) if "agent" in selected else ()) + (TOOLS if "tools" in selected else ()) + (QCS if "qcs" in selected else ())


def overlap(a, b):
    a, b = a.resolve(), b.resolve()
    return a == b or a.is_relative_to(b) or b.is_relative_to(a)


def make_plan(a):
    selected = parse_components(a)
    avail = selected & {"qcs", "agent"}
    selection = "all" if a.enable_services else a.services
    services = set() if selection == "none" else (avail if selection == "all" else set(selection.split(",")))
    if not services <= avail:
        raise ValueError("requested service belongs to a skipped or unknown component")
    if a.init_tools_identity and "tools" not in selected:
        raise ValueError("tools identity requires the tools component")
    if a.qcs_bind not in ("127.0.0.1", "::1") or not 1024 <= a.qcs_port <= 65535:
        raise ValueError("QCS requires an unprivileged port and a loopback-only address")
    if not 1 <= a.qcs_timeout <= 300 or not 65536 <= a.qcs_max_body <= 8388608:
        raise ValueError("QCS timeout or body cap outside supported range")
    if not 300 <= a.agent_interval <= 86400:
        raise ValueError("agent interval must be 300–86400 seconds")
    if a.calibration not in ("auto", "on", "off") or a.service_mode not in ("install", "enable", "start", "enable-start"):
        raise ValueError("invalid calibration or service mode")
    if a.pip_cache_dir and a.no_pip_cache:
        raise ValueError("choose custom pip cache or no cache, not both")
    prefix, state, ql_home = map(absolute, (a.prefix, a.state_dir, a.ql_home))
    bin_dir = absolute(a.bin_dir) if a.bin_dir else None
    paths = [prefix, state] + ([ql_home] if "tools" in selected else []) + ([bin_dir] if bin_dir else [])
    for i, x in enumerate(paths):
        for y in paths[i+1:]:
            if overlap(x, y):
                raise ValueError(f"installation, state, QL home and launcher locations must not overlap: {x}, {y}")
    calibrate = not a.skip_calibration and (a.calibration == "on" or (a.calibration == "auto" and bool(avail)))
    return {"schema": 1, "prefix": str(prefix), "state_dir": str(state),
            "ql_home": str(ql_home) if "tools" in selected else None,
            "bin_dir": str(bin_dir) if bin_dir else None, "components": sorted(selected),
            "qcs_bind": a.qcs_bind, "qcs_port": a.qcs_port, "qcs_timeout": a.qcs_timeout,
            "qcs_max_body": a.qcs_max_body, "agent_interval": a.agent_interval,
            "initial_calibration": calibrate, "services": sorted(services),
            "service_mode": a.service_mode, "service_prefix": valid_prefix(a.service_prefix),
            "init_tools_identity": a.init_tools_identity,
            "pip_cache_dir": str(absolute(a.pip_cache_dir)) if a.pip_cache_dir else None,
            "no_pip_cache": a.no_pip_cache, "python": sys.executable}


def preflight(plan):
    prefix, state = Path(plan["prefix"]), Path(plan["state_dir"])
    if prefix.exists() or prefix.is_symlink():
        raise ValueError(f"runtime already exists: {prefix}; refusing overwrite")
    if state.exists() or state.is_symlink():
        st = state.lstat()
        if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077:
            raise ValueError(f"require owner-only real Core state directory: {state}")
        settings = state / "settings.json"
        if "qcs" in plan["components"] and settings.exists():
            old = json.loads(settings.read_text())
            actual = (old["port"], old.get("bind", "127.0.0.1"), old.get("timeout", 30), old.get("max_body", 1048576))
            wanted = tuple(plan[k] for k in ("qcs_port", "qcs_bind", "qcs_timeout", "qcs_max_body"))
            if actual != wanted:
                raise ValueError("existing Core QCS configuration differs; use original options or a new state directory")
    if plan["bin_dir"]:
        directory = Path(plan["bin_dir"])
        for name in launch_names(plan["components"]):
            f = directory / name
            if f.exists() or f.is_symlink():
                raise ValueError(f"launcher already exists: {f}")
    if "tools" in plan["components"] and not shutil.which("git"):
        raise ValueError("Git required to install pinned Quantum Leap sources")
    if plan["services"]:
        directory = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "systemd/user"
        for kind in plan["services"]:
            unit = directory / f"{plan['service_prefix']}-{kind}.service"
            if unit.is_symlink():
                raise ValueError(f"existing symlink service unit: {unit}")
        if plan["service_mode"] != "install":
            if not shutil.which("systemctl"):
                raise ValueError("systemctl unavailable; select --service-mode install or --services none")
            if subprocess.run(["systemctl", "--user", "show-environment"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode:
                raise ValueError("user systemd manager unavailable; choose install-only or no services")
    if "qcs" in plan["services"] and plan["service_mode"] in ("start", "enable-start"):
        family = socket.AF_INET6 if plan["qcs_bind"] == "::1" else socket.AF_INET
        with socket.socket(family, socket.SOCK_DGRAM) as sock:
            sock.bind((plan["qcs_bind"], plan["qcs_port"]))


def run(args, **kwargs):
    subprocess.run([str(x) for x in args], check=True, **kwargs)


def install(plan, source):
    from .__main__ import json_write, private_dir
    preflight(plan)
    prefix = Path(plan["prefix"])
    prefix.parent.mkdir(parents=True, exist_ok=True)
    prefix.mkdir(mode=0o700)
    run([sys.executable, "-m", "venv", prefix])
    python = prefix / "bin/python"
    selected = set(plan["components"])
    deps = []
    for line in (source / "requirements-runtime.txt").read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith(("cryptography==", "quantum-leap-transport @")) and "tools" in selected:
            deps.append(line)
        if line.startswith("quantum-content-server @") and "qcs" in selected:
            deps.append(line)
    pip_opts = ["--disable-pip-version-check"]
    if plan["no_pip_cache"]:
        pip_opts += ["--no-cache-dir"]
    elif plan["pip_cache_dir"]:
        pip_opts += ["--cache-dir", plan["pip_cache_dir"]]
    run([python, "-m", "pip", "install", *pip_opts, *deps, source])
    run([python, "-m", "pip", "check"])
    json_write(prefix / "qlcore-install.json", plan)
    state = private_dir(Path(plan["state_dir"]))
    env = dict(os.environ)
    if plan["ql_home"]:
        env["QL_HOME"] = plan["ql_home"]
        # Preserve the previous tools home across activation/deactivation.
        activate = prefix / "bin/activate"
        text = activate.read_text()
        marker = "deactivate () {\n"
        if marker not in text:
            raise ValueError("unsupported virtualenv activation layout")
        restore = "    if [ \"x${_QLCORE_HOME_SAVED:-}\" = \"xyes\" ]; then\n        if [ \"${_QLCORE_HOME_SET:-}\" = \"x\" ]; then\n            export QL_HOME=\"$_QLCORE_OLD_HOME\"\n        else\n            unset QL_HOME\n        fi\n        unset _QLCORE_HOME_SAVED _QLCORE_HOME_SET _QLCORE_OLD_HOME\n    fi\n"
        text = text.replace(marker, marker + restore, 1)
        text += "\n" + "# Quantum Leap Core tools configuration\n_QLCORE_HOME_SAVED=yes\n_QLCORE_HOME_SET=${QL_HOME+x}\n_QLCORE_OLD_HOME=${QL_HOME-}\nexport QL_HOME=" + shlex.quote(plan["ql_home"]) + "\n"
        activate.write_text(text)

    core = [python, "-m", "qlcore", "--state", state]
    if "qcs" in selected:
        run([*core, "init", "--skip-calibration"], env=env)
    if plan["initial_calibration"]:
        run([*core, "tune"], env=env)
    if plan["init_tools_identity"]:
        run([prefix / "bin/QLKeygen", "--home", plan["ql_home"]], env=env)
    run([*core, "doctor"], env=env)
    if plan["bin_dir"]:
        directory = Path(plan["bin_dir"])
        directory.mkdir(parents=True, exist_ok=True)
        for name in launch_names(selected):
            target = prefix / "bin" / name
            path = directory / name
            lines = ["#!/bin/sh"]
            if name in TOOLS:
                lines.append("export QL_HOME=" + shlex.quote(plan["ql_home"]))
            lines.append("exec " + shlex.quote(str(target)) + ' "$@"')
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o700)
            with os.fdopen(fd, "w") as f:
                f.write("\n".join(lines) + "\n")
    if plan["services"]:
        run([*core, "services", "--select", ",".join(plan["services"]), "--action", plan["service_mode"]], env=env)
    print("\nInstallation complete.")
    print("Activate: source " + shlex.quote(str(prefix / "bin/activate")))
    print("Core state:", state)
    if plan["bin_dir"]:
        print("Optional launchers:", plan["bin_dir"], "(add to PATH yourself if desired)")
    print("Inspect: qlcore status; qlcore doctor")
    if "qcs" in selected:
        print("QCS: qlcore serve (if not already started); qlcore fetch /")
    if "agent" in selected:
        print("Agent: qlcore agent (if not already started)")


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    p = parser()
    a = p.parse_args(argv)
    interactive = a.interactive or (not argv and sys.stdin.isatty() and sys.stdout.isatty())
    try:
        if interactive:
            if not sys.stdin.isatty():
                raise ValueError("interactive mode requires a terminal")
            wizard(a)
        plan = make_plan(a)
        print(json.dumps(plan, indent=2, sort_keys=True), flush=True)
        if a.dry_run:
            return 0
        if sys.version_info < (3, 11):
            raise ValueError("Python 3.11+ required")
        if not sys.platform.startswith("linux") or os.geteuid() == 0:
            raise ValueError("run as an ordinary user on Linux (no sudo)")
        if interactive and not yes("Proceed with this plan", False):
            print("Cancelled.")
            return 0
        os.umask(0o077)
        source = Path(__file__).resolve().parent.parent
        install(plan, source)
        return 0
    except KeyboardInterrupt:
        print("\nCancelled.", file=sys.stderr)
        return 130
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as exc:
        print("install: " + str(exc), file=sys.stderr)
        print("No existing runtime is overwritten; inspect any partial new runtime before retrying.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
