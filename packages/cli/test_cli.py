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
