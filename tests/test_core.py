# SPDX-License-Identifier: CPAL-1.0
# The contents of this file are subject to the Common Public Attribution License
# Version 1.0; you may not use this file except in compliance with the License.
# Obtain a copy at https://opensource.org/license/CPAL-1.0. Software is
# distributed on an "AS IS" basis, WITHOUT WARRANTY OF ANY KIND.
# The Original Code is Quantum Leap Core. The Original Developer is the Initial
# Developer. The Initial Developer is Blaine Bouvier.
# Copyright (c) 2026 Blaine Bouvier. All Rights Reserved.
# Contributor: none designated in this notice.

import importlib.util
import json
import os
from pathlib import Path
import select
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from qlcore import __main__ as core


class CoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def test_private_state(self):
        private = core.private_dir(self.root / "new")
        self.assertEqual(private.stat().st_mode & 0o777, 0o700)
        private.chmod(0o755)
        with self.assertRaises(ValueError):
            core.private_dir(private)

    def test_selection_minimum_for_tie(self):
        rows = [{"requested_bytes": 64, "worst_received": 8},
                {"requested_bytes": 128, "worst_received": 10},
                {"requested_bytes": 256, "worst_received": 10}]
        self.assertEqual(core.choose(rows), rows[1])
        with self.assertRaises(ValueError):
            core.choose([])

    def test_atomic_profile_and_escape(self):
        core.json_write(self.root / "profile.json", {"value": "<script>"})
        self.assertEqual(core.read_json(self.root / "profile.json"), {"value": "<script>"})
        self.assertEqual((self.root / "profile.json").stat().st_mode & 0o777, 0o600)
        core.render(self.root, {"value": "<script>"})
        page = (self.root / "site/index.html").read_text()
        self.assertNotIn("<script>", page)
        self.assertIn("&lt;script&gt;", page)

    def test_probe_is_bounded(self):
        result = core.probe_buffer(core.CANDIDATES[0])
        self.assertLessEqual(result["received"], core.BURST)
        self.assertGreater(result["effective_bytes"], 0)

    def test_calibrate_then_apply(self):
        report = core.tune(self.root)
        self.assertIn(report["receive_buffer_request"], core.CANDIDATES)
        self.assertEqual(core.read_json(self.root / "profile.json"), report)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            self.assertGreater(core.socket_buffer(sock, self.root), 0)
            core.json_write(self.root / "profile.json", {"receive_buffer_request": 10**12})
            with self.assertRaises(ValueError):
                core.socket_buffer(sock, self.root)

    def test_failed_probe_retains_profile(self):
        core.json_write(self.root / "profile.json", {"old": True})
        with patch.object(core, "probe_buffer", side_effect=OSError("unavailable")):
            with self.assertRaises(ValueError):
                core.tune(self.root)
        self.assertEqual(core.read_json(self.root / "profile.json"), {"old": True})

    def test_systemd_quoting(self):
        self.assertEqual(core.systemd_arg("a b%$"), '"a b%%$$"')
        with self.assertRaises(ValueError):
            core.systemd_arg("bad\nline")


@unittest.skipUnless(sys.platform.startswith("linux") and os.geteuid() != 0
                     and importlib.util.find_spec("quantum_leap")
                     and importlib.util.find_spec("qcs"), "requires installed Linux runtimes and nonroot UID")
class IntegrationTests(unittest.TestCase):
    def test_real_hybrid_qcs_dashboard(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
            core.initialize(root, port)
            old = (root / "identities/server.key").read_bytes()
            core.initialize(root, port)
            self.assertEqual((root / "identities/server.key").read_bytes(), old)
            with self.assertRaises(ValueError):
                core.initialize(root, 49444 if port != 49444 else 49445)
            self.assertEqual(core.doctor(root)["suite"], 2)
            base = [sys.executable, "-m", "qlcore", "--state", name]
            with subprocess.Popen(base + ["serve"], stdout=subprocess.PIPE, stderr=subprocess.PIPE) as server:
                try:
                    ready, _, _ = select.select([server.stdout], [], [], 30)
                    self.assertTrue(ready, "server failed to signal ready")
                    greeting = json.loads(server.stdout.readline())
                    self.assertEqual(greeting["suite"], 2)
                    result = subprocess.run(base + ["fetch", "/"], capture_output=True, timeout=75)
                    self.assertEqual(result.returncode, 0, result.stderr.decode())
                    self.assertIn(b"Quantum Leap Core", result.stdout)
                    self.assertIn(b"suite 2", result.stdout)
                finally:
                    server.terminate()
                    try:
                        server.communicate(timeout=5)
                    except subprocess.TimeoutExpired:
                        server.kill()
                        server.communicate()
