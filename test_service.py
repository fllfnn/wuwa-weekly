import io
import json
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from urllib.request import Request

from vision import model_response, read_decision
from weekly import Pause


class ServiceTests(unittest.TestCase):
    def test_unfinished_reply_retries_same_frame_on_cpu_and_reuses_it(self):
        req = Request("http://127.0.0.1:11434/api/chat",
                      data=b'{"model":"demo","messages":[{"images":["test"]}],"stream":false}')
        empty = b'{"model":"","message":{"content":""},"done":false}'
        valid = b'{"done":true,"message":{"content":"{\\"screen\\":\\"weekly\\"}"}}'
        with patch("vision.cpu_models", set()), patch("vision.local.open", side_effect=[
                io.BytesIO(empty), io.BytesIO(valid), io.BytesIO(valid)]) as send:
            for _ in range(2):
                self.assertEqual(model_response(req, "demo"), {"screen": "weekly"})
            self.assertEqual(send.call_count, 3)
            for call in send.call_args_list[1:]:
                body = json.loads(call.args[0].data)
                self.assertEqual(body["options"]["num_gpu"], 0)
                self.assertEqual(body["messages"], json.loads(req.data)["messages"])

    def test_two_invalid_replies_pause(self):
        req = Request("http://127.0.0.1:11434/api/chat", data=b'{}')
        for raw in (b"", b'{"message":{"content":""}}', b'{"message":{"content":"{"}}'):
            with self.subTest(raw=raw), patch("vision.cpu_models", set()), patch(
                    "vision.local.open", side_effect=[io.BytesIO(raw), io.BytesIO(raw)]) as send:
                with self.assertRaisesRegex(Pause, "CPU"):
                    model_response(req, "demo")
                self.assertEqual(send.call_count, 2)

    def test_complete_fenced_decision(self):
        packet = {"done": True, "message": {"content": '```json\n{"screen":"weekly"}\n```'}}
        self.assertEqual(read_decision(io.BytesIO(json.dumps(packet).encode())), {"screen": "weekly"})

    def test_connection_refused_starts_and_retries(self):
        refused = URLError(ConnectionRefusedError("refused"))
        reply = io.BytesIO(b'{"message":{"content":"{}"}}')
        with patch("vision.local.open", side_effect=[refused, reply]) as send, patch("vision.start_ollama") as start:
            self.assertEqual(model_response("test", "demo"), {})
            start.assert_called_once()
            self.assertEqual(send.call_count, 2)

    def test_missing_model_does_not_start_another_server(self):
        missing = HTTPError("test", 404, "not found", None, None)
        with patch("vision.local.open", side_effect=missing), patch("vision.start_ollama") as start:
            with self.assertRaisesRegex(Pause, "ollama pull demo"):
                model_response("test", "demo")
            start.assert_not_called()
