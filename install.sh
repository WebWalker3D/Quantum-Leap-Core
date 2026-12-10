#!/usr/bin/env bash
# SPDX-License-Identifier: CPAL-1.0
# The contents of this file are subject to the Common Public Attribution License
# Version 1.0; you may not use this file except in compliance with the License.
# Obtain a copy at https://opensource.org/license/CPAL-1.0. Software is
# distributed on an "AS IS" basis, WITHOUT WARRANTY OF ANY KIND.
# The Original Code is Quantum Leap Core. The Original Developer is the Initial
# Developer. The Initial Developer is Blaine Bouvier.
# Copyright (c) 2026 Blaine Bouvier. All Rights Reserved.
# Contributor: none designated in this notice.
set -euo pipefail
umask 077
if [[ "$(uname -s)" != Linux || "$(id -u)" == 0 ]]; then
  echo "Run as an ordinary user on Linux (no sudo)." >&2
  exit 1
fi
enable=0
if [[ $# -eq 1 && "$1" == --enable-services ]]; then
  enable=1
elif [[ $# -ne 0 ]]; then
  echo "Usage: bash install.sh [--enable-services]" >&2
  exit 2
fi
source_dir="$(cd -- "$(dirname -- "$0")" && pwd -P)"
prefix="$(python3 -c 'import os,pathlib; print(pathlib.Path(os.environ.get("XDG_DATA_HOME") or pathlib.Path.home()/".local/share")/"quantum-leap-core/runtime")')"
if [[ -e "$prefix" || -L "$prefix" ]]; then
  echo "Runtime already exists at $prefix; refusing to overwrite it." >&2
  exit 1
fi
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3,11) else "Python 3.11+ required")'
command -v git >/dev/null
mkdir -p -- "$(dirname -- "$prefix")"
mkdir -m 700 -- "$prefix"
python3 -m venv "$prefix"
"$prefix/bin/python" -m pip install --disable-pip-version-check -r "$source_dir/requirements-runtime.txt" "$source_dir"
"$prefix/bin/qlcore" init
"$prefix/bin/qlcore" doctor
if (( enable )); then
  "$prefix/bin/qlcore" services --enable
fi
printf '\nInstalled into %s\nActivate with:\n  source %q/bin/activate\n' "$prefix" "$prefix"
printf 'Run qlcore serve and qlcore agent in separate terminals if services were not enabled.\n'
