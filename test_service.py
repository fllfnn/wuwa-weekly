import io
import json
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from urllib.request import Request

from vision import model_response, read_decision, start_ollama
from weekly import Pause


class ServiceTests(unittest.TestCase):
    def test_model_timeout_uses_cpu_without_restarting_service(self):
        req = Request("http://127.0.0.1:11434/api/chat", data=b'{}')
        for failure in (TimeoutError(), URLError(TimeoutError())):
            reply = io.BytesIO(b'{"done":true,"message":{"content":"{}"}}')
            with self.subTest(failure=failure), patch("vision.cpu_models", set()), patch(
                    "vision.local.open", side_effect=[failure, reply]) as send, patch("vision.start_ollama") as launch:
                self.assertEqual(model_response(req, "demo"), {})
                self.assertEqual([c.kwargs["timeout"] for c in send.call_args_list], [45, 110])
                self.assertEqual(json.loads(send.call_args.args[0].data)["options"]["num_gpu"], 0)
                launch.assert_not_called()

    def test_already_ready_server_is_reused(self):
        with patch("vision.ollama_ready", return_value=True), patch("vision.subprocess.Popen") as launch:
            start_ollama()
            launch.assert_not_called()

    def test_slow_server_allowed_time_to_start(self):
        with patch("vision.ollama_ready", side_effect=[False, False, True]), patch(
                "vision.shutil.which", return_value="ollama"), patch("vision.subprocess.Popen") as launch, patch(
                "vision.time.monotonic", side_effect=[0, 1, 31]), patch("vision.time.sleep"):
            launch.return_value.poll.return_value = None
            start_ollama()
            launch.assert_called_once()

    def test_exited_server_reports_reason(self):
        from unittest.mock import Mock
        def fail(*args, **kwargs):
            kwargs["stderr"].write(b"Error: listen tcp: bind: address in use\n")
            return Mock(returncode=1, poll=lambda: 1)
        with patch("vision.ollama_ready", return_value=False), patch("vision.shutil.which", return_value="ollama"), patch(
                "vision.subprocess.Popen", side_effect=fail), patch("vision.time.sleep"):
            with self.assertRaisesRegex(Pause, "bind: address in use"):
                start_ollama()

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
