from frappe.email.doctype.email_account import email_account


def pull_email_accounts():
	email_account.pull()
