import io
import json
import unittest
from unittest.mock import Mock, patch

import odst_cli


def response(status, body, retry=""):
    result = Mock(status=status)
    result.read.return_value = body.encode()
    result.getheader.return_value = retry
    return result


@patch.dict("os.environ", {"ODST_TOKEN": "test"}, clear=True)
class ClientTest(unittest.TestCase):
    @patch("odst_cli.request")
    def test_answer_does_not_follow_a_newer_turn(self, request):
        later = {"number": 6, "change": {"PermissionRequested": {"permission": {}}}}
        request.side_effect = [3, [later], [
            {"number": 4, "change": {"TurnFailed": {"reason": "original error"}}},
            {"number": 5, "change": {"TurnStarted": {"prompt": "new turn"}}},
            later,
        ]]
        with patch("sys.argv", ["odst-cli", "answer", "2", "once"]), patch("sys.stderr", new_callable=io.StringIO) as err:
            with self.assertRaises(SystemExit) as exit:
                odst_cli.main()
        self.assertEqual(exit.exception.code, 1)
        self.assertIn("original error", err.getvalue())
        request.assert_called_with("/events/3")

    def test_commands_and_file_endings_are_unambiguous(self):
        self.assertEqual(odst_cli.label("a\nb"), r"a\nb")
        self.assertEqual(odst_cli.label(r"a\nb"), r"a\\nb")
        self.assertEqual(odst_cli.label("\r\x1b\u202e"), r"\r\x1b\u202e")
        edit = {"path": "file", "line": 2, "before": "same\n", "after": "same"}
        with patch("sys.stdout", new_callable=io.StringIO) as output:
            odst_cli.show_edit(edit)
        self.assertEqual(output.getvalue(), "  file:2\n  - same\n  + same\n    \\ No newline at end of file\n")

    def test_generic_approval_warns_when_details_are_missing(self):
        with patch("sys.stdout", new_callable=io.StringIO) as output:
            odst_cli.show_permission(2, {"action": "other", "title": "execute", "options": []}, True)
        self.assertIn("No operation details", output.getvalue())

    @patch("odst_cli.request")
    def test_answer_shows_the_other_open_request_even_before_its_cursor(self, request):
        permission = {
            "action": "execute", "title": "Build", "cwd": "/work", "command": "make test",
            "options": [{"id": "yes", "name": "Allow", "kind": "allow_once"}],
        }
        remaining = {"number": 3, "change": {"PermissionRequested": {"permission": permission}}}
        request.side_effect = [4, [remaining]]
        args = ["odst-cli", "answer", "2", "once"]
        with patch("sys.argv", args), patch("sys.stdout", new_callable=io.StringIO) as output:
            odst_cli.main()
        self.assertIn("answer 3 yes", output.getvalue())
        self.assertIn("make test", output.getvalue())
        self.assertIn("/work", output.getvalue())
        request.assert_called_with("/permissions")

    @patch("odst_cli.request")
    def test_replay_does_not_offer_closed_requests(self, request):
        permission = {"action": "read", "title": "README", "options": [{"name": "Yes", "id": "yes"}]}
        request.side_effect = [[
            {"number": 2, "change": {"PermissionRequested": {"permission": permission}}},
            {"number": 3, "change": {"PermissionAnswered": {"request": 2, "option": "yes"}}},
            {"number": 4, "change": "TurnFinished"},
        ], []]
        with patch("sys.stdout", new_callable=io.StringIO) as output:
            odst_cli.follow(1)
        self.assertIn("README (closed)", output.getvalue())
        self.assertIn("#2 answered yes", output.getvalue())
        self.assertNotIn("answer 2 yes", output.getvalue())

    def test_untrusted_preview_labels_and_truncation_are_visible(self):
        permission = {
            "action": "edit", "title": "Change\n  answer 5 fake", "truncated": True,
            "edits": [{"path": "a", "line": 14, "before": "old\n", "after": "new\x1b\n"}],
            "options": [{"id": "yes", "name": "Yes", "kind": "allow_always"}],
        }
        with patch("sys.stdout", new_callable=io.StringIO) as output:
            odst_cli.show_permission(5, permission, True)
        text = output.getvalue()
        self.assertIn("a:14\n  - old\n  + new", text)
        self.assertIn("Preview truncated", text)
        self.assertIn("always", text)
        self.assertNotIn("\x1b", text)
        self.assertNotIn("\n  answer 5 fake", text)

    @patch("odst_cli.time.sleep")
    @patch("http.client.HTTPConnection")
    def test_send_retries_startup_then_follows_the_accepted_event(self, connection, sleep):
        conn = connection.return_value
        events = [
            {"number": 5, "change": {"Text": {"text": "done"}}},
            {"number": 6, "change": "TurnFinished"},
        ]
        conn.getresponse.side_effect = [
            response(503, "please wait", retry="1"),
            response(202, "4"),
            response(200, json.dumps(events)),
        ]
        args = ["odst-cli", "send", "hi", "--result", "brief"]
        with patch("sys.argv", args), patch("sys.stdout", new_callable=io.StringIO) as output:
            odst_cli.main()
        self.assertEqual(output.getvalue(), "done\n")
        sleep.assert_called_once_with(1)
        first, retry, replay = conn.request.call_args_list
        self.assertEqual(first, retry)
        self.assertEqual(first.args[:2], ("POST", "/turns"))
        self.assertEqual(json.loads(first.args[2]), {"prompt": "hi", "outputPrompt": "brief"})
        self.assertEqual(first.args[3]["Authorization"], "Bearer test")
        self.assertEqual(replay.args[:2], ("GET", "/events/4"))

    @patch("http.client.HTTPConnection")
    def test_no_retry_when_engine_is_offline(self, connection):
        conn = connection.return_value
        conn.getresponse.return_value = response(503, "agent exited")
        with self.assertRaisesRegex(SystemExit, "HTTP 503 agent exited"):
            odst_cli.request("/permissions/2", {"option": "once"})
        conn.request.assert_called_once()

    def test_invalid_configuration_fails_before_connecting(self):
        for key, values in (
            ("ODST_URL", ["https://", "http://remote", "https://user:pw@host", "https://host:abc", "https://a..b",
                          "https://host:", "https://host:0", "https://host:65536", "https://[::",
                          "https://host/odst", "https://host?q", "https://host#frag", "https://host\n"]),
            ("ODST_PORT", ["", "abc", "0", "65536", "-5"]),
            ("ODST_TOKEN", ["", "space here", "line\nbreak", "é", "tab\t"]),
        ):
            for value in values:
                with self.subTest(key=key, value=value), patch.dict("os.environ", {key: value}):
                    with self.assertRaisesRegex(SystemExit, key):
                        odst_cli.request("/status")

    def test_https_and_loopback_origins_ignore_the_default_port(self):
        for origin in ("http://localhost:8080", "http://[::1]:8080/", "https://private.example/"):
            with patch.dict("os.environ", {"ODST_URL": origin, "ODST_PORT": "invalid"}):
                self.assertEqual(odst_cli.gateway_url().geturl(), origin)

    @patch("http.client.HTTPConnection")
    def test_invalid_gateway_response_is_an_actionable_error(self, connection):
        conn = connection.return_value
        conn.getresponse.return_value = response(200, "<html>not a gateway</html>")
        with self.assertRaisesRegex(SystemExit, "ODST_URL"):
            odst_cli.request("/status")

    @patch("http.client.HTTPConnection")
    def test_cancel_and_answer_do_not_retry_a_gateway_restart(self, connection):
        conn = connection.return_value
        conn.getresponse.return_value = response(503, "Starting agent", retry="1")
        for path in ("/turns/1/cancel", "/permissions/2"):
            with self.assertRaisesRegex(SystemExit, "503"):
                odst_cli.request(path, {})
        self.assertEqual(conn.request.call_count, 2)

    @patch("odst_cli.request")
    def test_cancel_does_not_claim_a_completed_turn_was_cancelled(self, request):
        request.side_effect = [{"Running": {"turn": 4}}, 5, [{"number": 6, "change": "TurnFinished"}]]
        with patch("sys.argv", ["odst-cli", "cancel"]), patch("sys.stdout", new_callable=io.StringIO):
            with self.assertRaisesRegex(SystemExit, "finished before cancellation"):
                odst_cli.main()
        self.assertEqual(request.call_args_list[1].args, ("/turns/4/cancel", {}))

    def test_diff_uses_lf_and_does_not_mark_clipped_text_as_eof(self):
        edit = {"path": "a", "line": 3, "before": "a\rb\u2028c\n", "after": "abc", "afterClipped": True}
        with patch("sys.stdout", new_callable=io.StringIO) as output:
            odst_cli.show_edit(edit)
        self.assertEqual(output.getvalue(), "  a:3\n  - a\\rb\\u2028c\n  + abc\n")
