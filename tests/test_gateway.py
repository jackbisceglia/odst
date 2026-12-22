import http.client
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import unittest


ROOT = Path(__file__).resolve().parents[1]
CLI = [sys.executable, ROOT / "packages/cli/odst_cli.py"]


class GatewayTest(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.project = Path(work.name)
        agent = self.project / "opencode"
        script = Path(__file__).with_name("fake_opencode.py").read_text()
        agent.write_text(f"#!{sys.executable}\n{script}")
        agent.chmod(0o700)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            self.port = sock.getsockname()[1]
        self.env = {"PATH": work.name, "ODST_PORT": str(self.port), "ODST_TOKEN": "test"}
        gateway = subprocess.Popen([ROOT / "odst", self.project], env=self.env)
        self.addCleanup(gateway.wait, timeout=3)
        self.addCleanup(gateway.terminate)
        self.wait_for(lambda: self.get("/events/0") == [])

    def get(self, path):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=2)
        try:
            conn.request("GET", path, headers={"Authorization": "Bearer test"})
            response = conn.getresponse()
            self.assertEqual(response.status, 200)
            return json.loads(response.read())
        finally:
            conn.close()

    def wait_for(self, check):
        deadline = time.monotonic() + 4
        while time.monotonic() < deadline:
            try:
                if check():
                    return
            except ConnectionRefusedError:
                pass
            time.sleep(0.02)
        self.fail("Gateway did not reach the expected state within four seconds")

    def cli(self, *args, status=0):
        result = subprocess.run([*CLI, *args], env=self.env, capture_output=True, text=True, timeout=5)
        self.assertEqual(result.returncode, status, result.stderr)
        return result.stdout + result.stderr

    def reaped(self):
        pid = int((self.project / "agent.pid").read_text())
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        return False

    def test_handoff_after_a_large_tool_update(self):
        sender = subprocess.Popen([*CLI, "send", "handoff"], env=self.env, stdout=subprocess.DEVNULL)
        try:
            self.wait_for(lambda: len(self.get("/permissions")) == 2)
        finally:
            sender.terminate()
            sender.wait(timeout=2)
        self.assertIn("a.txt:1\n  - old\n  + new", self.cli("pending"))
        remaining = self.cli("answer", "2", "once")
        self.assertIn("answer 3 once", remaining)
        self.assertIn("make test", remaining)
        self.assertIn("409", self.cli("answer", "2", "once", status=1))
        self.cli("answer", "3", "once")
        replay = self.get("/events/3")
        self.assertEqual([e["change"]["PermissionAnswered"]["request"] for e in replay[:-1]], [2, 3])
        self.assertEqual(replay[-1]["change"], "TurnFinished")

    def test_disconnect_stops_the_child_before_reporting_failure(self):
        self.assertIn("Turn failed", self.cli("send", "corrupt", status=1))
        self.assertTrue(self.reaped())
        self.assertIn("503", self.cli("send", "again", status=1))
        self.assertEqual(len(self.get("/events/1")), 1)

    def test_final_message_survives_eof_and_the_child_is_reaped(self):
        self.cli("send", "exit")
        self.wait_for(self.reaped)
        self.assertEqual(self.get("/events/1"), [{"number": 2, "change": "TurnFinished"}])
