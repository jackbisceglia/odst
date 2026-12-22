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
