"""Unit tests for the Telegram bot modules moved into oan_campaigns.bot."""

from __future__ import annotations

import unittest
from unittest import mock

from oan_campaigns.bot import conversation, crypto, texts


class TestBotPure(unittest.TestCase):
	def test_minimal_update_keeps_private_message_and_drops_groups(self):
		self.assertIsNone(conversation.minimal_update({"update_id": 1}))
		self.assertIsNone(
			conversation.minimal_update(
				{
					"update_id": 2,
					"message": {"chat": {"id": -100, "type": "group"}, "from": {"id": 5}, "text": "hi"},
				}
			)
		)
		self.assertIsNone(
			conversation.minimal_update(
				{
					"update_id": 3,
					"message": {
						"chat": {"id": 10, "type": "private"},
						"from": {"id": 5, "is_bot": True},
						"text": "hi",
					},
				}
			)
		)
		uid, fields = conversation.minimal_update(
			{
				"update_id": 4,
				"message": {
					"chat": {"id": 10, "type": "private"},
					"from": {"id": 5, "first_name": "Abebe"},
					"text": "/start",
					"contact": {"user_id": 5, "phone_number": "+251911223344", "first_name": "Abebe"},
				},
			}
		)
		self.assertEqual(uid, 4)
		self.assertEqual(fields["chat_id"], 10)
		self.assertEqual(fields["from_id"], 5)
		self.assertEqual(fields["text"], "/start")
		self.assertEqual(fields["contact"], {"user_id": 5, "phone_number": "+251911223344"})

	def test_crypto_helpers(self):
		self.assertEqual(crypto.masked_last_two("+251911223344"), "••44")
		self.assertTrue(crypto.same_secret("abc-123", "abc-123"))
		self.assertFalse(crypto.same_secret("abc-123", "abc-124"))
		self.assertFalse(crypto.same_secret(None, "abc-123"))
		with mock.patch.object(crypto, "_key_bytes", return_value=b"0123456789abcdef0123456789abcdef"):
			ref1 = crypto.contact_ref(12345)
			ref2 = crypto.contact_ref(12345)
			ref3 = crypto.contact_ref(99999)
			self.assertEqual(ref1, ref2)
			self.assertNotEqual(ref1, ref3)
			self.assertEqual(len(ref1), 64)
			fp = crypto.phone_fingerprint("+251911223344")
			self.assertEqual(len(fp), 64)

	def test_texts_render_and_labels(self):
		privacy = texts.render(
			texts.ONBOARDING_PRIVACY_NOTICE,
			"en",
			{"retention_days": 90, "log_days": 30},
		)
		self.assertIn("90 days", privacy)
		self.assertIn("30 days", privacy)
		staff_msg = texts.render(
			texts.STAFF_LINKED,
			"en",
			{"role_name": texts.ROLE_KEYS["development_agent"]},
		)
		self.assertEqual(staff_msg, "You are linked as Development Agent.")
		self.assertIn("English", texts.labels(texts.BTN_LANG_EN))
		self.assertIn("አማርኛ", texts.labels(texts.BTN_LANG_AM))
