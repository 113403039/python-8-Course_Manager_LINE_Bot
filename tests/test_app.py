import base64
import hashlib
import hmac
import json
import unittest
from unittest.mock import patch

import app as line_app


class TestLineWebhook(unittest.TestCase):
    def setUp(self):
        self.client = line_app.app.test_client()
        self.secret = "local-webhook-test-secret"

    def signature_for(self, body):
        digest = hmac.new(
            self.secret.encode("utf-8"),
            body,
            hashlib.sha256,
        ).digest()
        return base64.b64encode(digest).decode("utf-8")

    def test_callback_accepts_signed_text_event_and_queues_message(self):
        body = json.dumps(
            {
                "events": [
                    {
                        "message": {"type": "text", "text": "成績查詢"},
                        "source": {"userId": "LOCAL_TEST_USER"},
                        "replyToken": "local-test-reply-token",
                    }
                ]
            }
        ).encode("utf-8")

        with (
            patch.object(line_app, "LINE_CHANNEL_SECRET", self.secret),
            patch.object(line_app.MESSAGE_QUEUE, "put") as queue_put,
        ):
            response = self.client.post(
                "/callback",
                data=body,
                headers={"X-Line-Signature": self.signature_for(body)},
            )

        self.assertEqual(response.status_code, 200)
        queue_put.assert_called_once_with(
            ("LOCAL_TEST_USER", "local-test-reply-token", "成績查詢")
        )

    def test_text_reaches_background_reply(self):
        body = json.dumps({"events": [{
            "message": {"type": "text", "text": "說明"},
            "source": {"userId": "test-user"},
            "replyToken": "test-reply",
        }]}).encode()
        import threading
        replied = threading.Event()
        with (
            patch.object(line_app, "LINE_CHANNEL_SECRET", self.secret),
            patch.object(line_app.commands, "handle_text", return_value="help"),
            patch.object(line_app, "reply_message", side_effect=lambda *_: replied.set()) as reply,
        ):
            response = self.client.post("/callback", data=body, headers={
                "X-Line-Signature": self.signature_for(body)
            })
            self.assertEqual(response.status_code, 200)
            self.assertTrue(replied.wait(3))
            reply.assert_called_once_with("test-reply", "help")

    def test_callback_rejects_invalid_signature(self):
        with (
            patch.object(line_app, "LINE_CHANNEL_SECRET", self.secret),
            patch.object(line_app.MESSAGE_QUEUE, "put") as queue_put,
        ):
            response = self.client.post(
                "/callback",
                data=b'{"events":[]}',
                headers={"X-Line-Signature": "invalid-signature"},
            )

        self.assertEqual(response.status_code, 401)
        queue_put.assert_not_called()

    def test_callback_rejects_invalid_json_with_valid_signature(self):
        body = b"not-json"
        with patch.object(line_app, "LINE_CHANNEL_SECRET", self.secret):
            response = self.client.post(
                "/callback",
                data=body,
                headers={"X-Line-Signature": self.signature_for(body)},
            )

        self.assertEqual(response.status_code, 400)


if __name__ == "__main__":
    unittest.main()
