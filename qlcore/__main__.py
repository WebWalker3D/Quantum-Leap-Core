# SPDX-License-Identifier: CPAL-1.0
# The contents of this file are subject to the Common Public Attribution License
# Version 1.0; you may not use this file except in compliance with the License.
# Obtain a copy at https://opensource.org/license/CPAL-1.0. Software is
# distributed on an "AS IS" basis, WITHOUT WARRANTY OF ANY KIND.
# The Original Code is Quantum Leap Core. The Original Developer is the Initial
# Developer. The Initial Developer is Blaine Bouvier.
# Copyright (c) 2026 Blaine Bouvier. All Rights Reserved.
# Contributor: none designated in this notice.

"""Private local deployment, calibration and QCS management."""
import argparse
import contextlib
import fcntl
import html
import json
import os
from pathlib import Path
import platform
import secrets
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import time
from .deployment import deployment, components, require, state_default, agent_interval, service_prefix, valid_prefix

VERSION = "0.2.0"
CANDIDATES = (65536, 131072, 262144, 524288, 1048576)
BURST = 128
PACKET = 1200


def default_state():
    return state_default()


def private_dir(path):
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    s = path.lstat()
    if not stat.S_ISDIR(s.st_mode) or s.st_uid != os.getuid() or s.st_mode & 0o077:
        raise ValueError(f"require owner-only real directory: {path}")
    return path


def state_path(value):
    if not sys.platform.startswith("linux") or os.geteuid() == 0:
        raise ValueError("run Core as an ordinary user on Linux")
    return private_dir(Path(os.path.abspath(os.path.expanduser(str(value)))))


def atomic_write(path, data, mode=0o600):
    fd, name = tempfile.mkstemp(prefix=".qlcore-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as f:
            os.fchmod(f.fileno(), mode)
            f.write(data.encode())
            f.flush()
            os.fsync(f.fileno())
        os.replace(name, path)
        dfd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    finally:
        if os.path.exists(name):
            os.unlink(name)


@contextlib.contextmanager
def lock(root):
    fd = os.open(root / "state.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def json_write(path, obj):
    atomic_write(path, json.dumps(obj, indent=2, sort_keys=True) + "\n")


def read_text(path):
    try:
        return Path(path).read_text().strip()
    except OSError:
        return ""


def integer(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def inventory(root):
    flags = set()
    for line in read_text("/proc/cpuinfo").splitlines():
        if ":" in line and line.split(":", 1)[0].strip() in ("flags", "Features"):
            flags.update(line.split(":", 1)[1].split())
            break
    mem = {}
    for line in read_text("/proc/meminfo").splitlines():
        key, _, value = line.partition(":")
        if key in ("MemTotal", "MemAvailable") and value.split():
            n = integer(value.split()[0])
            if n is not None:
                mem[key + "_bytes"] = n * 1024
    interfaces = []
    for nic in sorted(Path("/sys/class/net").glob("*")):
        speed = integer(read_text(nic / "speed"))
        interfaces.append({"name": nic.name, "mtu": integer(read_text(nic / "mtu")),
                           "speed_mbps": speed if speed and speed > 0 else None,
                           "state": read_text(nic / "operstate")})
    fs = shutil.disk_usage(root)
    return {"architecture": platform.machine(), "kernel": platform.release(),
            "logical_cpus": os.cpu_count(), "available_cpus": len(os.sched_getaffinity(0)),
            "numa_nodes": len(list(Path("/sys/devices/system/node").glob("node[0-9]*"))) or None,
            "cpu_crypto_features": sorted(flags & {"aes", "sha_ni", "sha1", "sha2", "pmull", "avx2", "avx512f"}),
            "memory": mem, "storage": {"total_bytes": fs.total, "free_bytes": fs.free},
            "interfaces": interfaces,
            "socket_receive_ceiling": integer(read_text("/proc/sys/net/core/rmem_max")),
            "sampled_at_unix": int(time.time())}


def probe_buffer(request, bind="127.0.0.1"):
    """Bounded local UDP burst; no external traffic or global sysctl changes."""
    family = socket.AF_INET6 if bind == "::1" else socket.AF_INET
    with socket.socket(family, socket.SOCK_DGRAM) as rx, socket.socket(family, socket.SOCK_DGRAM) as tx:
        rx.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, request)
        effective = rx.getsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF)
        rx.bind((bind, 0))
        rx.setblocking(False)
        tx.settimeout(0.25)
        tx.connect(rx.getsockname())
        payload = bytes(PACKET - 4)
        for i in range(BURST):
            tx.send(i.to_bytes(4, "big") + payload)
        received = set()
        for _ in range(BURST):
            try:
                data = rx.recv(PACKET)
            except BlockingIOError:
                break
            if len(data) == PACKET:
                index = int.from_bytes(data[:4], "big")
                if index < BURST:
                    received.add(index)
        return {"requested_bytes": request, "effective_bytes": effective, "received": len(received)}


def choose(rows):
    if not rows:
        raise ValueError("no successful socket probes")
    return max(rows, key=lambda r: (r["worst_received"], -r["requested_bytes"]))


def render(root, result):
    site = private_dir(root / "site")
    body = html.escape(json.dumps(result, indent=2, sort_keys=True))
    atomic_write(site / "index.html", """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Quantum Leap Core</title><style>
body{font:16px system-ui,sans-serif;max-width:900px;margin:3rem auto;padding:0 1rem;background:#101827;color:#e4edf6}
h1{color:#6ee7dc}pre{white-space:pre-wrap;overflow-wrap:anywhere;background:#1b293b;padding:1rem;border-radius:8px}
small{color:#9bb2c9}</style></head><body><h1>Quantum Leap Core</h1>
<p>Local QCS management console · read-only · suite 2</p>
<p>Agent calibration and hardware inventory (local loopback, not WAN throughput).</p>
<pre>""" + body + """</pre><small>Quantum Leap Core by Blaine Bouvier · CPAL-1.0</small></body></html>
""", 0o644)


def tune(root):
    with lock(root):
        hardware = inventory(root)
        settings = read_json(root / "settings.json") if (root / "settings.json").exists() else {}
        bind = settings.get("bind", "127.0.0.1")
        rows, errors = [], []
        for request in CANDIDATES:
            try:
                trials = [probe_buffer(request, bind) for _ in range(3)]
                rows.append({"requested_bytes": request,
                             "effective_bytes": min(t["effective_bytes"] for t in trials),
                             "worst_received": min(t["received"] for t in trials),
                             "trials": [t["received"] for t in trials]})
            except OSError as exc:
                errors.append({"requested_bytes": request, "error": str(exc)})
        winner = choose(rows)
        result = {"version": 1, "method": "three bounded local UDP bursts per candidate",
                  "packets_per_trial": BURST, "packet_bytes": PACKET,
                  "receive_buffer_request": winner["requested_bytes"],
                  "effective_probe_buffer": winner["effective_bytes"],
                  "worst_received": winner["worst_received"], "candidates": rows,
                  "probe_errors": errors, "applies_to": "Core QCS socket, between associations" if (root / "server.toml").exists() and "qcs" in components() else "diagnostics only; no Core QCS configured",
                  "sampled_at_unix": int(time.time()), "hardware": hardware}
        json_write(root / "profile.json", result)
        if (root / "server.toml").exists() and "qcs" in components():
            render(root, result)
        return result


def key_pair(root, stem):
    from cryptography.hazmat.primitives.asymmetric.mldsa import MLDSA65PrivateKey
    from quantum_leap.files import read_regular, read_pin
    from quantum_leap.cli import keygen, export_public
    private, public = root / (stem + ".key"), root / (stem + ".pub")
    if private.is_symlink() or public.is_symlink():
        raise ValueError("symlink in identity paths")
    if not private.exists():
        if public.exists():
            raise ValueError("pin exists without private identity; refusing rotation")
        keygen(str(private), str(public))
    elif not public.exists():
        export_public(str(private), str(public))
    key = MLDSA65PrivateKey.from_seed_bytes(read_regular(str(private), 32, secret=True))
    if key.public_key().public_bytes_raw() != read_pin(str(public)):
        raise ValueError("local identity and pin mismatch; refusing replacement")


def config_text(port, scope, client, bind="127.0.0.1", timeout=30, max_body=1048576):
    role, peer = ("client", "server") if client else ("server", "client")
    return f'''[server]
root = "site"
identity = "identities/{role}.key"
peer = "identities/{peer}.pub"
bind = "{bind}"
port = {port}
authority = "localhost:{port}"
service = "qlcore/dashboard/v1"
scope_id = "{scope}"
index = ["index.html"]
max_body_bytes = {max_body}
timeout_seconds = {timeout}
'''


def initialize(root, port, bind="127.0.0.1", timeout=30, max_body=1048576, calibrate=True):
    require("qcs")
    if bind not in ("127.0.0.1", "::1") or not 1 <= timeout <= 300 or not 65536 <= max_body <= 8388608:
        raise ValueError("invalid loopback QCS configuration")
    if not 1024 <= port <= 65535:
        raise ValueError("choose an unprivileged port (1024–65535)")
    with lock(root):
        ids = private_dir(root / "identities")
        private_dir(root / "site")
        settings = root / "settings.json"
        if not settings.exists():
            json_write(settings, {"port": port, "scope": secrets.token_hex(32), "bind": bind, "timeout": timeout, "max_body": max_body})
        saved = read_json(settings)
        if (saved["port"], saved.get("bind", "127.0.0.1"), saved.get("timeout", 30), saved.get("max_body", 1048576)) != (port, bind, timeout, max_body):
            raise ValueError("existing QCS settings differ; use original settings or a separate state directory")
        scope = saved["scope"]
        if not isinstance(scope, str) or len(bytes.fromhex(scope)) != 32:
            raise ValueError("invalid local scope")
        key_pair(ids, "server")
        key_pair(ids, "client")
        for role in ("server", "client"):
            path = root / (role + ".toml")
            expected = config_text(port, scope, role == "client", bind, timeout, max_body)
            if not path.exists():
                atomic_write(path, expected)
            elif path.read_text() != expected:
                raise ValueError(f"managed configuration changed: {path}; refusing overwrite")
        if not (root / "site/index.html").exists():
            render(root, read_json(root / "profile.json") if (root / "profile.json").exists() else {"status": "initialized; run tune to calibrate"})
    if calibrate and not (root / "profile.json").exists():
        tune(root)


def load_local(root, role):
    require("qcs")
    from qcs.config import load
    settings = read_json(root / "settings.json")
    expected = config_text(settings["port"], settings["scope"], role == "client", settings.get("bind", "127.0.0.1"), settings.get("timeout", 30), settings.get("max_body", 1048576))
    if (root / (role + ".toml")).read_text() != expected:
        raise ValueError("managed config has been modified")
    cfg = load(root / (role + ".toml"))
    if cfg.bind not in ("127.0.0.1", "::1") or cfg.root != (root / "site").resolve():
        raise ValueError("management console is loopback-only")
    if cfg.php_cgi or cfg.cgi_dir:
        raise ValueError("dynamic handlers are disabled for the management console")
    return cfg


def socket_buffer(sock, root):
    try:
        value = read_json(root / "profile.json")["receive_buffer_request"]
        if type(value) is not int or value not in CANDIDATES:
            raise ValueError("invalid socket buffer profile")
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, value)
    except FileNotFoundError:
        pass
    return sock.getsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF)


def transport(cfg):
    from cryptography.hazmat.primitives.asymmetric.mldsa import MLDSA65PrivateKey, MLDSA65PublicKey
    from quantum_leap.files import read_regular, read_pin
    return (MLDSA65PrivateKey.from_seed_bytes(read_regular(str(cfg.identity), 32, secret=True)),
            MLDSA65PublicKey.from_public_bytes(read_pin(str(cfg.peer))))


def serve(root):
    from quantum_leap import carriers, session, crypto
    from qcs.site import Site
    from qcs.handlers import Handlers
    from qcs.server import serve_connection
    from qcs.protocol import ProtocolError
    cfg = load_local(root, "server")
    key, peer = transport(cfg)
    handlers = Handlers(Site(cfg.root, cfg.index, cfg.profile.max_body),
                        php_cgi=None, cgi_dir=None, authority=cfg.profile.authority)
    with carriers.udp(socket.AF_INET6 if cfg.bind == "::1" else socket.AF_INET) as sock:
        socket_buffer(sock, root)
        sock.bind((cfg.bind, cfg.port))
        print(json.dumps({"listening": [cfg.bind, cfg.port], "suite": 2,
                          "mode": "local-pinned-peer-only"}), flush=True)
        while True:
            socket_buffer(sock, root)
            try:
                with session.accept(sock, key, peer, 10, suite=2) as conn:
                    serve_connection(conn, cfg.profile, handlers, idle_seconds=cfg.timeout,
                                     max_requests=100)
            except TimeoutError:
                continue
            except (ProtocolError, crypto.ProtocolError) as exc:
                print("local session rejected: " + str(exc), file=sys.stderr, flush=True)


def fetch(root, path):
    from quantum_leap import carriers, session
    from qcs.client import fetch as request
    cfg = load_local(root, "client")
    key, peer = transport(cfg)
    with carriers.udp(socket.AF_INET6 if cfg.bind == "::1" else socket.AF_INET) as sock:
        socket_buffer(sock, root)
        sock.bind((cfg.bind, 0))
        with session.connect(sock, (cfg.bind, cfg.port), key, peer, 30, suite=2) as conn:
            code, headers, data = request(conn, cfg.profile, path, timeout=cfg.timeout)
            try:
                conn.close()
            except RuntimeError:
                pass
    sys.stdout.buffer.write(data)
    print(json.dumps({"status": code, "bytes": len(data)}), file=sys.stderr)
    return 0 if code < 400 else 1


def agent(root, interval):
    require("agent")
    if not 300 <= interval <= 86400:
        raise ValueError("interval must be 300–86400 seconds")
    while True:
        try:
            tune(root)
        except (OSError, ValueError) as exc:
            print("calibration failed: " + str(exc), file=sys.stderr, flush=True)
        time.sleep(interval)


def doctor(root):
    from importlib.metadata import version
    selected = components()
    if "qcs" not in selected:
        return {"core": VERSION, "components": sorted(selected), "config": "valid",
                "quantum_leap": version("quantum-leap-transport") if "tools" in selected else None,
                "qcs": None, "live_service_checked": False}
    a, b = load_local(root, "server"), load_local(root, "client")
    key_a, pin_b = transport(a)
    key_b, pin_a = transport(b)
    if (key_a.public_key().public_bytes_raw() != pin_a.public_bytes_raw() or
            key_b.public_key().public_bytes_raw() != pin_b.public_bytes_raw()):
        raise ValueError("local trust pin mismatch")
    with socket.socket(socket.AF_INET6 if a.bind == "::1" else socket.AF_INET, socket.SOCK_DGRAM) as sock:
        effective = socket_buffer(sock, root)
    return {"core": VERSION, "components": sorted(selected), "quantum_leap": version("quantum-leap-transport"),
            "qcs": version("quantum-content-server"), "suite": 2,
            "config": "valid", "local_identity_pins": "match",
            "effective_receive_buffer_bytes": effective, "port": a.port,
            "live_service_checked": False,
            "live_check": "run qlcore fetch / while qlcore serve is running"}


def systemd_arg(value):
    value = str(value)
    if any(ord(c) < 32 for c in value):
        raise ValueError("control character in service argument")
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%").replace("$", "$$") + '"'


def services(root, enable=None, selection="all", action=None, prefix=None, interval=None):
    available = components() & {"qcs", "agent"}
    chosen = available if selection == "all" else set(selection.split(","))
    if not chosen or not chosen <= available:
        raise ValueError("select installed services (qcs, agent, all)")
    prefix = valid_prefix(prefix or service_prefix())
    interval = agent_interval() if interval is None else interval
    if not 300 <= interval <= 86400:
        raise ValueError("agent interval must be 300–86400 seconds")
    action = action or ("enable-start" if enable else "disable-stop")
    if action not in ("install", "enable", "start", "enable-start", "disable-stop", "stop"):
        raise ValueError("unsupported service action")
    if "qcs" in chosen and not (root / "server.toml").exists():
        raise ValueError("initialize QCS before installing its service")
    if action != "install" and shutil.which("systemctl") is None:
        raise ValueError("systemd unavailable; use foreground serve and agent")
    directory = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "systemd/user"
    base = " ".join(systemd_arg(s) for s in [sys.executable, "-m", "qlcore", "--state", root])
    names = [f"{prefix}-{name}.service" for name in sorted(chosen)]
    if action in ("install", "enable", "start", "enable-start"):
        directory.mkdir(parents=True, exist_ok=True)
        pending = []
        for kind in sorted(chosen):
            cmd = "serve" if kind == "qcs" else f"agent --interval {interval}"
            desc = "Quantum Leap local content server" if kind == "qcs" else "Quantum Leap local calibration agent"
            text = f"""[Unit]
Description={desc}

[Service]
Type=simple
ExecStart={base} {cmd}
Restart=on-failure
RestartSec=5
NoNewPrivileges=true
UMask=0077

[Install]
WantedBy=default.target
"""
            target = directory / f"{prefix}-{kind}.service"
            if target.is_symlink() or (target.exists() and target.read_text() != text):
                raise ValueError(f"existing service differs: {target}; refusing overwrite")
            pending.append((target, text))
        for target, text in pending:
            atomic_write(target, text, 0o644)
        if action == "install":
            return
        subprocess.run(["systemctl", "--user", "daemon-reload"], check=True)
    if action in ("stop", "disable-stop"):
        for kind, name in zip(sorted(chosen), names):
            target = directory / name
            command = "serve" if kind == "qcs" else "agent"
            if target.is_symlink() or not target.is_file() or not any(
                    line == f"ExecStart={base} {command}" or line.startswith(f"ExecStart={base} {command} ")
                    for line in target.read_text().splitlines()):
                raise ValueError(f"service not owned by this Core runtime/state: {target}")
    flags = {"enable": ["enable"], "start": ["start"], "enable-start": ["enable", "--now"],
             "disable-stop": ["disable", "--now"], "stop": ["stop"]}
    subprocess.run(["systemctl", "--user", *flags[action], *names], check=True)


def main(argv=None):
    p = argparse.ArgumentParser(prog="qlcore", description=__doc__)
    p.add_argument("--version", action="version", version=VERSION)
    p.add_argument("--state", type=Path, default=default_state())
    sub = p.add_subparsers(dest="command", required=True)
    init = sub.add_parser("init", help="provision private local identities and configuration")
    init.add_argument("--port", type=int, default=None)
    init.add_argument("--bind", choices=["127.0.0.1", "::1"], default=None)
    init.add_argument("--timeout", type=int, default=None)
    init.add_argument("--max-body", type=int, default=None)
    init.add_argument("--skip-calibration", action="store_true")
    for name in ("profile", "tune", "status", "doctor", "serve"):
        sub.add_parser(name)
    get = sub.add_parser("fetch")
    get.add_argument("path", nargs="?", default="/")
    a = sub.add_parser("agent")
    a.add_argument("--interval", type=int, default=agent_interval())
    service = sub.add_parser("services")
    toggle = service.add_mutually_exclusive_group(required=True)
    toggle.add_argument("--enable", action="store_true")
    toggle.add_argument("--disable", action="store_true")
    toggle.add_argument("--action", choices=["install", "enable", "start", "enable-start", "disable-stop", "stop"])
    service.add_argument("--select", default="all", help="qcs, agent, qcs,agent or all")
    service.add_argument("--prefix", default=None)
    service.add_argument("--interval", type=int, default=None)
    args = p.parse_args(argv)
    try:
        root = state_path(args.state)
        cmd = args.command
        if cmd == "init":
            d = deployment()
            initialize(root, args.port if args.port is not None else d.get("qcs_port", 49444),
                       args.bind or d.get("qcs_bind", "127.0.0.1"),
                       args.timeout if args.timeout is not None else d.get("qcs_timeout", 30),
                       args.max_body if args.max_body is not None else d.get("qcs_max_body", 1048576),
                       calibrate=not args.skip_calibration)
            print(root)
        elif cmd == "profile":
            print(json.dumps(inventory(root), indent=2, sort_keys=True))
        elif cmd in ("tune", "agent"):
            if cmd == "tune":
                print(json.dumps(tune(root), indent=2, sort_keys=True))
            else:
                agent(root, args.interval)
        elif cmd == "status":
            report = read_json(root / "profile.json") if (root / "profile.json").exists() else {"calibration": "not run"}
            print(json.dumps({**report, "installation": deployment(), "components": sorted(components())}, indent=2, sort_keys=True))
        elif cmd == "doctor":
            print(json.dumps(doctor(root), indent=2, sort_keys=True))
        elif cmd == "serve":
            require("qcs")
            serve(root)
        elif cmd == "fetch":
            require("qcs")
            return fetch(root, args.path)
        elif cmd == "services":
            services(root, args.enable, args.select, args.action, args.prefix, args.interval)
    except KeyboardInterrupt:
        return 130
    except (OSError, ValueError, RuntimeError, ImportError, KeyError, subprocess.CalledProcessError) as exc:
        print("qlcore: " + str(exc), file=sys.stderr)
        return 1
    return 0


def agent_entry():
    p = argparse.ArgumentParser(prog="qlagent")
    p.add_argument("--state", type=Path, default=default_state())
    p.add_argument("--interval", type=int, default=agent_interval())
    args = p.parse_args()
    return main(["--state", str(args.state), "agent", "--interval", str(args.interval)])


if __name__ == "__main__":
    raise SystemExit(main())
