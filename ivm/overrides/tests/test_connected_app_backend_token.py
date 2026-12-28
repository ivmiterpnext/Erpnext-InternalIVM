"""Tests for CustomConnectedApp.get_backend_app_token()."""

import unittest
from unittest.mock import MagicMock, patch

from ivm.overrides import connected_app_token_refresh as override_module
from ivm.overrides.connected_app_token_refresh import CustomConnectedApp

TOKEN_CACHE_NAME = "test-app-"
FRESH_TOKEN = {"access_token": "new-token", "expires_in": 3600}


class TestConnectedAppBackendToken(unittest.TestCase):
	def _make_app(self):
		app = CustomConnectedApp.__new__(CustomConnectedApp)
		app.name = "test-app"
		app.client_id = "client-id"
		app.token_uri = "https://login.microsoftonline.com/common/oauth2/v2.0/token"
		return app

	def _run(self, app, existing_row, cache_doc, fetch_return=FRESH_TOKEN):
		with (
			patch.object(override_module, "filelock"),
			patch.object(override_module.frappe.db, "get_value", return_value=existing_row),
			patch.object(override_module.frappe, "get_doc", return_value=cache_doc),
			patch.object(override_module.frappe, "new_doc", return_value=cache_doc),
			patch.object(override_module.frappe.db, "commit") as mock_commit,
			patch.object(app, "_fetch_backend_app_token", return_value=fetch_return) as mock_fetch,
		):
			result = app.get_backend_app_token()
		return result, mock_fetch, mock_commit

	def test_returns_unexpired_cached_token_without_fetching(self):
		app = self._make_app()
		cache_doc = MagicMock(name="token_cache")
		cache_doc.is_expired.return_value = False

		result, mock_fetch, _ = self._run(app, TOKEN_CACHE_NAME, cache_doc)

		self.assertIs(result, cache_doc)
		mock_fetch.assert_not_called()
		cache_doc.update_data.assert_not_called()

	def test_expired_token_fetches_once_and_persists_new_token(self):
		app = self._make_app()
		cache_doc = MagicMock(name="token_cache")
		cache_doc.is_expired.return_value = True

		result, mock_fetch, mock_commit = self._run(app, TOKEN_CACHE_NAME, cache_doc)

		mock_fetch.assert_called_once_with(None)
		cache_doc.update_data.assert_called_once_with(FRESH_TOKEN)
		cache_doc.save.assert_called_once_with(ignore_permissions=True)
		mock_commit.assert_called()
		self.assertIs(result, cache_doc)

	def test_creates_token_cache_when_no_row_exists(self):
		app = self._make_app()
		new_cache = MagicMock(name="new_token_cache")

		result, mock_fetch, _ = self._run(app, None, new_cache)

		mock_fetch.assert_called_once_with(None)
		self.assertEqual(new_cache.connected_app, "test-app")
		new_cache.update_data.assert_called_once_with(FRESH_TOKEN)
		new_cache.save.assert_called_once_with(ignore_permissions=True)
		self.assertIs(result, new_cache)


if __name__ == "__main__":
	unittest.main()
