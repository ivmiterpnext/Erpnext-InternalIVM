import unittest
from unittest.mock import patch

from ivm import hooks
from ivm.it.scheduled_tasks import pull_email_accounts

CORE_PULL = "frappe.email.doctype.email_account.email_account.pull"
CORE_SEND_REMINDERS = "frappe.automation.doctype.reminder.reminder.send_reminders"
IVM_PULL_WRAPPER = "ivm.it.scheduled_tasks.pull_email_accounts"


class TestPullEmailAccounts(unittest.TestCase):
	"""Test suite for ivm.it.scheduled_tasks.pull_email_accounts"""

	def test_delegates_to_core_pull(self):
		"""Calling the wrapper invokes core email_account.pull once"""
		with patch(CORE_PULL) as mock_pull:
			pull_email_accounts()

		mock_pull.assert_called_once_with()


class TestEmailPullCronEntry(unittest.TestCase):
	"""Test suite for the */5 cron entry in ivm.hooks.scheduler_events"""

	def test_five_minute_cron_uses_ivm_wrapper_not_core_methods(self):
		"""Only the ivm wrapper is registered at */5; core pull and send_reminders are not"""
		entries = hooks.scheduler_events["cron"]["*/5 * * * *"]

		self.assertEqual(entries, [IVM_PULL_WRAPPER])
		self.assertNotIn(CORE_PULL, entries)
		self.assertNotIn(CORE_SEND_REMINDERS, entries)


if __name__ == "__main__":
	unittest.main()
