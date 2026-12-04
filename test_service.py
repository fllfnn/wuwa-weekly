import io
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from vision import model_response
from weekly import Pause


class ServiceTests(unittest.TestCase):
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
