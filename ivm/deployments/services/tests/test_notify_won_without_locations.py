"""Tests for ivm.deployments.services.notify_won_without_locations"""

from unittest.mock import patch

from frappe.tests.utils import FrappeTestCase

from ivm.deployments.services import notify_won_without_locations as mod
from ivm.integrations.hubspot.constants import HUBSPOT_DEAL_ID_FIELD

_ENQUEUE = "ivm.deployments.services.notify_won_without_locations.enqueue_create_notification"
_DEAL_VALUES = {"organization": "Acme Org", "deal_owner": "owner@ivminc.com", HUBSPOT_DEAL_ID_FIELD: "HS-42"}


class TestSendNotification(FrappeTestCase):
	def test_creates_alert_for_recipients_with_dedupe(self):
		with (
			patch("frappe.db.get_value", return_value=_DEAL_VALUES),
			patch(_ENQUEUE) as mock_enqueue,
		):
			mod.send_notification("CRM-DEAL-0001")

		mock_enqueue.assert_called_once()
		kwargs = mock_enqueue.call_args.kwargs
		self.assertEqual(kwargs["users"], mod.RECIPIENTS)
		self.assertEqual(kwargs["users"], ["lhammond@ivminc.com"])
		doc = kwargs["doc"]
		self.assertEqual(doc["type"], "Alert")
		self.assertEqual(doc["document_type"], "CRM Deal")
		self.assertEqual(doc["document_name"], "CRM-DEAL-0001")
		self.assertIn("CRM-DEAL-0001", doc["subject"])
		self.assertIn("Acme Org", doc["email_content"])
		self.assertIn("owner@ivminc.com", doc["email_content"])
		self.assertIn("HS-42", doc["email_content"])
		self.assertEqual(kwargs["dedupe_on"], ["document_type", "document_name", "subject"])

	def test_failure_is_logged_and_never_raises(self):
		with (
			patch("frappe.db.get_value", return_value=_DEAL_VALUES),
			patch(_ENQUEUE, side_effect=RuntimeError("redis down")),
			patch("frappe.log_error") as mock_log_error,
		):
			mod.send_notification("CRM-DEAL-0002")

		mock_log_error.assert_called_once()
		self.assertIn("CRM-DEAL-0002", mock_log_error.call_args.kwargs["title"])
