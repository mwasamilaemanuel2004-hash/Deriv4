import unittest

import support  # noqa: F401  (must be imported before app modules)

from app.security.redaction import REDACTED, redact


class RedactionTests(unittest.TestCase):
    def test_labelled_credentials_are_removed(self) -> None:
        cleaned = redact("token=abc123 rejected")
        self.assertNotIn("abc123", cleaned)
        self.assertIn(REDACTED, cleaned)

    def test_bearer_tokens_are_removed(self) -> None:
        cleaned = redact("Authorization: Bearer eyJhbGciOi.payload.sig")
        self.assertNotIn("eyJhbGciOi", cleaned)

    def test_passwords_and_api_keys_are_removed(self) -> None:
        for probe in ("password: hunter2", "api_key=sk_live_1234", "secret = topsecret"):
            cleaned = redact(probe)
            self.assertNotIn(probe.split()[-1].lstrip("=: "), cleaned)

    def test_long_tokens_are_removed(self) -> None:
        token = "a" * 40
        self.assertNotIn(token, redact(f"unexpected value {token}"))

    def test_ordinary_messages_are_untouched(self) -> None:
        message = "Market R_100 closed; retry in 30s"
        self.assertEqual(redact(message), message)

    def test_empty_message_is_returned_unchanged(self) -> None:
        self.assertEqual(redact(""), "")


if __name__ == "__main__":
    unittest.main()
