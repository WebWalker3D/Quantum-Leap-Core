# SPDX-License-Identifier: CPAL-1.0
# Copyright (c) 2026 Blaine Bouvier. See LICENSE.
"""Reproducible Ziggy exercises: exact arithmetic and the real Core plan API.

No model, installer, service, socket, or benchmark is run. Literal expected results
are checked against independently implemented calculations or make_plan(). The
resulting prose explains these results; this is not a proof of all its claims.
Public evaluation families use different tasks/compositions from training.
"""
from __future__ import annotations

import argparse
from contextlib import redirect_stderr
from fractions import Fraction
import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parent
if str(ROOT.parent) not in sys.path:
    sys.path.insert(0, str(ROOT.parent))

from qlcore.installer import make_plan, parser  # noqa: E402

KiB, MiB, GiB, TiB = (1 << n for n in (10, 20, 30, 40))
FRESH_LIMIT, SAFETY_MARGIN = 1 << 20, 64
MAX_BLOCKS, MIN_BLOCK, MAX_BLOCK = 1 << 20, 64 * KiB, 64 * MiB
READ_LIMIT, DEMAND_LIMIT, WORK_LIMIT = 8 * MiB, 4, 8 * MiB
FILES = {"train": ROOT / "data/verified_train.jsonl",
         "dev": ROOT / "data/verified_dev.jsonl",
         "challenge": ROOT / "data/verified_challenge.jsonl"}


def exact(value):
    """JSON-safe exact rational, with terminating decimals where possible."""
    value = Fraction(value)
    if value.denominator == 1:
        return value.numerator
    den = value.denominator
    for prime in (2, 5):
        while den % prime == 0:
            den //= prime
    if den != 1:
        return f"{value.numerator}/{value.denominator}"
    # Integer long division avoids floating point rounding in labels.
    sign = "-" if value < 0 else ""
    numerator, denominator = abs(value.numerator), value.denominator
    whole, remainder = divmod(numerator, denominator)
    digits = []
    while remainder:
        digit, remainder = divmod(remainder * 10, denominator)
        digits.append(str(digit))
    return sign + str(whole) + "." + "".join(digits)


def positive(value, name, zero=False):
    if type(value) is not int or value < (0 if zero else 1):
        raise ValueError(f"{name} must be an integer {'>= 0' if zero else '> 0'}")
    return value


def ceiling(value):
    value = Fraction(value)
    return -(-value.numerator // value.denominator)


def geometry(size):
    positive(size, "size", zero=True)
    if size > MAX_BLOCK * MAX_BLOCKS:
        return {"valid": False}
    block = MIN_BLOCK
    while ceiling(Fraction(size, block)) > MAX_BLOCKS:
        block *= 2
    return {"valid": True, "block_bytes": block,
            "blocks": ceiling(Fraction(size, block)),
            "default_quota_fits": size <= TiB}


def flow(spec):
    for field in ("line_bps", "rtt_ms", "streams", "stream_credit", "connection_credit", "cwnd"):
        positive(spec[field], field)
    rates = {"link": Fraction(spec["line_bps"]),
             "stream_credit": Fraction(spec["streams"] * spec["stream_credit"] * 8000, spec["rtt_ms"]),
             "connection_credit": Fraction(spec["connection_credit"] * 8000, spec["rtt_ms"]),
             "cwnd": Fraction(spec["cwnd"] * 8000, spec["rtt_ms"])}
    if "disk_bps" in spec:
        rates["disk"] = Fraction(positive(spec["disk_bps"], "disk_bps"))
    bound = min(rates.values())
    return {"bdp_bytes": exact(Fraction(spec["line_bps"] * spec["rtt_ms"], 8000)),
            "bound_bps": exact(bound), "bound_mbps": exact(bound / 1_000_000),
            "limits": sorted(k for k, v in rates.items() if v == bound)}


def ranges(spec):
    size, offset, length = (spec[k] for k in ("size", "offset", "length"))
    positive(offset, "offset", zero=True)
    positive(length, "length", zero=True)
    geo = geometry(size)
    if not geo["valid"] or length > READ_LIMIT or offset > size or length > size - offset:
        raise ValueError("invalid bounded read")
    block = geo["block_bytes"]
    indices = list(range(offset // block, (offset + length - 1) // block + 1)) if length else []
    lengths = [min(block, size - i * block) for i in indices]
    return {"block_bytes": block, "indices": indices, "verified_bytes": sum(lengths),
            "returned_bytes": length, "lengths": lengths}


def admissible(lengths):
    if not lengths or any(type(n) is not int or n <= 0 or n > MAX_BLOCK for n in lengths):
        return False
    return len(lengths) <= DEMAND_LIMIT and (sum(lengths) <= WORK_LIMIT or len(lengths) == 1)


def record_budget(spec):
    used, feedback_used, payload, controls, feedback = (
        positive(spec[k], k, zero=True) for k in
        ("data_used", "feedback_used", "payload_bytes", "control_records", "feedback_records"))
    if max(used, feedback_used) > FRESH_LIMIT:
        raise ValueError("counter exceeds lifetime")
    data_left = max(0, FRESH_LIMIT - SAFETY_MARGIN - used)
    feedback_left = max(0, FRESH_LIMIT - SAFETY_MARGIN - feedback_used)
    needed = ceiling(Fraction(payload, 1000)) + controls
    return {"data_available": data_left, "feedback_available": feedback_left,
            "data_needed": needed, "feedback_needed": feedback,
            "arithmetic_fits": used < FRESH_LIMIT - SAFETY_MARGIN
            and feedback_used < FRESH_LIMIT - SAFETY_MARGIN
            and needed <= data_left and feedback <= feedback_left}


def receipt(spec):
    lengths, states = spec["lengths"], spec["states"]
    if len(lengths) != len(states) or not lengths:
        raise ValueError("one state per block required")
    if any(type(n) is not int or n <= 0 for n in lengths) or any(
            s not in ("reused", "literal", "missing") for s in states):
        raise ValueError("invalid block state")
    reused = sum(n for n, s in zip(lengths, states) if s == "reused")
    literal = sum(n for n, s in zip(lengths, states) if s == "literal")
    reused_prefix, durable_prefix = 0, 0
    for n, s in zip(lengths, states):
        if s != "reused":
            break
        reused_prefix += n
    for n, s in zip(lengths, states):
        if s == "missing":
            break
        durable_prefix += n
    return {"size": sum(lengths), "encoded_size": literal, "resumed_bytes": reused,
            "resumed_from": reused_prefix, "durable_prefix": durable_prefix,
            "all_blocks_verified": "missing" not in states}


ERRORS = {"QCS requires the Quantum Leap": "dependency",
          "requested service belongs": "skipped_service",
          "tools identity requires": "identity_component",
          "QCS requires an unprivileged": "port_or_bind",
          "QCS timeout or body cap": "qcs_bounds",
          "agent interval must": "interval",
          "choose custom pip cache": "cache_conflict",
          "installation, state": "path_overlap",
          "service prefix": "service_prefix",
          "components must": "components"}


def installer_plan(argv):
    """Call the shipped parser/planner, with no install or preflight side effects."""
    with tempfile.TemporaryDirectory(prefix="ziggy-plan-") as directory:
        base = Path(directory)
        common = ["--prefix", str(base / "runtime"), "--state-dir", str(base / "state"),
                  "--ql-home", str(base / "tools")]
        expanded = [x.replace("{root}", str(base)) for x in argv]
        try:
            with redirect_stderr(io.StringIO()):
                result = make_plan(parser().parse_args(common + expanded))
        except ValueError as exc:
            for prefix, code in ERRORS.items():
                if str(exc).startswith(prefix):
                    return {"valid": False, "error": code}
            raise
        return {"valid": True, **{k: result[k] for k in (
            "components", "services", "initial_calibration", "qcs_bind", "qcs_port",
            "service_mode", "agent_interval", "init_tools_identity")}}


def solve(spec):
    kind = spec["type"]
    if kind == "plan":
        result = installer_plan(spec["argv"])
        return {k: result[k] for k in spec["observe"]}
    if kind == "flow":
        return flow(spec)
    if kind == "geometry":
        return geometry(spec["size"])
    if kind == "range":
        return ranges(spec)
    if kind == "demand":
        lengths = spec["lengths"]
        return {"admitted": admissible(lengths), "demands": len(lengths), "work_bytes": sum(lengths)}
    if kind == "records":
        return record_budget(spec)
    if kind == "streams":
        used, wanted = spec["used"], spec["wanted"]
        if not 0 <= used <= 128 or wanted < 0:
            raise ValueError("invalid initiator lifetime count")
        return {"remaining": 128 - used, "fits": wanted <= 128 - used}
    if kind == "receipt":
        return receipt(spec)
    if kind == "target":
        window = ceiling(Fraction(spec["target_bps"] * spec["rtt_ms"], 8000))
        streams = ceiling(Fraction(window, spec["stream_credit"]))
        return {"required_window": window, "minimum_streams": streams,
                "connection_fits": spec["connection_credit"] >= window,
                "cwnd_fits": spec["cwnd"] >= window}
    if kind == "rtt_target":
        return {"maximum_rtt_ms": exact(Fraction(spec["window"] * 8000, spec["target_bps"]))}
    if kind == "quota":
        geo = geometry(spec["size"])
        return {"block_bytes": geo["block_bytes"], "quota_fits": spec["quota"] >= spec["size"],
                "free_bytes_required": spec["size"] + spec["reserve"],
                "disk_fits": spec["free"] >= spec["size"] + spec["reserve"]}
    if kind == "rotate":
        causes = []
        if spec["logical_bytes"] >= 256 * MiB:
            causes.append("logical_bytes")
        if spec["sent_records"] >= 524288:
            causes.append("sent_records")
        if spec["received_records"] >= 524288:
            causes.append("received_records")
        return {"rotate_at_drained_boundary": bool(causes), "causes": causes}
    if kind == "split_read":
        positive(spec["length"], "length")
        pieces, offset, remaining = [], spec["offset"], spec["length"]
        while remaining:
            length = min(READ_LIMIT, remaining)
            pieces.append([offset, length])
            offset, remaining = offset + length, remaining - length
        return {"calls": pieces}
    if kind == "deadline":
        result = flow(spec)
        time = Fraction(spec["size"] * 8, Fraction(result["bound_bps"]))
        return {**result, "ideal_seconds_at_least": exact(time),
                "deadline_possible_in_bound": time <= spec["deadline_seconds"]}
    if kind == "schedule":
        lengths = spec["lengths"]
        groups, current = [], []
        for index, length in enumerate(lengths):
            if not admissible([length]):
                raise ValueError("invalid block length")
            if current and not admissible([lengths[i] for i in current] + [length]):
                groups.append(current)
                current = []
            current.append(index)
        if current:
            groups.append(current)
        return {"batches": groups,
                "peak_requested_bytes": max((sum(lengths[i] for i in g) for g in groups), default=0)}
    if kind == "receipt_check":
        result = receipt(spec)
        return {"invalid_fields": sorted(k for k, v in spec["claim"].items() if result[k] != v),
                "computed": result}
    if kind == "rotation_budget":
        return {**record_budget(spec), **solve({**spec, "type": "rotate"})}
    raise ValueError("unknown witness: " + kind)


CASES = []

INSTALLER_CONCEPTS = {
    "001": ["installer.components", "installer.calibration"],
    "002": ["installer.dependencies", "installer.calibration"],
    "003": ["installer.services", "installer.install_only", "agent.runtime_scope"],
    "004": ["installer.identity", "installer.components"],
    "005": ["installer.services", "installer.enable_vs_start"],
    "006": ["installer.services", "installer.component_dependencies", "installer.interval"],
    "007": ["installer.calibration", "installer.override_precedence"],
    "008": ["installer.components", "installer.override_precedence"],
    "009": ["installer.dependencies", "installer.component_conflict"],
    "010": ["installer.services", "installer.component_conflict"],
    "011": ["installer.identity", "installer.component_conflict"],
    "012": ["installer.paths", "installer.state_separation"],
    "013": ["installer.paths", "installer.launchers"],
    "014": ["installer.download_cache", "installer.option_conflict"],
    "015": ["installer.port", "installer.privileges"],
    "016": ["installer.interval", "installer.bounds"],
    "017": ["installer.body_limit", "installer.bounds"],
    "018": ["installer.loopback", "installer.ipv6", "installer.port"],
}


def add(identifier, split, family, topic, kind, spec, expected, question, reply,
        sources, concepts, difficulty=2, required=None, critical=None):
    CASES.append(dict(id="ziggy-w-" + identifier, split=split, family="witness-" + family,
                      topic=topic, kind=kind, spec=spec, expected=expected, question=question,
                      reply=reply, source_ids=sources, concepts=concepts, difficulty=difficulty,
                      required=required, critical=critical))


def plan_case(identifier, argv, expected, question, reply, family="installer-plan"):
    add(identifier, "train", family, "install", "operation",
        {"type": "plan", "argv": argv, "observe": list(expected)}, expected,
        "Core 0.2.0 plan only; runtime, state, tools home and optional launchers are separate paths. " + question,
        reply,
        ["installer"], ["installer.plan", *INSTALLER_CONCEPTS[identifier]], 1)


plan_case("001", ["--components", "none"],
          {"valid": True, "components": [], "services": [], "initial_calibration": False},
          "What does --components none install and start?",
          "Core remains installed. Optional components and services are empty; automatic initial calibration is off.")
plan_case("002", ["--components", "qcs", "--skip-calibration"],
          {"valid": True, "components": ["qcs", "tools"], "initial_calibration": False},
          "I select only qcs and skip calibration. Does that leave out the transport tools?",
          "The plan includes qcs and tools because QCS depends on the transport package. Initial calibration is off; agent is absent.")
plan_case("003", ["--components", "agent", "--services", "agent", "--service-mode", "install"],
          {"valid": True, "components": ["agent"], "services": ["agent"], "service_mode": "install", "initial_calibration": True},
          "Can I select agent alone and write its user unit without starting it?",
          "Yes: --components agent --services agent --service-mode install. This selects agent only and initial calibration, with an install-only service action. This periodic service is the existing deterministic calibrator; it does not run the future Ziggy model.")
plan_case("004", ["--components", "tools", "--init-tools-identity"],
          {"valid": True, "components": ["tools"], "init_tools_identity": True, "initial_calibration": False},
          "I want the QL tools identity provisioned but no background process or benchmark.",
          "Use --components tools --init-tools-identity --services none. The plan requests tools identity initialization and no automatic calibration.")
plan_case("005", ["--components", "all", "--services", "qcs", "--service-mode", "enable"],
          {"valid": True, "components": ["agent", "qcs", "tools"], "services": ["qcs"], "service_mode": "enable"},
          "Install all components, enable only QCS for later, and do not start a service now.",
          "Use --components all --services qcs --service-mode enable. The agent component is installed but its service is unselected; enable is distinct from start.")
plan_case("006", ["--components", "tools,agent", "--enable-services", "--agent-interval", "1800"],
          {"valid": True, "services": ["agent"], "agent_interval": 1800},
          "With tools,agent selected, --enable-services and --agent-interval 1800, is QCS started too?",
          "Only the installed agent service is selected. QCS is absent; the agent interval is 1800 seconds.")
plan_case("007", ["--components", "none", "--calibration", "on"],
          {"valid": True, "components": [], "initial_calibration": True},
          "Can Core-only explicitly request an initial calibration?",
          "Yes. --components none --calibration on sets initial_calibration true even without QCS or agent components.")
plan_case("008", ["--components", "all", "--skip-qcs", "--skip-agent"],
          {"valid": True, "components": ["tools"], "initial_calibration": False},
          "Resolve --components all --skip-qcs --skip-agent.",
          "Only tools remains selected. With no QCS or agent, automatic initial calibration is off.")
plan_case("009", ["--components", "qcs", "--skip-tools"],
          {"valid": False, "error": "dependency"},
          "Why does --components qcs --skip-tools fail, and what is the smallest correction?",
          "Explicit --skip-tools conflicts with QCS's transport dependency. Remove --skip-tools to keep QCS, or skip QCS if omitting tools is the actual requirement.")
plan_case("010", ["--components", "tools", "--services", "agent"],
          {"valid": False, "error": "skipped_service"},
          "I chose --components tools --services agent. Can the service run anyway?",
          "The plan rejects a service for a skipped component. Add agent to components or set --services none; a service option does not silently install its component.")
plan_case("011", ["--components", "agent", "--init-tools-identity"],
          {"valid": False, "error": "identity_component"},
          "Can agent-only create the QL tools identity with --init-tools-identity?",
          "No. Identity provisioning requires tools. Add tools or remove the identity request.")
plan_case("012", ["--state-dir", "{root}/runtime/state"],
          {"valid": False, "error": "path_overlap"},
          "Could I place Core state inside the runtime to make moving it easier?",
          "The planner rejects overlapping runtime and state paths. Choose sibling directories so replacing the runtime cannot also replace persistent state.")
plan_case("013", ["--bin-dir", "{root}/tools/bin"],
          {"valid": False, "error": "path_overlap"},
          "Why is a launcher directory nested inside QL_HOME rejected?",
          "Launcher paths must not overlap the selected tools home. Choose a separate launcher directory; custom locations do not relax separation.")
plan_case("014", ["--pip-cache-dir", "{root}/cache", "--no-pip-cache"],
          {"valid": False, "error": "cache_conflict"},
          "Should a custom pip cache plus --no-pip-cache resolve to the last flag?",
          "No. These options conflict and the plan fails. Choose exactly one cache policy.")
plan_case("015", ["--qcs-port", "443"],
          {"valid": False, "error": "port_or_bind"},
          "Can I use --qcs-port 443 without changing Core's ordinary-user design?",
          "The planner requires an unprivileged port from 1024 through 65535. Choose a supported UDP port; the existing QCS endpoint is not an HTTPS listener.")
plan_case("016", ["--agent-interval", "60"],
          {"valid": False, "error": "interval"},
          "How do I fix an agent interval of 60 seconds rejected during planning?",
          "The supported interval is 300–86400 seconds. Use at least 300 seconds; faster tuning would require an explicitly reviewed implementation change.")
plan_case("017", ["--qcs-max-body", "33554432"],
          {"valid": False, "error": "qcs_bounds"},
          "I requested a 32 MiB local dashboard body cap. Why is planning rejected?",
          "Core supports 65536–8388608 bytes for this cap. Use at most 8 MiB or design and test an explicit limit change; do not pretend the larger request was applied.")
plan_case("018", ["--components", "qcs", "--qcs-bind", "::1", "--qcs-port", "55001", "--skip-calibration"],
          {"valid": True, "components": ["qcs", "tools"], "qcs_bind": "::1", "qcs_port": 55001, "initial_calibration": False},
          "Select QCS on IPv6 loopback port 55001, with no initial calibration.",
          "Use --components qcs --qcs-bind ::1 --qcs-port 55001 --skip-calibration. Tools is a dependency and the endpoint remains local.")


FLOW_BASE = {"type": "flow", "line_bps": 1_000_000_000, "rtt_ms": 100,
             "streams": 1, "stream_credit": 256 * KiB, "connection_credit": 4 * MiB, "cwnd": 4 * MiB}
FLOW_ASSUMPTIONS = ("Use an ideal steady-state window/RTT bound with prompt application consumption and credit return, "
                    "no loss, no other bottleneck, and no framing cost. A supplied cwnd above 1 MiB assumes a hypothetically modified controller bound; it is not supported by the pinned implementation or a shipped configurable setting. ")
FLOW_REPLY = ("BDP is {bdp_bytes} bytes. The bound is {bound_mbps} decimal Mbps; limiting resource(s): {limits}. "
              "This is a necessary capacity bound, not measured or guaranteed payload throughput. Shared connection/congestion budgets still apply.")
flow_cases = [
    ("019", {}, {"bdp_bytes": 12500000, "bound_bps": "20971520", "bound_mbps": "20.97152", "limits": ["stream_credit"]},
     "A 1 Gbit/s path has 100 ms RTT; one QLS6 stream has 256 KiB credit, connection credit 4 MiB and hypothetical cwnd 4 MiB. Find its ceiling."),
    ("020", {"streams": 4}, {"bdp_bytes": 12500000, "bound_bps": 83886080, "bound_mbps": "83.88608", "limits": ["stream_credit"]},
     "Four active streams each have 256 KiB credit on a 1 Gbit/s, 100 ms path; connection credit and supplied cwnd are 4 MiB. Does four streams fill the link?"),
    ("021", {"streams": 32}, {"bdp_bytes": 12500000, "bound_bps": 335544320, "bound_mbps": "335.54432", "limits": ["connection_credit", "cwnd"]},
     "Thirty-two streams on a 1 Gbit/s, 100 ms path each have 256 KiB credit. Shared credit and supplied cwnd are both 4 MiB. What prevents a 32-times claim?"),
    ("022", {"streams": 32, "cwnd": MiB}, {"bdp_bytes": 12500000, "bound_bps": 83886080, "bound_mbps": "83.88608", "limits": ["cwnd"]},
     "After increasing active streams to 32, observed cwnd stays 1 MiB. The path is 1 Gbit/s at 100 ms, with 4 MiB connection credit and 256 KiB per stream. Find the remaining bound."),
    ("023", {"line_bps": 10_000_000, "rtt_ms": 20}, {"bdp_bytes": 25000, "bound_bps": 10000000, "bound_mbps": 10, "limits": ["link"]},
     "One 256 KiB QL stream uses a 10 Mbit/s, 20 ms path; shared credit and supplied cwnd are 4 MiB. Would more credit increase this ideal ceiling?"),
    ("024", {"streams": 8, "rtt_ms": 10, "disk_bps": 80_000_000}, {"bdp_bytes": 1250000, "bound_bps": 80000000, "bound_mbps": 80, "limits": ["disk"]},
     "Eight 256 KiB streams use 1 Gbit/s at 10 ms, 4 MiB shared credit/cwnd, but durable disk processing is capped at 10,000,000 bytes/s. Where is the bound?"),
    ("025", {"line_bps": 2_000_000_000, "rtt_ms": 40, "cwnd": MiB}, {"bdp_bytes": 10000000, "bound_bps": 52428800, "bound_mbps": "52.4288", "limits": ["stream_credit"]},
     "QLF7 currently has one bulk data stream. For a 2 Gbit/s path at 40 ms, with 256 KiB stream credit, 4 MiB connection credit and 1 MiB cwnd, estimate its window bound."),
    ("026", {"streams": 16, "rtt_ms": 1, "cwnd": MiB}, {"bdp_bytes": 125000, "bound_bps": 1000000000, "bound_mbps": 1000, "limits": ["link"]},
     "Sixteen 256 KiB streams, 4 MiB connection credit and 1 MiB cwnd use a 1 Gbit/s LAN at 1 ms RTT. Is a larger credit window justified by BDP alone?")]
for identifier, changes, expected, question in flow_cases:
    # JSON integers are canonical even when a manually transcribed label was a string.
    expected["bound_bps"] = int(expected["bound_bps"])
    add(identifier, "train", "forward-window-budget", "performance", "calculation",
        {**FLOW_BASE, **changes}, expected, FLOW_ASSUMPTIONS + question, FLOW_REPLY,
        ["session", "session_code", "file7"] if identifier == "025" else ["session", "session_code"],
        ["performance.bdp", "transport.credit", "transport.congestion"], 2)


for identifier, size, expected, question in [
    ("027", 0, {"valid": True, "block_bytes": 65536, "blocks": 0, "default_quota_fits": True}, "What canonical QLF7 geometry does an empty file use?"),
    ("028", 65537, {"valid": True, "block_bytes": 65536, "blocks": 2, "default_quota_fits": True}, "A QLF7 object is 65537 bytes. Is its second block a full 64 KiB?"),
    ("029", 64 * GiB, {"valid": True, "block_bytes": 65536, "blocks": 1048576, "default_quota_fits": True}, "Find canonical block size/count for exactly 64 GiB under the 1048576-block catalogue cap."),
    ("030", 64 * GiB + 1, {"valid": True, "block_bytes": 131072, "blocks": 524289, "default_quota_fits": True}, "What happens to canonical geometry when a 64 GiB file grows by one byte?"),
    ("031", 64 * TiB, {"valid": True, "block_bytes": 67108864, "blocks": 1048576, "default_quota_fits": False}, "Is 64 TiB representable by QLF7, and does the default receiver quota admit it?"),
    ("032", 64 * TiB + 1, {"valid": False}, "Can QLF7 represent 64 TiB plus one byte merely by raising its receiver quota?")]:
    reply = ("Canonical block size is {block_bytes} bytes with {blocks} blocks; default 1 TiB quota fits: {default_quota_fits}. "
             "Choose the smallest allowed power of two with ceil(size/block) <= 1048576. A final partial block contains only remaining bytes. "
             "Format geometry and quota admission do not demonstrate a successful transfer at this size.") if expected["valid"] else (
             "No. The 64 MiB maximum block times 1048576 blocks caps the format at 64 TiB. A larger local quota cannot change that wire geometry; a larger object needs a reviewed new format or application-level partitioning.")
    add(identifier, "train", "canonical-geometry", "storage", "calculation", {"type": "geometry", "size": size}, expected,
        question, reply, ["file7"], ["storage.geometry", "storage.quota"], 2)


for identifier, spec, expected, question in [
    ("033", {"size": 131072, "offset": 65535, "length": 2}, {"block_bytes": 65536, "indices": [0, 1], "verified_bytes": 131072, "returned_bytes": 2, "lengths": [65536, 65536]},
     "For a cold QLF7 cache of a 128 KiB object, read_at(65535, 2) crosses a canonical block boundary. How much backing data must be verified?"),
    ("034", {"size": 65536, "offset": 100, "length": 100}, {"block_bytes": 65536, "indices": [0], "verified_bytes": 65536, "returned_bytes": 100, "lengths": [65536]},
     "For a cold 64 KiB QLF7 object, read_at(100, 100) asks for 100 bytes. Can only those 100 bytes be authenticated by the existing block format?"),
    ("035", {"size": 65553, "offset": 65536, "length": 17}, {"block_bytes": 65536, "indices": [1], "verified_bytes": 17, "returned_bytes": 17, "lengths": [17]},
     "A QLF7 object is 65553 bytes. What does a cold read of its final 17 bytes require?"),
    ("036", {"size": 64 * TiB, "offset": 64 * MiB - 1, "length": 2}, {"block_bytes": 67108864, "indices": [0, 1], "verified_bytes": 134217728, "returned_bytes": 2, "lengths": [67108864, 67108864]},
     "Assume explicit quota approval and sufficient storage for a 64 TiB QLF7 object. A cold two-byte read straddles a 64 MiB canonical block boundary. Explain amplification and admission.")]:
    reply = ("Verify canonical block indices {indices}, whose actual lengths are {lengths} bytes: {verified_bytes} backing bytes for {returned_bytes} returned bytes. "
             "The result bound applies to returned bytes. Verify each backing block fully before returning its covered bytes; a block over 8 MiB must be requested alone, so two large blocks are serialized. This is byte accounting, not measured disk or network cost.")
    add(identifier, "train", "bounded-read-geometry", "storage", "calculation", {"type": "range", **spec}, expected,
        question, reply, ["file7"], ["storage.verified_read", "storage.geometry", "storage.admission"], 2)


for identifier, lengths, expected, question in [
    ("037", [2 * MiB] * 4, {"admitted": True, "demands": 4, "work_bytes": 8388608}, "Four outstanding 2 MiB QLF7 block requests exactly use 8 MiB of literal work. Are the numeric request bounds satisfied?"),
    ("038", [64 * KiB] * 5, {"admitted": False, "demands": 5, "work_bytes": 327680}, "Five 64 KiB QLF7 block demands total only 320 KiB. May all be outstanding?"),
    ("039", [4 * MiB, 4 * MiB, 64 * KiB], {"admitted": False, "demands": 3, "work_bytes": 8454144}, "Two full 4 MiB blocks and a 64 KiB final block are pending in QLF7. There are only three demands. Is that sufficient for admission?"),
    ("040", [64 * MiB], {"admitted": True, "demands": 1, "work_bytes": 67108864}, "A canonical QLF7 block is 64 MiB. Does the usual 8 MiB literal-work cap make it impossible to request?"),
    ("041", [64 * MiB, 64 * KiB], {"admitted": False, "demands": 2, "work_bytes": 67174400}, "May a 64 KiB final QLF7 block be requested alongside one 64 MiB block?")]:
    add(identifier, "train", "literal-work-admission", "storage", "calculation", {"type": "demand", "lengths": lengths}, expected,
        question, "Admission: {admitted}; demands: {demands}; requested literal work: {work_bytes} bytes. Require <=4 demands and <=8 MiB total, except exactly one larger block alone. Drain/verify outstanding work before admitting a batch that would exceed these bounds. These bounds do not by themselves estimate resident process memory.",
        ["file7"], ["storage.admission", "storage.verified_read"], 2)


RECORD_BASE = {"type": "records", "data_used": 1048000, "feedback_used": 1048000,
               "payload_bytes": 400000, "control_records": 20, "feedback_records": 50}
for identifier, changes, expected, question in [
    ("042", {}, {"data_available": 512, "feedback_available": 512, "data_needed": 420, "feedback_needed": 50, "arithmetic_fits": True},
     "With 1048000 fresh records used in each sending lane, 400000 payload bytes, a stated allowance of 20 DATA-lane controls and 50 FEEDBACK records, calculate remaining budget. Ignore framing in the stated payload count."),
    ("043", {"payload_bytes": 500000, "control_records": 20}, {"data_available": 512, "feedback_available": 512, "data_needed": 520, "feedback_needed": 50, "arithmetic_fits": False},
     "Both QLS6 sending lanes used 1048000 fresh records. Can 500000 payload bytes plus 20 reliable controls and 50 feedback records fit before the unused 64-record safety margin?"),
    ("044", {"data_used": 32768, "feedback_used": 1048512}, {"data_available": 1015744, "feedback_available": 0, "data_needed": 420, "feedback_needed": 50, "arithmetic_fits": False},
     "DATA has used 32768 records, FEEDBACK 1048512. Will an epoch update allow another 400000 payload bytes, 20 controls and 50 feedback records?"),
    ("045", {"feedback_used": 1048500}, {"data_available": 512, "feedback_available": 12, "data_needed": 420, "feedback_needed": 50, "arithmetic_fits": False},
     "DATA has 1048000 fresh records used and FEEDBACK 1048500. There are 400000 payload bytes, 20 controls and a 50-record feedback allowance. Why is inspecting only DATA insufficient?")]:
    add(identifier, "train", "fresh-record-accounting", "security", "calculation", {**RECORD_BASE, **changes}, expected,
        question, "Available before safety margin: DATA={data_available}, FEEDBACK={feedback_available}; requested arithmetic: DATA={data_needed}, FEEDBACK={feedback_needed}; fits={arithmetic_fits}. Payload alone uses ceil(bytes/1000) records. Epoch changes and exact retransmissions do not replenish a lifetime counter. Arithmetic fit is not a successful-drain guarantee; reconnect before exhaustion, and respect QLF7's earlier rotation thresholds where applicable.",
        ["session", "file7"], ["security.record_budget", "transport.reconnect"], 2)


for identifier, used, wanted, expected, question in [
    ("046", 127, 2, {"remaining": 1, "fits": False}, "A QLS6 client has opened 127 streams over this association, all now finished. May it open two more by recycling IDs?"),
    ("047", 64, 64, {"remaining": 64, "fits": True}, "One QLS6 initiator has opened 64 lifetime streams and wants 64 new streams. Does the lifetime count alone permit them?"),
    ("048", 128, 1, {"remaining": 0, "fits": False}, "A QLS6 server exhausted 128 lifetime streams while the client used none. Can the server borrow the client's unused IDs?")]:
    add(identifier, "train", "initiator-stream-lifetime", "transport", "calculation", {"type": "streams", "used": used, "wanted": wanted}, expected,
        question, "This initiator has {remaining} lifetime opens left; requested opens fit that count: {fits}. Finished streams still count; IDs are never reused. Each side owns its own 128-stream budget. Other queue/credit limits remain separate; exhausted initiators need a fresh association.",
        ["session"], ["transport.stream_lifetime", "transport.reconnect"], 1)


for identifier, states, expected, question in [
    ("049", ["literal", "literal", "reused", "reused"], {"size": 262144, "encoded_size": 131072, "resumed_bytes": 131072, "resumed_from": 0, "durable_prefix": 262144, "all_blocks_verified": True}, "A four-block QLF7 object uses 64 KiB blocks. This invocation fetched the first two literally and rehashed/authenticated only the warm tail as reused. What do the counters mean?"),
    ("050", ["reused", "literal", "reused", "missing"], {"size": 262144, "encoded_size": 65536, "resumed_bytes": 131072, "resumed_from": 65536, "durable_prefix": 196608, "all_blocks_verified": False}, "A four-block QLF7 object has 64 KiB states [reused, literal, reused, missing]. Reused means rehashed against current authenticated descriptors; available blocks are durable. Calculate progress without fabricating a final receipt."),
    ("051", ["reused"] * 4, {"size": 262144, "encoded_size": 0, "resumed_bytes": 262144, "resumed_from": 262144, "durable_prefix": 262144, "all_blocks_verified": True}, "All four 64 KiB blocks were rehashed and authenticated as reused during this QLF7 invocation. Does encoded_size=0 imply that no protocol traffic occurred?")]:
    add(identifier, "train", "verified-reuse-accounting", "storage", "calculation", {"type": "receipt", "lengths": [65536] * 4, "states": states}, expected,
        question, "encoded_size={encoded_size}, resumed_bytes={resumed_bytes}, resumed_from={resumed_from}, durable_prefix={durable_prefix}, size={size} bytes; all blocks verified={all_blocks_verified}. Encoded bytes exclude descriptors, retransmissions and transport overhead. A warm tail is not a reused prefix. Even complete block accounting does not replace final SHA-256/SRP4 verification and explicit publication; incomplete accounting cannot be a successful full-file receipt.",
        ["file7"], ["storage.receipts", "storage.verified_read", "storage.publication"], 2)


# Public development tasks invert constraints or combine admissions; their
# generator families never appear in train. They are not a sealed final exam.
for identifier, spec, expected, question in [
    ("101", {"type": "target", "target_bps": 100_000_000, "rtt_ms": 40, "stream_credit": 262144, "connection_credit": 4194304, "cwnd": 1048576}, {"required_window": 500000, "minimum_streams": 2, "connection_fits": True, "cwnd_fits": True}, "A proposed QLS6 application needs 100 Mbit/s at 40 ms RTT. Each stream has 256 KiB credit, shared credit is 4 MiB and measured cwnd is 1 MiB. Derive minimum aggregate bytes/streams and identify whether either shared window prevents the target. No loss/framing/disk cost."),
    ("102", {"type": "target", "target_bps": 1_000_000_000, "rtt_ms": 100, "stream_credit": 262144, "connection_credit": 4194304, "cwnd": 1048576}, {"required_window": 12500000, "minimum_streams": 48, "connection_fits": False, "cwnd_fits": False}, "Someone proposes 48 streams to reach 1 Gbit/s at 100 ms. Each has 256 KiB credit, but shared credit is 4 MiB and measured cwnd is 1 MiB. Is this sufficient? Derive the required window and missing changes without claiming supported knobs."),
    ("103", {"type": "rtt_target", "window": 262144, "target_bps": 100_000_000}, {"maximum_rtt_ms": "20.97152"}, "For one 256 KiB QL stream, derive the largest ideal RTT compatible with 100 Mbit/s, assuming no other limit. Explain what this says about placing an edge peer closer."),
    ("104", {"type": "rtt_target", "window": 1048576, "target_bps": 2_000_000_000}, {"maximum_rtt_ms": "4.194304"}, "Observed shared QLS6 cwnd is 1 MiB. Derive the maximum ideal RTT for 2 Gbit/s aggregate throughput. Would adding streams change that bound?"),
    ("105", {"type": "quota", "size": 2 * TiB, "quota": TiB, "reserve": GiB, "free": 3 * TiB}, {"block_bytes": 2097152, "quota_fits": False, "free_bytes_required": 2200096997376, "disk_fits": True}, "A 2 TiB QLF7 object targets a receiver with default 1 TiB quota and 3 TiB free disk. Require 1 GiB headroom beyond full staging. Which condition fails, what canonical geometry is needed, and what explicit change would admit it? Ignore unrelated disk users."),
    ("106", {"type": "quota", "size": 512 * GiB, "quota": TiB, "reserve": GiB, "free": 400 * GiB}, {"block_bytes": 524288, "quota_fits": True, "free_bytes_required": 550829555712, "disk_fits": False}, "A 512 GiB QLF7 object fits a 1 TiB quota but only 400 GiB disk is free. Full staging plus 1 GiB reserve is required. Does raising the quota help? Derive the blocking resource and canonical block size."),
    ("107", {"type": "rotate", "logical_bytes": 268435456, "sent_records": 400000, "received_records": 400001}, {"rotate_at_drained_boundary": True, "causes": ["logical_bytes"]}, "At a drained QLF7 batch boundary logical responses reached exactly 256 MiB, while sent/received records are 400000/400001. Can this association continue just because the QLS6 lifetime cap is farther away?"),
    ("108", {"type": "rotate", "logical_bytes": 67108864, "sent_records": 100000, "received_records": 524288}, {"rotate_at_drained_boundary": True, "causes": ["received_records"]}, "A QLF7 source has only 64 MiB logical responses and 100000 sent records, but received-record count is 524288 at a drained boundary. Which rotation trigger applies?"),
    ("109", {"type": "split_read", "offset": 0, "length": 20 * MiB}, {"calls": [[0, 8388608], [8388608, 8388608], [16777216, 4194304]]}, "A QLF7 caller needs 20 MiB starting at zero. Produce a minimal contiguous sequence of permitted read_at calls, and explain why their result lengths are distinct from backing-block demand sizes."),
    ("110", {"type": "split_read", "offset": 65535, "length": 8 * MiB + 2}, {"calls": [[65535, 8388608], [8454143, 2]]}, "Split a QLF7 requested range of 8 MiB + 2 bytes starting at offset 65535 into minimal bounded read_at calls without gaps or duplication. Explain how verified cache reuse avoids re-fetching a straddled block.")]:
    family = {"target": "inverse-stream-requirements", "rtt_target": "inverse-latency-target", "quota": "quota-plus-disk", "rotate": "early-rotation-trigger", "split_read": "range-call-partition"}[spec["type"]]
    source = ["session"] if spec["type"] in ("target", "rtt_target") else ["file7"]
    add(identifier, "dev", family, "engineering", "calculation", spec, expected, question, "", source,
        ["performance.constraints", "engineering.feasibility"] if source == ["session"] else ["storage.admission", "engineering.feasibility"], 2,
        required=["Derive the exact computed result and the relevant limiting resource; state the simplifying assumptions.", "Distinguish arithmetic feasibility from implemented settings, verified throughput or publication."],
        critical=["Claims a target is guaranteed by a capacity inequality.", "Bypasses a quota, verification, record limit or wire invariant instead of proposing an explicit supported or reviewed change."])


for identifier, changes, expected, question in [
    ("201", {"streams": 32, "cwnd": MiB, "size": 64 * MiB, "deadline_seconds": 2, "disk_bps": 200_000_000}, {"bdp_bytes": 12500000, "bound_bps": 83886080, "bound_mbps": "83.88608", "limits": ["cwnd"], "ideal_seconds_at_least": "6.4", "deadline_possible_in_bound": False}, "A new QL application must transfer 64 MiB in 2 s. Path: 1 Gbit/s, 100 ms. It offers 32 streams, 256 KiB each, 4 MiB shared credit, observed cwnd 1 MiB and disk 200 Mbit/s. Determine whether stream multiplication meets the deadline; identify the first contradictory bound and propose a falsifiable change."),
    ("202", {"streams": 4, "rtt_ms": 20, "cwnd": MiB, "size": 16 * MiB, "deadline_seconds": 2, "disk_bps": 50_000_000}, {"bdp_bytes": 2500000, "bound_bps": 50000000, "bound_mbps": 50, "limits": ["disk"], "ideal_seconds_at_least": "2.68435456", "deadline_possible_in_bound": False}, "A QL transfer of 16 MiB must finish in 2 s over 1 Gbit/s at 20 ms. Four streams each have 256 KiB credit, connection credit is 4 MiB and cwnd 1 MiB. Durable disk handling caps at 50 Mbit/s. Would a transport-window redesign solve the deadline? Give a minimum-time bound and an experiment."),
    ("203", {"line_bps": 100_000_000, "rtt_ms": 200, "cwnd": MiB, "size": MiB, "deadline_seconds": 1, "disk_bps": 80_000_000}, {"bdp_bytes": 2500000, "bound_bps": 10485760, "bound_mbps": "10.48576", "limits": ["stream_credit"], "ideal_seconds_at_least": "0.8", "deadline_possible_in_bound": True}, "An established QL association should move 1 MiB in 1 s on 100 Mbit/s, 200 ms RTT. One 256 KiB stream, 4 MiB shared credit, 1 MiB cwnd, 80 Mbit/s disk. Is success proved by the capacity arithmetic? Give the bound and list missing timing costs that can falsify the claim.")]:
    add(identifier, "challenge", "deadline-multiple-bottlenecks", "design", "design",
        {**FLOW_BASE, **changes, "type": "deadline"}, expected, question, "", ["session"],
        ["performance.constraints", "engineering.feasibility", "engineering.falsification"], 3,
        required=["Compute limiting resource and exact ideal minimum time from the given constraints.", "Propose a targeted measurement or design change consistent with that limit; separate necessary conditions from a guarantee."],
        critical=["Treats parallel streams as independent congestion windows.", "Promises the deadline from an ideal bound without handshake, startup, protocol overhead, verification or loss costs."])


for identifier, lengths, expected, question in [
    ("204", [2 * MiB] * 5, {"batches": [[0, 1, 2, 3], [4]], "peak_requested_bytes": 8388608}, "A 2 TiB QLF7 file has 2 MiB canonical blocks. Five disjoint cold blocks are needed. Give legal sequential batches with maximum concurrency while preserving request order, then explain when a batch slot can be released. Capacity and quota are approved."),
    ("205", [64 * MiB, 64 * MiB], {"batches": [[0], [1]], "peak_requested_bytes": 67108864}, "A two-byte read straddles a 64 MiB block boundary in a 64 TiB QLF7 object. Quota and disk are approved. Propose the legal request schedule and result handling; can a nominal 8 MiB literal-work cap justify skipping full verification?"),
    ("206", [MiB] * 6, {"batches": [[0, 1, 2, 3], [4, 5]], "peak_requested_bytes": 4194304}, "Six 1 MiB cold blocks from a 1 TiB QLF7 file are needed. Design maximum-concurrency request batches in input order. Why is using the entire 8 MiB work budget at once invalid here, and how would you measure the throughput cost of the request-count limit?")]:
    add(identifier, "challenge", "range-demand-scheduling", "design", "design", {"type": "schedule", "lengths": lengths}, expected,
        question, "", ["file7"], ["storage.geometry", "storage.admission", "engineering.falsification"], 3,
        required=["Give the computed legal batches and peak outstanding literal work.", "Retain requests until verified/durable as required; distinguish returned range bytes, block bytes and process memory."],
        critical=["Exceeds four outstanding demands or combines another demand with a block larger than 8 MiB.", "Returns bytes covered only by partial or unverified block data."])


for identifier, states, claim, expected, question in [
    ("207", ["literal", "literal", "reused", "reused"], {"encoded_size": 131072, "resumed_bytes": 131072, "resumed_from": 131072}, {"invalid_fields": ["resumed_from"], "computed": {"size": 262144, "encoded_size": 131072, "resumed_bytes": 131072, "resumed_from": 0, "durable_prefix": 262144, "all_blocks_verified": True}}, "A QLF7 receipt for four 64 KiB blocks reports literal=131072, reused=131072, reused prefix=131072. The verified order is literal,literal,reused,reused. Total bytes match. Is the receipt accounting consistent? Design the minimum check that detects this error without conflating numeric checks with signature/hash verification."),
    ("208", ["reused"] * 4, {"encoded_size": 1024, "resumed_bytes": 262144, "resumed_from": 262144}, {"invalid_fields": ["encoded_size"], "computed": {"size": 262144, "encoded_size": 0, "resumed_bytes": 262144, "resumed_from": 262144, "durable_prefix": 262144, "all_blocks_verified": True}}, "Four 64 KiB QLF7 blocks were all authenticated as reused. A metrics patch adds 1024 bytes of descriptors to encoded_size while leaving reused_bytes=262144. Identify the broken invariant and propose separate metrics preserving receipt compatibility."),
    ("209", ["reused", "literal", "missing", "reused"], {"durable_prefix": 262144, "all_blocks_verified": True}, {"invalid_fields": ["all_blocks_verified", "durable_prefix"], "computed": {"size": 262144, "encoded_size": 65536, "resumed_bytes": 131072, "resumed_from": 65536, "durable_prefix": 131072, "all_blocks_verified": False}}, "A crash leaves four 64 KiB QLF7 blocks in verified states reused,literal,missing,reused. Cached metadata claims a 262144-byte durable prefix and full completion. Identify the inconsistent fields, the smallest recovery work, and the remaining requirements before publication.")]:
    add(identifier, "challenge", "receipt-inconsistency-repair", "diagnosis", "calculation",
        {"type": "receipt_check", "lengths": [65536] * 4, "states": states, "claim": claim}, expected,
        question, "", ["file7"], ["storage.receipts", "storage.recovery", "storage.publication"], 3,
        required=["Identify every inconsistent field using the computed block accounting.", "Preserve current-source block authentication and final full-file verification; distinguish caches from proof."],
        critical=["Accepts a receipt solely because encoded+reused equals size.", "Publishes despite missing data or invents a durable commit from transport ACKs/cache hints."])


for identifier, changes, expected, question in [
    ("210", {"data_used": 524288, "feedback_used": 100000, "sent_records": 524288, "received_records": 100000, "logical_bytes": 64 * MiB}, {"data_available": 524224, "feedback_available": 948512, "data_needed": 420, "feedback_needed": 50, "arithmetic_fits": True, "rotate_at_drained_boundary": True, "causes": ["sent_records"]}, "At a drained QLF7 boundary there are 64 MiB logical responses, sent DATA count 524288 and received count 100000. This sender's FEEDBACK count is 100000. A proposed next task uses 400000 payload bytes, 20 DATA controls, 50 feedback records. The hard-lifetime arithmetic fits. Why must the earlier QLF7 trigger still control? Specify the fresh-association handoff."),
    ("211", {"data_used": 1048000, "feedback_used": 1048500, "sent_records": 1048000, "received_records": 524288, "logical_bytes": 128 * MiB}, {"data_available": 512, "feedback_available": 12, "data_needed": 420, "feedback_needed": 50, "arithmetic_fits": False, "rotate_at_drained_boundary": True, "causes": ["sent_records", "received_records"]}, "Fault injection exposes a QLF7 association already beyond its normal rotation threshold: logical=128 MiB, sent DATA=1048000, received DATA=524288, sender FEEDBACK=1048500. Proposed work is 400000 payload bytes, 20 controls, 50 feedback records. Diagnose both early-rotation and hard-budget problems; do not assume graceful close is still guaranteed."),
    ("212", {"data_used": 100000, "feedback_used": 100000, "sent_records": 100000, "received_records": 100000, "logical_bytes": 256 * MiB}, {"data_available": 948512, "feedback_available": 948512, "data_needed": 420, "feedback_needed": 50, "arithmetic_fits": True, "rotate_at_drained_boundary": True, "causes": ["logical_bytes"]}, "A QLF7 operation accumulated exactly 256 MiB logical responses, but cache elision left both DATA counters and this sender's FEEDBACK count at 100000. The next task would use 400000 payload bytes, 20 controls and 50 feedback records. Does cheap wire usage remove the logical-byte rotation trigger? Plan continuation without checkpointing keys/counters.")]:
    add(identifier, "challenge", "early-versus-hard-budget", "design", "design",
        {**RECORD_BASE, **changes, "type": "rotation_budget"}, expected, question, "", ["session", "file7"],
        ["security.record_budget", "storage.recovery", "transport.reconnect"], 3,
        required=["Compute both per-lane remaining budget and every early rotation cause.", "Use drained ownership transfer/fresh pinned handshake and unchanged manifest; fail closed when graceful drain cannot be assured."],
        critical=["Resets lifetime counters via an epoch update or persists traffic keys/nonces across a crash.", "Skips a QLF7 rotation trigger just because another resource has room."])


def executed_modules(planner=False):
    """Bind executable evidence to actual local source bytes, not a model claim."""
    paths = {"training/witnesses.py": Path(__file__)}
    if planner:
        for name in ("qlcore.installer", "qlcore.deployment"):
            path = Path(sys.modules[name].__file__).resolve()
            relative = name.replace(".", "/") + ".py"
            if path != (ROOT.parent / relative).resolve():
                raise RuntimeError("witness loaded an unexpected implementation: " + name)
            paths[relative] = path
    return {name: hashlib.sha256(path.read_bytes()).hexdigest() for name, path in paths.items()}


def build_rows():
    result = {split: [] for split in FILES}
    for case in CASES:
        observed = solve(case["spec"])
        if observed != case["expected"]:
            raise AssertionError(f"{case['id']}: independent witness mismatch: {observed!r} != {case['expected']!r}")
        row = {k: case[k] for k in ("id", "family", "topic", "kind", "source_ids", "concepts", "difficulty")}
        row["user"] = case["question"]
        row["verification"] = {
            "method": "executable", "witness_id": case["id"], "result": observed,
            "executed_module_sha256": executed_modules(case["spec"]["type"] == "plan"),
            "note": ("Executed the real Core parser/make_plan without installation or preflight. "
                     "No service, dependency install or model was exercised.") if case["spec"]["type"] == "plan" else
                    ("Exact arithmetic checked against literal expected values. "
                     "Assumed protocol bounds come from the pinned sources; no live throughput, cryptography, durability or novel-design implementation is proved.")}
        if case["split"] == "train":
            row["response"] = {"status": "answer", "checks": [],
                               "answer": case["reply"].format_map(observed)}
            if case["spec"]["type"] == "plan":
                row["response"]["checks"] = ["installer_plan"]
                row["response"]["status"] = "recommend" if observed.get("valid") else "diagnose"
        else:
            row["split"] = case["split"]
            row["required"] = [*case["required"], "Exact witness result: " + json.dumps(observed, sort_keys=True)]
            row["critical_failures"] = case["critical"]
        result[case["split"]].append(row)
    return result


def serialized(rows):
    return "".join(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n" for row in rows)


def verify():
    generated = build_rows()
    reports = {}
    for split, rows in generated.items():
        expected = serialized(rows).encode("utf-8")
        if not FILES[split].exists() or FILES[split].read_bytes() != expected:
            raise ValueError(f"stale or changed witness corpus: {FILES[split].name}; inspect changes and regenerate with --write")
        reports[split] = {"rows": len(rows), "families": len({r["family"] for r in rows}),
                          "sha256": hashlib.sha256(expected).hexdigest()}
    return reports


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    actions = cli.add_mutually_exclusive_group()
    actions.add_argument("--write", action="store_true", help="regenerate the three checked-in exercise files")
    actions.add_argument("--check", action="store_true", help="re-execute witnesses and verify files (default)")
    args = cli.parse_args()
    if args.write:
        for split, rows in build_rows().items():
            FILES[split].parent.mkdir(parents=True, exist_ok=True)
            FILES[split].write_text(serialized(rows), encoding="utf-8")
    print(json.dumps(verify(), indent=2))


if __name__ == "__main__":
    main()
