"""In-app (bell icon) alert for a Won CRM Deal that has no Deployment Location.

Uses Notification Log with ``type="Alert"``. In this Frappe version "Alert" is in
both ``notification_skip_email_types`` and ``notification_self_notify_types``, so it
never sends email and still notifies when the deal was won by the same user.
Do not switch to another type.

``send_notification`` never raises. Failures go to the Error Log.
"""

import frappe
from frappe.desk.doctype.notification_log.notification_log import enqueue_create_notification
from frappe.utils import escape_html

from ivm.integrations.hubspot.constants import HUBSPOT_DEAL_ID_FIELD

RECIPIENTS = ["lhammond@ivminc.com"]


def send_notification(deal_name: str) -> None:
	try:
		deal = (
			frappe.db.get_value(
				"CRM Deal",
				deal_name,
				["organization", "deal_owner", HUBSPOT_DEAL_ID_FIELD],
				as_dict=True,
			)
			or {}
		)

		organization = escape_html(deal.get("organization") or "—")
		deal_owner = escape_html(deal.get("deal_owner") or "—")
		hubspot_deal_id = escape_html(deal.get(HUBSPOT_DEAL_ID_FIELD) or "—")
		safe_deal_name = escape_html(deal_name)

		email_content = (
			f"<p>Deal <b>{safe_deal_name}</b> was marked Won but has no Deployment Locations linked.</p>"
			f"<ul>"
			f"<li>Organization: {organization}</li>"
			f"<li>Deal owner: {deal_owner}</li>"
			f"<li>HubSpot deal ID: {hubspot_deal_id}</li>"
			f"</ul>"
			f"<p>No deployments were created until a Deployment Location is linked to this deal.</p>"
		)

		enqueue_create_notification(
			users=RECIPIENTS,
			doc={
				"type": "Alert",
				"document_type": "CRM Deal",
				"document_name": deal_name,
				"from_user": frappe.session.user,
				"subject": f"Won deal with no Deployment Locations: <b>{deal_name}</b>",
				"email_content": email_content,
			},
			dedupe_on=["document_type", "document_name", "subject"],
		)
	except Exception:
		frappe.log_error(
			title=f"Failed to create Won-without-locations notification for {deal_name}",
			message=frappe.get_traceback(with_context=True),
		)
