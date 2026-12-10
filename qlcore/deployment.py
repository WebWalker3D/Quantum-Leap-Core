# SPDX-License-Identifier: CPAL-1.0
# The contents of this file are subject to the Common Public Attribution License
# Version 1.0; you may not use this file except in compliance with the License.
# Obtain a copy at https://opensource.org/license/CPAL-1.0. Software is
# distributed on an "AS IS" basis, WITHOUT WARRANTY OF ANY KIND.
# The Original Code is Quantum Leap Core. The Original Developer is the Initial
# Developer. The Initial Developer is Blaine Bouvier.
# Copyright (c) 2026 Blaine Bouvier. All Rights Reserved.
# Contributor: none designated in this notice.

"""Installed deployment settings, with backwards-compatible source defaults."""
import json
import os
from pathlib import Path
import sys
import re


def deployment():
    path = Path(sys.prefix) / "qlcore-install.json"
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("schema") != 1:
        raise ValueError("unsupported installation manifest")
    return data


def components():
    return set(deployment().get("components", ["tools", "qcs", "agent"]))


def require(name):
    if name not in components():
        raise ValueError(f"{name} is not selected in this installation")


def state_default():
    return Path(deployment().get("state_dir") or os.environ.get("QLCORE_STATE") or
                Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "quantum-leap-core")


def agent_interval():
    return int(deployment().get("agent_interval", 900))


def service_prefix():
    return deployment().get("service_prefix", "qlcore")


def valid_prefix(value):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,47}", value):
        raise ValueError("service prefix must be 1–48 letters, digits, underscores or hyphens")
    return value
