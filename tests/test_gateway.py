import http.client
import json
import os
from pathlib import Path
import re
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest


ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "odst"
SERVER = ROOT / "odst-server"
ACTION_ID = r"[0-9a-f]{16}-[1-9][0-9]*"


def choices(text):
    return re.findall(rf"^  odst answer ({ACTION_ID}) once ", text, re.MULTILINE)


class GatewayCase(unittest.TestCase):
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

    def start_gateway(self):
        gateway = subprocess.Popen([SERVER, self.project], env=self.env)
        self.addCleanup(gateway.wait, timeout=3)
        self.addCleanup(gateway.terminate)
        self.wait_for(lambda: self.get("/events/0") == [])

    def request(self, path, data=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=2)
        try:
            headers = {"Authorization": "Bearer test", "Content-Type": "application/json"}
            if data is None:
                conn.request("GET", path, headers=headers)
            else:
                conn.request("POST", path, json.dumps(data), headers)
            response = conn.getresponse()
            body = response.read()
            self.assertEqual(response.status, 200 if data is None else 202, body[:256])
            return json.loads(body)
        finally:
            conn.close()

    def get(self, path):
        return self.request(path)

    def wait_for(self, check, timeout=5):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                if check():
                    return
            except ConnectionRefusedError:
                pass
            time.sleep(0.02)
        self.fail(f"Gateway did not reach the expected state within {timeout} seconds")

    def cli(self, *args, status=0):
        result = subprocess.run([CLI, *args], env=self.env, capture_output=True, text=True, timeout=8)
        self.assertEqual(result.returncode, status, result.stderr)
        return result.stdout + result.stderr

    def reaped(self):
        pid = int((self.project / "agent.pid").read_text())
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        return False


class LocalSessionTest(GatewayCase):
    def setUp(self):
        super().setUp()
        del self.env["ODST_TOKEN"]
        self.env["XDG_RUNTIME_DIR"] = str(self.project)
        self.session = self.project / "odst" / f"{self.port}.token"
        self.transcript = self.project / "transcript"

    def launch(self, cwd=None):
        with self.transcript.open("w") as log:
            process = subprocess.Popen([CLI, "start"], cwd=cwd or self.project, env=self.env,
                                       stdout=log, stderr=subprocess.STDOUT)
        self.addCleanup(process.wait, timeout=4)
        self.addCleanup(process.terminate)
        self.wait_for(lambda: process.poll() is not None or "Ctrl-C to stop" in self.transcript.read_text())
        self.assertIsNone(process.poll(), self.transcript.read_text())
        return process

    def handoff(self):
        started = self.cli("ask", "handoff")
        self.assertRegex(started, rf"^Started turn {ACTION_ID}\.\n$")
        turn = started.split()[-1].removesuffix(".")
        self.wait_for(lambda: len(choices(self.transcript.read_text())) == 2)
        pending = choices(self.cli("pending"))
        self.assertEqual(pending, choices(self.transcript.read_text()))
        self.assertEqual(len({turn, *pending}), 3)
        self.assertEqual(self.cli("status"), f"Running turn {turn}\n")
        return turn, pending

    def test_two_panes_without_environment_setup(self):
        owner = self.launch()
        self.assertEqual(self.session.parent.stat().st_mode & 0o777, 0o700)
        self.assertEqual(self.session.stat().st_mode & 0o777, 0o600)
        token = self.session.read_text()
        self.assertRegex(token, r"^[0-9a-f]{64}$")
        _, (edit, shell) = self.handoff()
        self.assertIn("make test", self.cli("pending"))
        self.assertIn("already running", self.cli("start", status=1))
        self.cli("answer", edit, "once")
        self.cli("answer", shell, "once")
        self.assertEqual(self.cli("send", "echo"), "echo\n")
        self.wait_for(lambda: f"#{shell} answered once" in self.transcript.read_text())
        owner.send_signal(signal.SIGINT)
        self.assertEqual(owner.wait(timeout=4), 0)
        self.assertTrue(self.reaped())
        self.assertFalse(self.session.exists())
        self.assertNotIn(token, self.transcript.read_text())
        self.assertIn("odst start", self.cli("status", status=1))

    def test_old_commands_cannot_approve_or_cancel_another_project_on_the_same_port(self):
        first = self.launch()
        old_turn, old_requests = self.handoff()
        first.terminate()
        self.assertEqual(first.wait(timeout=4), 0)

        other = self.project / "another-project"
        other.mkdir()
        self.launch(other)
        turn, requests = self.handoff()
        self.assertNotEqual(old_turn, turn)
        self.assertTrue(set(old_requests).isdisjoint(requests))
        self.assertIn("409", self.cli("answer", old_requests[0], "once", status=1))
        self.assertIn("409", self.cli("cancel", old_turn, status=1))
        self.assertIn("odst pending", self.cli("answer", "2", "once", status=1))
        self.assertIn("odst status", self.cli("cancel", "1", status=1))
        self.assertEqual(choices(self.cli("pending")), requests)
        self.assertEqual(self.cli("status"), f"Running turn {turn}\n")
        self.assertIn("Turn cancelled", self.cli("cancel", turn))

    def test_explicit_gateway_never_uses_local_credentials(self):
        self.launch()
        self.env["ODST_URL"] = f"http://127.0.0.1:{self.port}"
        self.assertIn("ODST_TOKEN", self.cli("ask", "echo", status=1))
        self.assertIn("ODST_URL", self.cli("start", status=1))
        self.env["ODST_TOKEN"] = "wrong"
        self.assertIn("401", self.cli("status", status=1))

    def test_lost_launcher_stops_server_and_invalidates_discovery(self):
        owner = self.launch()
        self.assertIn("Started turn", self.cli("ask", "handoff"))
        token = self.session.read_text()
        owner.kill()
        owner.wait(timeout=3)
        self.wait_for(self.reaped)
        self.assertIn("odst start", self.cli("status", status=1))
        self.launch()
        self.assertNotEqual(self.session.read_text(), token)
        self.assertRegex(self.cli("ask", "echo"), rf"Started turn {ACTION_ID}\.")

    def test_failed_start_does_not_leave_a_token(self):
        self.env["PATH"] = str(self.project / "missing")
        self.assertIn("Cannot start opencode", self.cli("start", status=1))
        self.assertFalse(self.session.exists())

    def test_session_file_never_follows_symlinks(self):
        self.session.parent.mkdir(mode=0o700)
        other = self.project / "other"
        other.write_text("leave alone")
        self.session.symlink_to(other)
        self.cli("start", status=1)
        self.assertIn("odst start", self.cli("status", status=1))
        self.assertEqual(other.read_text(), "leave alone")


class StartupTest(GatewayCase):
    def test_startup_timeout_reaps_the_agent_and_explains_the_failure(self):
        self.env["ODST_TEST_HANG"] = "1"
        self.start_gateway()
        self.assertIn("Starting", self.cli("status"))
        self.wait_for(lambda: "Offline" in self.get("/status"), timeout=19)
        self.assertTrue(self.reaped())
        self.assertIn("startup timed out", self.cli("watch", status=1))

    def test_invalid_server_configuration(self):
        for env, project, message in (
            ({"ODST_TOKEN": "bad token"}, self.project, "ODST_TOKEN"),
            ({"ODST_TOKEN": "é"}, self.project, "ODST_TOKEN"),
            ({"ODST_PORT": "0"}, self.project, "ODST_PORT"),
            ({}, self.project / "absent", "project directory"),
            ({}, self.project / "opencode", "project directory"),
            ({"PATH": str(self.project / "absent")}, self.project, "Cannot start opencode"),
        ):
            with self.subTest(message=message):
                result = subprocess.run([SERVER, project], env={**self.env, **env},
                                        capture_output=True, text=True, timeout=2)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(message, result.stderr)


class GatewayTest(GatewayCase):
    def setUp(self):
        super().setUp()
        self.start_gateway()
        self.wait_for(lambda: self.get("/status") == "Idle")

    def pending_ids(self):
        return [e["change"]["PermissionRequested"]["request"] for e in self.get("/permissions")]

    def test_tool_activity_is_replayable_and_does_not_pollute_piped_answers(self):
        sent = subprocess.run([CLI, "send", "tools"], env=self.env, capture_output=True, text=True, timeout=8)
        self.assertEqual(sent.returncode, 0, sent.stderr)
        self.assertEqual(sent.stdout, "**One failure**.\n")
        self.assertIn("✓ read", sent.stderr)
        self.assertIn("× shell", sent.stderr)
        self.wait_for(self.reaped)
        events = self.get("/events/0")
        self.assertNotIn("private", json.dumps(events))
        calls = [e["change"]["ToolCall"]["call"] for e in events if "ToolCall" in e["change"]]
        self.assertEqual([c["status"] for c in calls], ["Pending", "Running", "Completed", "Running", "Failed"])
        replay = self.cli("watch", status=1)
        for output in (sent.stderr, replay):
            self.assertNotIn("\x1b", output)
            self.assertEqual(output.count("README.md"), 1)
            self.assertEqual(output.count("make test"), 1)
        self.assertIn("**One failure**.", replay)
        self.assertIn("make test", self.cli("watch", "--after", str(events[4]["number"]), status=1))

    def test_handoff_after_a_large_tool_update(self):
        sender = subprocess.Popen([CLI, "send", "handoff"], env=self.env, stdout=subprocess.DEVNULL)
        try:
            self.wait_for(lambda: len(self.get("/permissions")) == 2)
        finally:
            sender.send_signal(signal.SIGINT)
            self.assertIn(sender.wait(timeout=2), (-signal.SIGINT, 130))
        self.assertIn("a.txt:1\n  - old\n  + new", self.cli("pending"))
        edit, shell = self.pending_ids()
        remaining = self.cli("answer", edit, "once")
        self.assertIn(f"answer {shell} once", remaining)
        self.assertIn("make test", remaining)
        self.assertIn("409", self.cli("answer", edit, "once", status=1))
        self.cli("answer", shell, "once")
        replay = self.get("/events/3")
        self.assertEqual([e["change"]["PermissionAnswered"]["request"] for e in replay[:-1]], [edit, shell])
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

    def test_truncated_output_keeps_the_previous_complete_message(self):
        output = self.cli("send", "truncated", status=1)
        self.assertIn("saved", output)
        self.assertIn("Incomplete JSON frame", output)

    def test_permission_targets_and_omissions_in_live_and_pending_views(self):
        output = self.project / "live"
        with output.open("w") as log, subprocess.Popen(
            [CLI, "send", "previews"], env=self.env, stdout=log, stderr=subprocess.PIPE, text=True
        ) as sender:
            try:
                self.wait_for(lambda: len(choices(output.read_text())) == 6)
                pending = self.cli("pending")
                requests = self.pending_ids()
                self.assertEqual(choices(pending), requests)
                self.assertEqual(choices(output.read_text()), requests)
                self.assertRegex(self.cli("status"), rf"Running turn {ACTION_ID}")
                self.assertIn("409", self.cli("cancel", requests[0], status=1))
                self.assertIn("Turn cancelled", self.cli("cancel"))
                _, error = sender.communicate(timeout=3)
            finally:
                if sender.poll() is None:
                    sender.kill()
            self.assertEqual(sender.returncode, 130, error)
        for text in (pending, output.read_text()):
            for detail in ("tools.demo.describe()", "explore", "Find modules", "List src files",
                           "path = README.md", "pattern = Engine.Live", "background = true", "timeout = 5",
                           "table = users", "id = 7", "Input values omitted  env", "Input values omitted  credentials"):
                self.assertIn(detail, text)
            self.assertNotIn("No operation details", text)
            self.assertNotIn("secret", text)
        self.assertEqual(self.get("/permissions"), [])
        events = self.get("/events/0")
        self.assertNotIn("secret", json.dumps(events))
        self.assertEqual(events[-1]["change"], "TurnCancelled")
        self.assertEqual(self.get("/status"), "Idle")
        self.assertIn("409", self.cli("answer", requests[0], "once", status=1))
        self.assertEqual(self.cli("send", "echo"), "echo\n")

    def test_withdrawal_is_replayed_and_cannot_be_answered(self):
        output = self.cli("send", "withdraw")
        request = self.get("/events/1")[0]["change"]["PermissionRequested"]["request"]
        self.assertIn(f"#{request} withdrawn", output)
        self.assertEqual(self.get("/permissions"), [])
        self.assertIn("409", self.cli("answer", request, "once", status=1))
        self.assertEqual(self.get("/events/2")[0]["change"], {"PermissionWithdrawn": {"request": request}})

    def test_broken_pipe_has_an_actionable_error(self):
        self.request("/turns", {"prompt": "closed-input"})
        self.wait_for(lambda: self.get("/permissions"))
        self.assertIn("Agent closed its input", self.cli("answer", self.pending_ids()[0], "once", status=1))
        self.assertTrue(self.reaped())

    def test_valid_prefix_survives_a_malformed_frame_and_watch_reports_offline(self):
        self.assertEqual(self.cli("send", "buffered"), "saved\n")
        self.wait_for(self.reaped)
        replay = self.cli("watch", status=1)
        self.assertIn("saved", replay)
        self.assertIn("Agent offline. Invalid JSON frame", replay)
        self.assertIn("Invalid JSON frame", self.cli("pending", status=1))
        self.assertIn("Invalid JSON frame", self.cli("status", status=1))

    def test_agent_exit_is_seen_even_if_a_helper_holds_stdout_open(self):
        output = self.cli("send", "helper", status=1)
        self.assertIn("before exit", output)
        self.assertIn("Agent disconnected", output)
        self.assertTrue(self.reaped())
        time.sleep(1)
        self.assertFalse((self.project / "helper-survived").exists())

    def test_large_permission_keeps_only_the_change(self):
        self.request("/turns", {"prompt": "large-edit"})
        self.wait_for(lambda: self.get("/permissions"))
        self.assertIn("big.txt:2\n  - old\n  + new", self.cli("pending"))
        self.assertLess(len(json.dumps(self.get("/events/0"))), 1024)
        self.cli("answer", self.pending_ids()[0], "once")

    def test_oversize_restarts_without_retrying_the_task(self):
        output = self.cli("send", "oversize", "--result", "stay brief", status=1)
        self.assertIn("exceeded 16 MiB", output)
        self.assertIn("fresh OpenCode session", output)
        self.wait_for(lambda: self.get("/status") == "Idle")
        events = self.get("/events/0")
        self.assertEqual(len(events), 3)
        self.assertIn("AgentRestarted", events[-1]["change"])
        self.assertIn("stay brief\n\necho", self.cli("send", "echo"))
        self.assertEqual(self.cli("send", "echo"), "echo\n")

    def test_unresponsive_agent_is_stopped_after_cancel(self):
        turn = self.request("/turns", {"prompt": "stuck"})
        self.assertEqual(turn, self.get("/status")["Running"]["turn"])
        self.assertEqual(turn["cursor"], 1)
        self.assertIn("did not acknowledge", self.cli("cancel", turn["id"], status=1))
        self.wait_for(lambda: self.get("/status") == "Idle")
        self.assertIn("409", self.cli("cancel", turn["id"], status=1))
        self.assertIn("reply when finished", self.cli("send", "echo"))
