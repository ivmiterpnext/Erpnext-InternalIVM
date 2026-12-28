"""Tests for CustomConnectedApp.get_backend_app_token()."""

import unittest
from unittest.mock import MagicMock, patch

from ivm.overrides import connected_app_token_refresh as override_module
from ivm.overrides.connected_app_token_refresh import CustomConnectedApp

TOKEN_CACHE_NAME = "test-app-"
FRESH_TOKEN = {"access_token": "new-token", "expires_in": 3600}


def _token_cache(expired: bool) -> MagicMock:
	token_cache = MagicMock(name="token_cache")
	token_cache.is_expired.return_value = expired
	return token_cache


class TestConnectedAppBackendToken(unittest.TestCase):
	def _make_app(self):
		app = CustomConnectedApp.__new__(CustomConnectedApp)
		app.name = "test-app"
		app.client_id = "client-id"
		app.token_uri = "https://login.microsoftonline.com/common/oauth2/v2.0/token"
		return app

	def _run(self, app, unlocked_cache, locked_row, locked_cache):
		with (
			patch.object(app, "get_token_cache", return_value=unlocked_cache),
			patch.object(override_module, "filelock") as mock_filelock,
			patch.object(override_module.frappe.db, "get_value", return_value=locked_row) as mock_get_value,
			patch.object(override_module.frappe, "get_doc", return_value=locked_cache),
			patch.object(override_module.frappe, "new_doc", return_value=locked_cache),
			patch.object(override_module.frappe.db, "commit") as mock_commit,
			patch.object(app, "_fetch_backend_app_token", return_value=FRESH_TOKEN) as mock_fetch,
		):
			result = app.get_backend_app_token()
		return result, mock_fetch, mock_commit, mock_filelock, mock_get_value

	def test_valid_token_is_returned_without_any_lock(self):
		app = self._make_app()
		valid = _token_cache(expired=False)

		result, mock_fetch, mock_commit, mock_filelock, mock_get_value = self._run(app, valid, None, None)

		self.assertIs(result, valid)
		mock_filelock.assert_not_called()
		mock_get_value.assert_not_called()
		mock_fetch.assert_not_called()
		mock_commit.assert_not_called()

	def test_expired_token_fetches_once_persists_and_commits(self):
		app = self._make_app()
		expired = _token_cache(expired=True)

		result, mock_fetch, mock_commit, _, _ = self._run(app, expired, TOKEN_CACHE_NAME, expired)

		mock_fetch.assert_called_once_with(None)
		expired.update_data.assert_called_once_with(FRESH_TOKEN)
		expired.save.assert_called_once_with(ignore_permissions=True)
		mock_commit.assert_called_once()
		self.assertIs(result, expired)

	def test_token_refreshed_by_another_worker_releases_lock_without_fetching(self):
		app = self._make_app()
		stale = _token_cache(expired=True)
		refreshed = _token_cache(expired=False)

		result, mock_fetch, mock_commit, _, _ = self._run(app, stale, TOKEN_CACHE_NAME, refreshed)

		self.assertIs(result, refreshed)
		mock_fetch.assert_not_called()
		mock_commit.assert_called_once()

	def test_creates_token_cache_when_no_row_exists(self):
		app = self._make_app()
		new_cache = MagicMock(name="new_token_cache")

		result, mock_fetch, mock_commit, _, _ = self._run(app, None, None, new_cache)

		mock_fetch.assert_called_once_with(None)
		self.assertEqual(new_cache.connected_app, "test-app")
		new_cache.update_data.assert_called_once_with(FRESH_TOKEN)
		new_cache.save.assert_called_once_with(ignore_permissions=True)
		mock_commit.assert_called_once()
		self.assertIs(result, new_cache)


if __name__ == "__main__":
	unittest.main()
