"""Tests for ivm.integrations.hubspot.sync_utils"""

from unittest.mock import MagicMock, patch

import frappe
from frappe.tests.utils import FrappeTestCase

from ivm.integrations.hubspot import api
from ivm.integrations.hubspot.sync_utils import (
	ConcurrentCreateConflict,
	SyncLockBusy,
	apply_field_map,
	bucket_employee_count,
	coerce_value,
	enqueue_sync,
	lookup_or_create,
	retry_via_reenqueue,
	save_doc,
	upsert_address,
)


class TestRetryViaReenqueue(FrappeTestCase):
	"""retry_via_reenqueue decorator"""

	def test_requires_exactly_one_of_object_type_id_or_type_kwarg(self):
		"""Decorator construction rejects neither-or-both of object_type_id/type_kwarg."""
		with self.assertRaises(ValueError):
			retry_via_reenqueue(id_kwarg="deal_id")
		with self.assertRaises(ValueError):
			retry_via_reenqueue(id_kwarg="deal_id", object_type_id="0-3", type_kwarg="type_id")

	def test_returns_value_on_success(self):
		"""Decorator passes through return value on success and never calls enqueue_sync."""

		@retry_via_reenqueue(object_type_id="0-3", id_kwarg="deal_id")
		def stub_func(value: int, attempt: int = 0) -> int:
			return value * 2

		with (
			patch("ivm.integrations.hubspot.sync_utils.enqueue_sync") as mock_enqueue,
			patch("ivm.integrations.hubspot.sync_utils.frappe.db.commit"),
		):
			result = stub_func(value=5)
			self.assertEqual(result, 10)
			mock_enqueue.assert_not_called()

	def test_reenqueues_on_concurrent_create_conflict(self):
		"""Decorator catches ConcurrentCreateConflict and re-enqueues via enqueue_sync."""

		@retry_via_reenqueue(object_type_id="0-3", id_kwarg="deal_id")
		def stub_func(deal_id: str, attempt: int = 0) -> None:
			raise ConcurrentCreateConflict("CRM Deal", "hubspot_deal_id", deal_id)

		with patch("ivm.integrations.hubspot.sync_utils.enqueue_sync") as mock_enqueue:
			with patch("ivm.integrations.hubspot.sync_utils.time.sleep") as mock_sleep:
				result = stub_func(deal_id="123")
				self.assertIsNone(result)
				mock_sleep.assert_called_once()
				mock_enqueue.assert_called_once()
				call_args = mock_enqueue.call_args
				self.assertEqual(call_args[0][0], f"{stub_func.__module__}.stub_func")
				self.assertEqual(call_args[0][1], "0-3")
				self.assertEqual(call_args[0][2], "123")
				self.assertEqual(call_args[1]["deal_id"], "123")
				self.assertEqual(call_args[1]["attempt"], 1)

	def test_reenqueues_on_rate_limit_exhausted_with_dynamic_type_kwarg(self):
		"""Decorator catches HubSpotRateLimitExhausted and resolves object_type_id from type_kwarg."""

		@retry_via_reenqueue(type_kwarg="object_type_id", id_kwarg="company_id")
		def stub_func(object_type_id: str, company_id: str, attempt: int = 0) -> None:
			raise api.HubSpotRateLimitExhausted(retry_after_seconds=90.0)

		with patch("ivm.integrations.hubspot.sync_utils.enqueue_sync") as mock_enqueue:
			with patch("ivm.integrations.hubspot.sync_utils.time.sleep") as mock_sleep:
				result = stub_func(object_type_id="0-2", company_id="456")
				self.assertIsNone(result)
				# retry_after_seconds (90) is capped at 30
				mock_sleep.assert_called_once_with(30)
				mock_enqueue.assert_called_once()
				call_args = mock_enqueue.call_args
				self.assertEqual(call_args[0][1], "0-2")
				self.assertEqual(call_args[0][2], "456")
				self.assertEqual(call_args[1]["company_id"], "456")

	def test_reenqueues_on_timestamp_mismatch_with_dynamic_type_kwarg(self):
		"""Decorator catches TimestampMismatchError by default and re-enqueues via enqueue_sync."""

		@retry_via_reenqueue(object_type_id="0-3", id_kwarg="deal_id")
		def stub_func(deal_id: str, attempt: int = 0) -> None:
			raise frappe.exceptions.TimestampMismatchError("test mismatch")

		with patch("ivm.integrations.hubspot.sync_utils.enqueue_sync") as mock_enqueue:
			with patch("ivm.integrations.hubspot.sync_utils.time.sleep"):
				result = stub_func(deal_id="789")
				self.assertIsNone(result)
				mock_enqueue.assert_called_once()

	def test_does_not_catch_unrelated_exception(self):
		"""Decorator does not catch exceptions outside the default tuple."""

		@retry_via_reenqueue(object_type_id="0-3", id_kwarg="deal_id")
		def stub_func(attempt: int = 0) -> None:
			raise ValueError("Something went wrong")

		with patch("ivm.integrations.hubspot.sync_utils.enqueue_sync") as mock_enqueue:
			with self.assertRaises(ValueError):
				stub_func()
			mock_enqueue.assert_not_called()

	def test_respects_custom_exception_tuple(self):
		"""Decorator respects custom exceptions parameter."""

		@retry_via_reenqueue(object_type_id="0-3", id_kwarg="deal_id", exceptions=(ValueError,))
		def stub_func_custom(deal_id: str = "1", attempt: int = 0) -> None:
			raise ValueError("Custom exception")

		with patch("ivm.integrations.hubspot.sync_utils.enqueue_sync") as mock_enqueue:
			with patch("ivm.integrations.hubspot.sync_utils.time.sleep"):
				result = stub_func_custom()
				self.assertIsNone(result)
				mock_enqueue.assert_called_once()

	def test_custom_exceptions_excludes_default(self):
		"""When custom exceptions are specified, defaults are excluded."""

		@retry_via_reenqueue(object_type_id="0-3", id_kwarg="deal_id", exceptions=(ValueError,))
		def stub_func_exclude(deal_id: str = "1", attempt: int = 0) -> None:
			raise api.HubSpotRateLimitExhausted(retry_after_seconds=30.0)

		with patch("ivm.integrations.hubspot.sync_utils.enqueue_sync") as mock_enqueue:
			with self.assertRaises(api.HubSpotRateLimitExhausted):
				stub_func_exclude()
			mock_enqueue.assert_not_called()

	def test_gives_up_after_max_attempts(self):
		"""After the final allowed attempt, logs to the Error Log and does not re-enqueue."""

		@retry_via_reenqueue(object_type_id="0-3", id_kwarg="deal_id", max_attempts=3)
		def stub_func(deal_id: str, attempt: int = 0) -> None:
			raise api.HubSpotRateLimitExhausted(retry_after_seconds=5.0)

		with patch("ivm.integrations.hubspot.sync_utils.enqueue_sync") as mock_enqueue:
			with patch("ivm.integrations.hubspot.sync_utils.time.sleep"):
				with patch("ivm.integrations.hubspot.sync_utils.frappe.log_error") as mock_log_error:
					result = stub_func(deal_id="1", attempt=2)
					self.assertIsNone(result)
					mock_enqueue.assert_not_called()
					mock_log_error.assert_called_once()

	def test_requires_keyword_only_call(self):
		"""Positional args raise TypeError instead of being silently dropped on re-enqueue."""

		@retry_via_reenqueue(object_type_id="0-3", id_kwarg="deal_id")
		def stub_func(deal_id: str, attempt: int = 0) -> None:
			return None

		with self.assertRaises(TypeError):
			stub_func("123")


class TestRetryViaReenqueueLock(FrappeTestCase):
	"""retry_via_reenqueue lock acquisition and release"""

	def test_lock_busy_triggers_reenqueue(self):
		"""When lock.acquire() returns False, SyncLockBusy is caught and re-enqueued."""

		@retry_via_reenqueue(object_type_id="0-3", id_kwarg="deal_id")
		def stub_func(deal_id: str, attempt: int = 0) -> None:
			return "success"

		with patch("ivm.integrations.hubspot.sync_utils.frappe.cache") as mock_cache:
			mock_lock = MagicMock()
			mock_lock.acquire.return_value = False
			mock_cache.lock.return_value = mock_lock
			mock_cache.make_key.return_value = "test_key"

			with patch("ivm.integrations.hubspot.sync_utils.enqueue_sync") as mock_enqueue:
				with patch("ivm.integrations.hubspot.sync_utils.time.sleep") as mock_sleep:
					result = stub_func(deal_id="123")
					self.assertIsNone(result)
					mock_sleep.assert_called_once()
					mock_enqueue.assert_called_once()

	def test_lock_released_after_successful_call(self):
		"""Lock is released after successful function execution."""

		@retry_via_reenqueue(object_type_id="0-3", id_kwarg="deal_id")
		def stub_func(deal_id: str, attempt: int = 0) -> str:
			return "success"

		with (
			patch("ivm.integrations.hubspot.sync_utils.frappe.cache") as mock_cache,
			patch("ivm.integrations.hubspot.sync_utils.frappe.db.commit"),
		):
			mock_lock = MagicMock()
			mock_lock.acquire.return_value = True
			mock_cache.lock.return_value = mock_lock
			mock_cache.make_key.return_value = "test_key"

			result = stub_func(deal_id="123")
			self.assertEqual(result, "success")
			mock_lock.release.assert_called_once()

	def test_commits_before_lock_release_on_success(self):
		"""On success, frappe.db.commit() runs before lock.release() (ordering via shared call log)."""

		@retry_via_reenqueue(object_type_id="0-3", id_kwarg="deal_id")
		def stub_func(deal_id: str, attempt: int = 0) -> str:
			return "success"

		call_log: list[str] = []
		with patch("ivm.integrations.hubspot.sync_utils.frappe.cache") as mock_cache:
			mock_lock = MagicMock()
			mock_lock.acquire.return_value = True
			mock_lock.release.side_effect = lambda: call_log.append("release")
			mock_cache.lock.return_value = mock_lock
			mock_cache.make_key.return_value = "test_key"

			with patch(
				"ivm.integrations.hubspot.sync_utils.frappe.db.commit",
				side_effect=lambda: call_log.append("commit"),
			):
				result = stub_func(deal_id="123")

		self.assertEqual(result, "success")
		self.assertEqual(call_log, ["commit", "release"])

	def test_rolls_back_on_retryable_exception(self):
		"""A retryable exception explicitly rolls back rather than just skipping the
		commit -- otherwise Frappe's own execute_job() would commit on the wrapper's
		normal (non-raising) return, since retry_via_reenqueue swallows the exception
		internally instead of letting it propagate."""

		@retry_via_reenqueue(object_type_id="0-3", id_kwarg="deal_id")
		def stub_func(deal_id: str, attempt: int = 0) -> None:
			raise SyncLockBusy("0-3", deal_id)

		with patch("ivm.integrations.hubspot.sync_utils.frappe.cache") as mock_cache:
			mock_lock = MagicMock()
			mock_lock.acquire.return_value = True
			mock_cache.lock.return_value = mock_lock
			mock_cache.make_key.return_value = "test_key"

			with (
				patch("ivm.integrations.hubspot.sync_utils.frappe.db.commit") as mock_commit,
				patch("ivm.integrations.hubspot.sync_utils.frappe.db.rollback") as mock_rollback,
				patch("ivm.integrations.hubspot.sync_utils.enqueue_sync") as mock_enqueue,
				patch("ivm.integrations.hubspot.sync_utils.time.sleep"),
			):
				result = stub_func(deal_id="123")

		self.assertIsNone(result)
		mock_commit.assert_not_called()
		mock_rollback.assert_called_once_with(chain=True)
		mock_enqueue.assert_called_once()

	def test_lock_released_after_exception(self):
		"""Lock is released even when function raises a non-retryable exception."""

		@retry_via_reenqueue(object_type_id="0-3", id_kwarg="deal_id")
		def stub_func(deal_id: str, attempt: int = 0) -> None:
			raise ValueError("test error")

		with patch("ivm.integrations.hubspot.sync_utils.frappe.cache") as mock_cache:
			mock_lock = MagicMock()
			mock_lock.acquire.return_value = True
			mock_cache.lock.return_value = mock_lock
			mock_cache.make_key.return_value = "test_key"

			with self.assertRaises(ValueError):
				stub_func(deal_id="123")
			mock_lock.release.assert_called_once()

	def test_max_attempts_exhausted_logs_and_stops(self):
		"""After max_attempts, logs error and returns None without re-enqueueing."""

		@retry_via_reenqueue(object_type_id="0-3", id_kwarg="deal_id", max_attempts=2)
		def stub_func(deal_id: str, attempt: int = 0) -> None:
			raise ConcurrentCreateConflict("CRM Deal", "hubspot_deal_id", deal_id)

		with patch("ivm.integrations.hubspot.sync_utils.frappe.cache") as mock_cache:
			mock_lock = MagicMock()
			mock_lock.acquire.return_value = True
			mock_cache.lock.return_value = mock_lock
			mock_cache.make_key.return_value = "test_key"

			with patch("ivm.integrations.hubspot.sync_utils.enqueue_sync") as mock_enqueue:
				with patch("ivm.integrations.hubspot.sync_utils.time.sleep"):
					with patch("ivm.integrations.hubspot.sync_utils.frappe.log_error") as mock_log_error:
						result = stub_func(deal_id="123", attempt=1)
						self.assertIsNone(result)
						mock_enqueue.assert_not_called()
						mock_log_error.assert_called_once()


class TestEnqueueSync(FrappeTestCase):
	"""enqueue_sync dedup helper"""

	def test_enqueues_new_primary_job_when_nothing_in_flight(self):
		"""No existing job for this record -> enqueues a new primary job."""
		with patch("ivm.integrations.hubspot.sync_utils.get_job_status", return_value=None):
			with patch("ivm.integrations.hubspot.sync_utils.frappe.enqueue") as mock_enqueue:
				result = enqueue_sync("some.module.func", "0-3", "123", deal_id="123")
				self.assertEqual(result, "queued")
				mock_enqueue.assert_called_once()
				_, kwargs = mock_enqueue.call_args
				self.assertEqual(kwargs["job_id"], "hubspot_sync_0-3_123")
				self.assertTrue(kwargs["deduplicate"])
				self.assertEqual(kwargs["queue"], "long")
				self.assertEqual(kwargs["deal_id"], "123")
				self.assertEqual(kwargs["attempt"], 0)

	def test_skips_when_primary_job_is_queued(self):
		"""A queued primary job -> skip; it'll pick up the latest state when it runs."""
		from frappe.utils.background_jobs import JobStatus

		with patch("ivm.integrations.hubspot.sync_utils.get_job_status", return_value=JobStatus.QUEUED):
			with patch("ivm.integrations.hubspot.sync_utils.frappe.enqueue") as mock_enqueue:
				result = enqueue_sync("some.module.func", "0-3", "123", deal_id="123")
				self.assertEqual(result, "skipped")
				mock_enqueue.assert_not_called()

	def test_enqueues_followup_when_primary_job_is_running(self):
		"""A running primary job -> enqueue a single deduplicated follow-up job."""
		from frappe.utils.background_jobs import JobStatus

		with patch("ivm.integrations.hubspot.sync_utils.get_job_status", return_value=JobStatus.STARTED):
			with patch(
				"ivm.integrations.hubspot.sync_utils.frappe.enqueue", return_value=MagicMock()
			) as mock_enqueue:
				result = enqueue_sync("some.module.func", "0-3", "123", deal_id="123")
				self.assertEqual(result, "followup")
				mock_enqueue.assert_called_once()
				_, kwargs = mock_enqueue.call_args
				self.assertEqual(kwargs["job_id"], "hubspot_sync_0-3_123_again")

	def test_followup_enqueue_returning_none_reports_skipped(self):
		"""If frappe.enqueue's own dedup guard silently declines the follow-up, report 'skipped'."""
		from frappe.utils.background_jobs import JobStatus

		with patch("ivm.integrations.hubspot.sync_utils.get_job_status", return_value=JobStatus.STARTED):
			with patch("ivm.integrations.hubspot.sync_utils.frappe.enqueue", return_value=None):
				result = enqueue_sync("some.module.func", "0-3", "123", deal_id="123")
				self.assertEqual(result, "skipped")

	def test_attempt_is_forwarded(self):
		"""The attempt counter is forwarded to frappe.enqueue for the retry decorator to read back."""
		with patch("ivm.integrations.hubspot.sync_utils.get_job_status", return_value=None):
			with patch("ivm.integrations.hubspot.sync_utils.frappe.enqueue") as mock_enqueue:
				enqueue_sync("some.module.func", "0-3", "123", attempt=2, deal_id="123")
				_, kwargs = mock_enqueue.call_args
				self.assertEqual(kwargs["attempt"], 2)


class TestEnqueueSyncAfterCommit(FrappeTestCase):
	"""enqueue_sync after_commit parameter"""

	def test_after_commit_true_passes_through(self):
		"""after_commit=True with no job queued returns 'queued' (not 'skipped')."""
		with patch("ivm.integrations.hubspot.sync_utils.get_job_status", return_value=None):
			with patch("ivm.integrations.hubspot.sync_utils.frappe.enqueue", return_value=None):
				result = enqueue_sync("some.module.func", "0-3", "123", after_commit=True, deal_id="123")
				self.assertEqual(result, "queued")

	def test_after_commit_false_respects_truthiness(self):
		"""after_commit=False with frappe.enqueue returning None reports 'skipped'."""
		with patch("ivm.integrations.hubspot.sync_utils.get_job_status", return_value=None):
			with patch("ivm.integrations.hubspot.sync_utils.frappe.enqueue", return_value=None):
				result = enqueue_sync("some.module.func", "0-3", "123", after_commit=False, deal_id="123")
				self.assertEqual(result, "skipped")

	def test_after_commit_followup_branch(self):
		"""after_commit=True with running primary job returns 'followup'."""
		from frappe.utils.background_jobs import JobStatus

		with patch("ivm.integrations.hubspot.sync_utils.get_job_status", return_value=JobStatus.STARTED):
			with patch("ivm.integrations.hubspot.sync_utils.frappe.enqueue", return_value=None):
				result = enqueue_sync("some.module.func", "0-3", "123", after_commit=True, deal_id="123")
				self.assertEqual(result, "followup")


class TestCoerceValue(FrappeTestCase):
	"""coerce_value function"""

	def test_no_df_true_string_to_one(self):
		"""Without df, 'true' coerces to 1."""
		self.assertEqual(coerce_value("true"), 1)

	def test_no_df_false_string_to_zero(self):
		"""Without df, 'false' coerces to 0."""
		self.assertEqual(coerce_value("false"), 0)

	def test_no_df_yes_string_to_one(self):
		"""Without df, 'yes' coerces to 1."""
		self.assertEqual(coerce_value("yes"), 1)

	def test_no_df_no_string_to_zero(self):
		"""Without df, 'no' coerces to 0."""
		self.assertEqual(coerce_value("no"), 0)

	def test_no_df_non_boolean_unchanged(self):
		"""Without df, non-boolean strings pass through unchanged."""
		self.assertEqual(coerce_value("hello"), "hello")

	def test_no_df_case_insensitive(self):
		"""Without df, boolean detection is case-insensitive."""
		self.assertEqual(coerce_value("TRUE"), 1)
		self.assertEqual(coerce_value("FALSE"), 0)
		self.assertEqual(coerce_value("YES"), 1)
		self.assertEqual(coerce_value("NO"), 0)

	def test_check_field_true_to_one(self):
		"""Check field: 'true' coerces to 1."""
		df = MagicMock()
		df.fieldtype = "Check"
		self.assertEqual(coerce_value("true", df), 1)

	def test_check_field_false_to_zero(self):
		"""Check field: 'false' coerces to 0."""
		df = MagicMock()
		df.fieldtype = "Check"
		self.assertEqual(coerce_value("false", df), 0)

	def test_check_field_numeric_zero(self):
		"""Check field: numeric 0 passes through."""
		df = MagicMock()
		df.fieldtype = "Check"
		self.assertEqual(coerce_value(0, df), 0)

	def test_select_field_valid_option(self):
		"""Select field: valid option passes through."""
		df = MagicMock()
		df.fieldtype = "Select"
		df.options = "Active\nInactive"
		df.fieldname = "status"
		self.assertEqual(coerce_value("Active", df), "Active")

	def test_select_field_invalid_option_logs_warning(self):
		"""Select field: invalid option logs warning and returns empty string."""
		df = MagicMock()
		df.fieldtype = "Select"
		df.options = "Active\nInactive"
		df.fieldname = "status"
		with patch("ivm.integrations.hubspot.sync_utils.frappe.logger") as mock_logger:
			result = coerce_value("Unknown", df)
			self.assertEqual(result, "")
			mock_logger.return_value.warning.assert_called_once()

	def test_select_field_yes_no_true_to_yes(self):
		"""Select field with Yes/No options: 'true' coerces to 'Yes'."""
		df = MagicMock()
		df.fieldtype = "Select"
		df.options = "Yes\nNo"
		self.assertEqual(coerce_value("true", df), "Yes")

	def test_select_field_yes_no_false_to_no(self):
		"""Select field with Yes/No options: 'false' coerces to 'No'."""
		df = MagicMock()
		df.fieldtype = "Select"
		df.options = "Yes\nNo"
		self.assertEqual(coerce_value("false", df), "No")

	def test_select_field_boolean_ish_no_yes_no_returns_empty(self):
		"""Select field: boolean-ish value with no Yes/No options returns empty."""
		df = MagicMock()
		df.fieldtype = "Select"
		df.options = "Active\nInactive"
		df.fieldname = "status"
		result = coerce_value("true", df)
		self.assertEqual(result, "")

	def test_other_fieldtype_unchanged(self):
		"""Other field types pass value through unchanged."""
		df = MagicMock()
		df.fieldtype = "Data"
		self.assertEqual(coerce_value("hello", df), "hello")


class TestApplyFieldMap(FrappeTestCase):
	"""apply_field_map function"""

	def test_simple_field_mapping(self):
		"""Simple field mapping sets fields on doc."""
		doc = MagicMock()
		doc.doctype = "Company"
		meta = MagicMock()
		meta.get_field.return_value = None
		properties = {"hs_name": "Acme Corp"}
		field_map = {"hs_name": "company_name"}

		with patch("ivm.integrations.hubspot.sync_utils.frappe.get_meta", return_value=meta):
			apply_field_map(doc, properties, field_map)
			doc.set.assert_called_once_with("company_name", "Acme Corp")

	def test_custom_transform_takes_precedence(self):
		"""Custom transform in value_transforms is called instead of default logic."""
		doc = MagicMock()
		doc.doctype = "Company"
		meta = MagicMock()
		properties = {"hs_name": "Acme Corp"}
		field_map = {"hs_name": "company_name"}
		transform_called = []

		def custom_transform(d, val):
			transform_called.append((d, val))

		value_transforms = {"company_name": custom_transform}

		with patch("ivm.integrations.hubspot.sync_utils.frappe.get_meta", return_value=meta):
			apply_field_map(doc, properties, field_map, value_transforms)
			self.assertEqual(len(transform_called), 1)
			self.assertEqual(transform_called[0], (doc, "Acme Corp"))
			doc.set.assert_not_called()

	def test_link_field_valid_target(self):
		"""Link field with valid target (frappe.db.exists returns True) sets value."""
		doc = MagicMock()
		doc.doctype = "Deal"
		df = MagicMock()
		df.fieldtype = "Link"
		df.options = "Company"
		meta = MagicMock()
		meta.get_field.return_value = df
		properties = {"hs_company": "Acme Corp"}
		field_map = {"hs_company": "company"}

		with patch("ivm.integrations.hubspot.sync_utils.frappe.get_meta", return_value=meta):
			with patch("ivm.integrations.hubspot.sync_utils.frappe.db.exists", return_value=True):
				apply_field_map(doc, properties, field_map)
				doc.set.assert_called_once_with("company", "Acme Corp")

	def test_link_field_invalid_target_logs_warning(self):
		"""Link field with invalid target (frappe.db.exists returns False) logs warning and skips."""
		doc = MagicMock()
		doc.doctype = "Deal"
		df = MagicMock()
		df.fieldtype = "Link"
		df.options = "Company"
		meta = MagicMock()
		meta.get_field.return_value = df
		properties = {"hs_company": "NonExistent Corp"}
		field_map = {"hs_company": "company"}

		with patch("ivm.integrations.hubspot.sync_utils.frappe.get_meta", return_value=meta):
			with patch("ivm.integrations.hubspot.sync_utils.frappe.db.exists", return_value=False):
				with patch("ivm.integrations.hubspot.sync_utils.frappe.logger") as mock_logger:
					apply_field_map(doc, properties, field_map)
					mock_logger.return_value.warning.assert_called_once()
					doc.set.assert_not_called()

	def test_iso_date_string_truncated(self):
		"""ISO date string '2024-01-15T00:00:00Z' truncated to '2024-01-15'."""
		doc = MagicMock()
		doc.doctype = "Deal"
		df = MagicMock()
		df.fieldtype = "Date"
		meta = MagicMock()
		meta.get_field.return_value = df
		properties = {"hs_date": "2024-01-15T00:00:00Z"}
		field_map = {"hs_date": "deal_date"}

		with patch("ivm.integrations.hubspot.sync_utils.frappe.get_meta", return_value=meta):
			apply_field_map(doc, properties, field_map)
			doc.set.assert_called_once_with("deal_date", "2024-01-15")

	def test_none_value_skipped(self):
		"""None values are skipped (doc.set not called)."""
		doc = MagicMock()
		doc.doctype = "Deal"
		meta = MagicMock()
		properties = {"hs_name": None}
		field_map = {"hs_name": "name"}

		with patch("ivm.integrations.hubspot.sync_utils.frappe.get_meta", return_value=meta):
			apply_field_map(doc, properties, field_map)
			doc.set.assert_not_called()

	def test_empty_string_value_skipped(self):
		"""Empty string values are skipped (doc.set not called)."""
		doc = MagicMock()
		doc.doctype = "Deal"
		meta = MagicMock()
		properties = {"hs_name": ""}
		field_map = {"hs_name": "name"}

		with patch("ivm.integrations.hubspot.sync_utils.frappe.get_meta", return_value=meta):
			apply_field_map(doc, properties, field_map)
			doc.set.assert_not_called()

	def test_missing_property_skipped(self):
		"""Missing property (not in properties dict) is skipped."""
		doc = MagicMock()
		doc.doctype = "Deal"
		meta = MagicMock()
		properties = {}
		field_map = {"hs_name": "name"}

		with patch("ivm.integrations.hubspot.sync_utils.frappe.get_meta", return_value=meta):
			apply_field_map(doc, properties, field_map)
			doc.set.assert_not_called()


class TestSaveDoc(FrappeTestCase):
	"""save_doc function"""

	def test_normal_save_calls_save_once(self):
		"""Normal save calls doc.save(ignore_permissions=True) exactly once."""
		doc = MagicMock()
		doc.doctype = "Deal"
		doc.name = "DEAL-001"

		with patch("ivm.integrations.hubspot.sync_utils.frappe.logger"):
			save_doc(doc)
			doc.save.assert_called_once_with(ignore_permissions=True)

	def test_timestamp_mismatch_propagates_immediately(self):
		"""TimestampMismatchError is not retried in-place: it propagates on the first save, no reload."""
		doc = MagicMock()
		doc.doctype = "Deal"
		doc.name = "DEAL-001"
		doc.save.side_effect = frappe.exceptions.TimestampMismatchError()

		with patch("ivm.integrations.hubspot.sync_utils.frappe.logger"):
			with self.assertRaises(frappe.exceptions.TimestampMismatchError):
				save_doc(doc)
		self.assertEqual(doc.save.call_count, 1)
		doc.reload.assert_not_called()

	def test_ignore_links_flag_set(self):
		"""ignore_links flag is set on doc."""
		doc = MagicMock()
		doc.doctype = "Deal"
		doc.name = "DEAL-001"
		doc.flags = MagicMock()

		with patch("ivm.integrations.hubspot.sync_utils.frappe.logger"):
			save_doc(doc)
			self.assertTrue(doc.flags.ignore_links)


class TestLookupOrCreate(FrappeTestCase):
	"""lookup_or_create function"""

	def test_existing_record_found(self):
		"""Existing record found via frappe.db.get_value -> returns (doc, False), no insert attempted."""
		with patch("ivm.integrations.hubspot.sync_utils.frappe.db.get_value", return_value="DEAL-001"):
			with patch("ivm.integrations.hubspot.sync_utils.frappe.get_doc") as mock_get_doc:
				mock_doc = MagicMock()
				mock_get_doc.return_value = mock_doc
				doc, is_new = lookup_or_create("CRM Deal", "hubspot_deal_id", "HS-123")
				self.assertEqual(doc, mock_doc)
				self.assertFalse(is_new)
				mock_get_doc.assert_called_once_with("CRM Deal", "DEAL-001")

	def test_new_record_clean_insert(self):
		"""New record, clean insert -> returns (doc, True)."""
		with patch("ivm.integrations.hubspot.sync_utils.frappe.db.get_value", return_value=None):
			with patch("ivm.integrations.hubspot.sync_utils.frappe.new_doc") as mock_new_doc:
				with patch("ivm.integrations.hubspot.sync_utils.insert_with_retry"):
					with patch("ivm.integrations.hubspot.sync_utils.frappe.db.savepoint"):
						with patch("ivm.integrations.hubspot.sync_utils.frappe.logger"):
							mock_doc = MagicMock()
							mock_doc.name = "DEAL-001"
							mock_new_doc.return_value = mock_doc
							doc, is_new = lookup_or_create("CRM Deal", "hubspot_deal_id", "HS-123")
							self.assertEqual(doc, mock_doc)
							self.assertTrue(is_new)

	def test_duplicate_entry_error_found_on_retry(self):
		"""DuplicateEntryError on insert, found on retry after rollback -> returns (doc, False)."""
		with patch("ivm.integrations.hubspot.sync_utils.frappe.db.get_value") as mock_get_value:
			mock_get_value.side_effect = [None, "DEAL-001"]  # not found initially, found after rollback
			with patch("ivm.integrations.hubspot.sync_utils.frappe.new_doc") as mock_new_doc:
				with patch(
					"ivm.integrations.hubspot.sync_utils.insert_with_retry",
					side_effect=frappe.DuplicateEntryError(),
				):
					with patch("ivm.integrations.hubspot.sync_utils.frappe.db.savepoint"):
						with patch("ivm.integrations.hubspot.sync_utils.frappe.db.rollback"):
							with patch("ivm.integrations.hubspot.sync_utils.frappe.get_doc") as mock_get_doc:
								with patch("ivm.integrations.hubspot.sync_utils.frappe.logger"):
									mock_doc = MagicMock()
									mock_new_doc.return_value = mock_doc
									mock_get_doc.return_value = mock_doc
									_doc, is_new = lookup_or_create("CRM Deal", "hubspot_deal_id", "HS-123")
									self.assertFalse(is_new)

	def test_duplicate_entry_error_not_found_after_commit(self):
		"""DuplicateEntryError on insert, still not found after commit -> raises ConcurrentCreateConflict."""
		with patch("ivm.integrations.hubspot.sync_utils.frappe.db.get_value", return_value=None):
			with patch("ivm.integrations.hubspot.sync_utils.frappe.new_doc") as mock_new_doc:
				with patch(
					"ivm.integrations.hubspot.sync_utils.insert_with_retry",
					side_effect=frappe.DuplicateEntryError(),
				):
					with patch("ivm.integrations.hubspot.sync_utils.frappe.db.savepoint"):
						with patch("ivm.integrations.hubspot.sync_utils.frappe.db.rollback"):
							with patch("ivm.integrations.hubspot.sync_utils.frappe.db.commit"):
								with patch("ivm.integrations.hubspot.sync_utils.frappe.logger"):
									mock_doc = MagicMock()
									mock_new_doc.return_value = mock_doc
									with self.assertRaises(ConcurrentCreateConflict):
										lookup_or_create("CRM Deal", "hubspot_deal_id", "HS-123")

	def test_query_deadlock_error_raises_concurrent_create_conflict(self):
		"""QueryDeadlockError -> raises ConcurrentCreateConflict."""
		with patch("ivm.integrations.hubspot.sync_utils.frappe.db.get_value", return_value=None):
			with patch("ivm.integrations.hubspot.sync_utils.frappe.new_doc") as mock_new_doc:
				with patch(
					"ivm.integrations.hubspot.sync_utils.insert_with_retry",
					side_effect=frappe.QueryDeadlockError(),
				):
					with patch("ivm.integrations.hubspot.sync_utils.frappe.db.savepoint"):
						with patch("ivm.integrations.hubspot.sync_utils.frappe.db.rollback"):
							with patch("ivm.integrations.hubspot.sync_utils.frappe.logger"):
								mock_doc = MagicMock()
								mock_new_doc.return_value = mock_doc
								with self.assertRaises(ConcurrentCreateConflict):
									lookup_or_create("CRM Deal", "hubspot_deal_id", "HS-123")

	def test_defaults_applied_on_new_record(self):
		"""Defaults dict is applied to new record."""
		with patch("ivm.integrations.hubspot.sync_utils.frappe.db.get_value", return_value=None):
			with patch("ivm.integrations.hubspot.sync_utils.frappe.new_doc") as mock_new_doc:
				with patch("ivm.integrations.hubspot.sync_utils.insert_with_retry"):
					with patch("ivm.integrations.hubspot.sync_utils.frappe.db.savepoint"):
						with patch("ivm.integrations.hubspot.sync_utils.frappe.logger"):
							mock_doc = MagicMock()
							mock_doc.name = "DEAL-001"
							mock_new_doc.return_value = mock_doc
							defaults = {"company": "Acme", "status": "Open"}
							lookup_or_create("CRM Deal", "hubspot_deal_id", "HS-123", defaults=defaults)
							self.assertEqual(mock_doc.set.call_count, 3)  # hubspot_id + 2 defaults


class TestUpsertAddress(FrappeTestCase):
	"""upsert_address function"""

	def test_empty_address_line1_returns_none(self):
		"""Empty address_line1 returns None immediately."""
		result = upsert_address("")
		self.assertIsNone(result)

	def test_whitespace_only_address_line1_returns_none(self):
		"""Whitespace-only address_line1 returns None."""
		result = upsert_address("   ")
		self.assertIsNone(result)

	def test_invalid_country_logs_warning_returns_none(self):
		"""Invalid country (frappe.db.exists returns False) logs warning, returns None."""
		with patch("ivm.integrations.hubspot.sync_utils.frappe.db.exists", return_value=False):
			with patch("ivm.integrations.hubspot.sync_utils.frappe.logger") as mock_logger:
				result = upsert_address(
					"123 Main St", country="InvalidCountry", link_doctype="Company", link_name="ACME"
				)
				self.assertIsNone(result)
				mock_logger.return_value.warning.assert_called_once()

	def test_valid_address_for_new_link_creates_address(self):
		"""Valid address for new link creates Address with Dynamic Link child row."""
		with patch("ivm.integrations.hubspot.sync_utils.frappe.db.exists", return_value=True):
			with patch("ivm.integrations.hubspot.sync_utils._find_linked_address", return_value=None):
				with patch("ivm.integrations.hubspot.sync_utils.frappe.get_doc") as mock_get_doc:
					with patch("ivm.integrations.hubspot.sync_utils.frappe.get_meta") as mock_get_meta:
						with patch("ivm.integrations.hubspot.sync_utils.frappe.logger"):
							mock_doc = MagicMock()
							mock_doc.name = "ADDR-001"
							mock_get_doc.return_value = mock_doc
							mock_meta = MagicMock()
							mock_meta.get_field.return_value = None
							mock_get_meta.return_value = mock_meta
							result = upsert_address(
								"123 Main St",
								city="Springfield",
								country="United States",
								link_doctype="Company",
								link_name="ACME",
							)
							self.assertEqual(result, "ADDR-001")
							mock_doc.insert.assert_called_once()

	def test_existing_linked_address_updates_fields(self):
		"""Existing linked address (found via _find_linked_address) updates fields instead of creating duplicate."""
		with patch("ivm.integrations.hubspot.sync_utils._find_linked_address", return_value="ADDR-001"):
			with patch("ivm.integrations.hubspot.sync_utils.frappe.get_doc") as mock_get_doc:
				with patch("ivm.integrations.hubspot.sync_utils.frappe.logger"):
					mock_doc = MagicMock()
					mock_doc.name = "ADDR-001"
					mock_get_doc.return_value = mock_doc
					result = upsert_address(
						"456 Oak Ave", city="Shelbyville", link_doctype="Company", link_name="ACME"
					)
					self.assertEqual(result, "ADDR-001")
					mock_doc.save.assert_called_once()

	def test_parent_doctype_has_address_field_links_back(self):
		"""Parent doctype has an 'address' field -> frappe.db.set_value called to link it back."""
		with patch("ivm.integrations.hubspot.sync_utils.frappe.db.exists", return_value=True):
			with patch("ivm.integrations.hubspot.sync_utils._find_linked_address", return_value=None):
				with patch("ivm.integrations.hubspot.sync_utils.frappe.get_doc") as mock_get_doc:
					with patch("ivm.integrations.hubspot.sync_utils.frappe.get_meta") as mock_get_meta:
						with patch(
							"ivm.integrations.hubspot.sync_utils.frappe.db.set_value"
						) as mock_set_value:
							with patch("ivm.integrations.hubspot.sync_utils.frappe.logger"):
								mock_doc = MagicMock()
								mock_doc.name = "ADDR-001"
								mock_get_doc.return_value = mock_doc
								mock_meta = MagicMock()
								mock_field = MagicMock()
								mock_meta.get_field.return_value = mock_field
								mock_get_meta.return_value = mock_meta
								result = upsert_address(
									"789 Elm St", link_doctype="Company", link_name="ACME"
								)
								self.assertEqual(result, "ADDR-001")
								mock_set_value.assert_called_once_with(
									"Company", "ACME", "address", "ADDR-001"
								)


class TestBucketEmployeeCount(FrappeTestCase):
	"""bucket_employee_count function"""

	def test_count_5_returns_1_10(self):
		"""Count '5' -> '1-10'."""
		self.assertEqual(bucket_employee_count("5"), "1-10")

	def test_count_10_returns_1_10(self):
		"""Count '10' -> '1-10'."""
		self.assertEqual(bucket_employee_count("10"), "1-10")

	def test_count_11_returns_11_50(self):
		"""Count '11' -> '11-50'."""
		self.assertEqual(bucket_employee_count("11"), "11-50")

	def test_count_50_returns_11_50(self):
		"""Count '50' -> '11-50'."""
		self.assertEqual(bucket_employee_count("50"), "11-50")

	def test_count_51_returns_51_200(self):
		"""Count '51' -> '51-200'."""
		self.assertEqual(bucket_employee_count("51"), "51-200")

	def test_count_150_returns_51_200(self):
		"""Count '150' -> '51-200'."""
		self.assertEqual(bucket_employee_count("150"), "51-200")

	def test_count_200_returns_51_200(self):
		"""Count '200' -> '51-200'."""
		self.assertEqual(bucket_employee_count("200"), "51-200")

	def test_count_201_returns_201_500(self):
		"""Count '201' -> '201-500'."""
		self.assertEqual(bucket_employee_count("201"), "201-500")

	def test_count_500_returns_201_500(self):
		"""Count '500' -> '201-500'."""
		self.assertEqual(bucket_employee_count("500"), "201-500")

	def test_count_501_returns_501_1000(self):
		"""Count '501' -> '501-1000'."""
		self.assertEqual(bucket_employee_count("501"), "501-1000")

	def test_count_1000_returns_501_1000(self):
		"""Count '1000' -> '501-1000'."""
		self.assertEqual(bucket_employee_count("1000"), "501-1000")

	def test_count_1001_returns_1000_plus(self):
		"""Count '1001' -> '1000+'."""
		self.assertEqual(bucket_employee_count("1001"), "1000+")

	def test_count_1500_returns_1000_plus(self):
		"""Count '1500' -> '1000+'."""
		self.assertEqual(bucket_employee_count("1500"), "1000+")

	def test_empty_string_returns_empty(self):
		"""Empty string -> ''."""
		self.assertEqual(bucket_employee_count(""), "")

	def test_none_returns_empty(self):
		"""None -> ''."""
		self.assertEqual(bucket_employee_count(None), "")

	def test_non_numeric_returns_empty(self):
		"""Non-numeric string 'abc' -> ''."""
		self.assertEqual(bucket_employee_count("abc"), "")

	def test_zero_returns_empty(self):
		"""Zero -> ''."""
		self.assertEqual(bucket_employee_count("0"), "")

	def test_negative_returns_empty(self):
		"""Negative number -> ''."""
		self.assertEqual(bucket_employee_count("-5"), "")
