"""Generic sync utilities for HubSpot to Frappe document synchronization."""

import functools
import time
from collections.abc import Callable
from typing import Any

import frappe
from frappe.utils import flt
from frappe.utils.background_jobs import JobStatus, get_job_status

from ivm.integrations.hubspot import api
from ivm.integrations.hubspot.constants import HUBSPOT_USER

ValueTransform = Callable[[Any, Any], None]
"""A value transform receives ``(doc, raw_value)`` and mutates the doc directly."""

_LOG = "hubspot"
_TRUTHY = frozenset({"true", "1", "yes"})
_FALSY = frozenset({"false", "0", "no"})
_BOOLEAN_ISH = _TRUTHY | _FALSY


class ConcurrentCreateConflict(Exception):
	"""Raised when lookup_or_create hits a unique-constraint violation on insert
	but the concurrently-committed row is not yet visible in this transaction's
	snapshot (MariaDB REPEATABLE READ). Callers should re-enqueue their job so
	the retry runs in a fresh transaction that can see the committed row.
	"""

	def __init__(self, doctype: str, hubspot_id_field: str, hubspot_id: str) -> None:
		self.doctype = doctype
		self.hubspot_id_field = hubspot_id_field
		self.hubspot_id = hubspot_id
		super().__init__(f"Concurrent create conflict on {doctype} ({hubspot_id_field}={hubspot_id})")


class SyncLockBusy(Exception):
	"""Raised when a per-record HubSpot sync lock could not be acquired within
	the blocking timeout — another job is already syncing this exact record.
	Callers re-enqueue via retry_via_reenqueue's normal capped-retry path.
	"""

	def __init__(self, object_type_id: str, object_id: str) -> None:
		self.object_type_id = object_type_id
		self.object_id = object_id
		super().__init__(f"Could not acquire sync lock for {object_type_id}:{object_id}")


def enqueue_sync(
	method: str,
	object_type_id: str,
	object_id: str,
	*,
	attempt: int = 0,
	after_commit: bool = False,
	**kwargs: Any,
) -> str:
	"""Enqueue a HubSpot sync job, deduplicated per ``(object_type_id, object_id)``.

	Two job ids are used per record: a primary job and a single "again"
	follow-up. This guarantees at most one pending re-sync beyond whatever
	is currently running for that record, so a change that arrives while a
	sync is already in flight is never silently dropped — it either waits
	behind the queued job (which will read the latest HubSpot state when it
	runs) or behind a single follow-up job.

	Returns ``"skipped"`` if a job for this record is already queued,
	``"followup"`` if the primary job is currently running and a follow-up
	was queued, or ``"queued"`` if a new primary job was enqueued.
	"""
	primary_id = f"hubspot_sync_{object_type_id}_{object_id}"
	status = get_job_status(primary_id)

	if status == JobStatus.QUEUED:
		return "skipped"

	if status == JobStatus.STARTED:
		followup_id = f"{primary_id}_again"
		job = frappe.enqueue(
			method,
			queue="long",
			job_id=followup_id,
			deduplicate=True,
			enqueue_after_commit=after_commit,
			attempt=attempt,
			**kwargs,
		)
		if after_commit:
			return "followup"
		return "followup" if job else "skipped"

	job = frappe.enqueue(
		method,
		queue="long",
		job_id=primary_id,
		deduplicate=True,
		enqueue_after_commit=after_commit,
		attempt=attempt,
		**kwargs,
	)
	if after_commit:
		return "queued"
	return "queued" if job else "skipped"


def retry_via_reenqueue(
	*,
	id_kwarg: str,
	object_type_id: str | None = None,
	type_kwarg: str | None = None,
	exceptions: tuple[type[Exception], ...] = (
		ConcurrentCreateConflict,
		api.HubSpotRateLimitExhausted,
		SyncLockBusy,
		frappe.exceptions.TimestampMismatchError,
	),
	max_attempts: int = 5,
) -> Callable:
	"""Decorator for HubSpot sync entry points (keyword-args only).

	On a matching exception, re-enqueues the same function through
	:func:`enqueue_sync` (so it still participates in per-record dedup)
	after a capped delay, up to *max_attempts* attempts total. After the
	final attempt, logs to the Error Log and stops — nothing retries it
	further; the next change to the record in HubSpot (webhook or the
	reconciliation job) will try again from scratch.

	TimestampMismatchError (raised by save_doc once its own internal
	reload-retry budget is exhausted — see save_doc below) is included in the
	default tuple so high-concurrency record collisions (e.g. a HubSpot
	contact/company shared across multiple deals synced in the same batch)
	get additional job-level retries spread over time, rather than
	hard-failing the RQ job immediately.

	A per-record lock prevents the primary and "_again" followup jobs from
	running concurrently on the same record. If SyncLockBusy triggers a
	re-enqueue while the primary job is still running, the followup job id
	is still JobStatus.STARTED so the dedup in enqueue_sync may drop the
	re-enqueue — this known gap is intended to be covered later by a
	scheduled reconciliation job.

	Exactly one of *object_type_id* (a fixed HubSpot object type ID) or
	*type_kwarg* (the name of the kwarg carrying a dynamic type ID — e.g.
	for the machine-type handlers, which share one function across 5 object
	types) must be given. *id_kwarg* names the kwarg carrying the HubSpot
	object ID. The decorated function must accept an ``attempt: int = 0``
	keyword argument (it doesn't need to use it).

	Callers must invoke the wrapped function with keyword arguments only.
	The decorated function's own body must let any exception in
	*exceptions* propagate (i.e. not swallow it in its own except-Exception
	block) for this to work.

	Commit-before-release invariant: on the success path the wrapper calls
	``frappe.db.commit()`` after the wrapped function returns and BEFORE the
	per-record lock is released. Without this, the lock would be released while
	the DB transaction is still open, so a second job could acquire the lock and
	read a pre-commit snapshot. The release sits in a ``finally`` so it still runs
	if the commit raises. On the retryable-exception path the wrapper explicitly
	rolls back instead: it swallows the exception and returns None, which looks
	like a normal (non-raising) return to Frappe's own job runner
	(frappe.utils.background_jobs.execute_job), whose own ``else`` branch commits
	unconditionally whenever the wrapped call doesn't raise. Without an explicit
	rollback here, that outer commit would silently persist any partial writes
	``func`` made before hitting the retryable exception, even though this
	function's own retry is about to re-run ``func`` from scratch.
	"""
	if bool(object_type_id) == bool(type_kwarg):
		raise ValueError("retry_via_reenqueue requires exactly one of object_type_id or type_kwarg")

	def decorator(func: Callable) -> Callable:
		@functools.wraps(func)
		def wrapper(*args: Any, **kwargs: Any) -> Any:
			if args:
				raise TypeError(
					f"{func.__qualname__}() was called with positional args {args!r}, "
					f"but @retry_via_reenqueue requires keyword-only calls "
					f"(positional args are silently dropped on re-enqueue)."
				)
			attempt = kwargs.get("attempt", 0)
			resolved_type_id = object_type_id or str(kwargs.get(type_kwarg))
			resolved_object_id = str(kwargs.get(id_kwarg))
			try:
				lock_key = frappe.cache.make_key(f"hubspot_sync_lock:{resolved_type_id}:{resolved_object_id}")
				lock = frappe.cache.lock(lock_key, timeout=1500, blocking_timeout=300)
				if not lock.acquire():
					raise SyncLockBusy(resolved_type_id, resolved_object_id)
				try:
					result = func(*args, **kwargs)
					frappe.db.commit()
					return result
				finally:
					try:
						lock.release()
					except Exception:
						pass
			except exceptions as e:
				frappe.db.rollback(chain=True)
				if attempt + 1 >= max_attempts:
					frappe.log_error(
						title=f"HubSpot sync gave up: {func.__module__}.{func.__name__}",
						message=(
							f"{type(e).__name__} after {attempt + 1} attempt(s). kwargs={kwargs}\n\n"
							f"{frappe.get_traceback(with_context=True)}"
						),
					)
					return None

				delay = min(getattr(e, "retry_after_seconds", None) or 5, 30)
				frappe.logger(_LOG).warning(
					f"HubSpot: {type(e).__name__} in {func.__name__}({kwargs}) — "
					f"retrying in {delay}s (attempt {attempt + 1}/{max_attempts})"
				)
				time.sleep(delay)

				new_kwargs = {**kwargs, "attempt": attempt + 1}
				enqueue_sync(
					f"{func.__module__}.{func.__name__}",
					resolved_type_id,
					resolved_object_id,
					**new_kwargs,
				)
			return None

		return wrapper

	return decorator


def coerce_value(value: Any, df: Any = None, log_channel: str = "hubspot") -> Any:
	"""Coerce a single value based on the target Frappe field type.

	log_channel controls where the invalid-Select-option warning is logged — defaults to
	"hubspot" since this originated as a HubSpot-sync helper, but it's reused outside that
	context too (e.g. ivm.deals.doctype.deployment_location.deployment_location), so callers
	outside HubSpot should pass their own domain's logger channel name.
	"""
	if df is None:
		if isinstance(value, str) and value.lower() in _BOOLEAN_ISH:
			return 1 if value.lower() in _TRUTHY else 0
		return value

	str_lower = str(value).lower().strip()
	is_boolean_ish = str_lower in _BOOLEAN_ISH

	if df.fieldtype == "Check":
		if is_boolean_ish:
			return 1 if str_lower in _TRUTHY else 0
		return value

	if df.fieldtype == "Select":
		options = [o for o in (df.options or "").split("\n") if o]

		if is_boolean_ish and "Yes" in options and "No" in options:
			return "Yes" if str_lower in _TRUTHY else "No"

		if str(value) in options:
			return str(value)

		if is_boolean_ish:
			return ""

		frappe.logger(log_channel).warning(
			f"Value '{value}' is not a valid option for "
			f"Select field '{df.fieldname}' (options: {options}) — clearing"
		)
		return ""

	return value


def apply_field_map(
	doc: Any,
	properties: dict[str, Any],
	field_map: dict[str, str],
	value_transforms: dict[str, ValueTransform] | None = None,
) -> None:
	"""Map HubSpot properties onto a Frappe doc using *field_map*.

	Custom transforms take precedence. The generic path skips empty values,
	validates Link fields, and truncates ISO timestamps for Date fields.
	"""
	transforms = value_transforms or {}
	meta = frappe.get_meta(doc.doctype)

	for hs_key, frappe_field in field_map.items():
		value = properties.get(hs_key)

		if frappe_field in transforms:
			transforms[frappe_field](doc, value)
			continue

		if value is None or value == "":
			continue

		df = meta.get_field(frappe_field)

		if df and df.fieldtype == "Link" and df.options:
			if not frappe.db.exists(df.options, value):
				frappe.logger(_LOG).warning(
					f"{df.options} '{value}' (from {hs_key}) not found — skipping {frappe_field}"
				)
				continue

		if df and df.fieldtype == "Date" and isinstance(value, str) and "T" in value:
			value = value.split("T")[0]

		doc.set(frappe_field, value)


def save_doc(doc: Any, label: str = "hubspot") -> None:
	"""Save a Frappe doc with ignore_permissions, skip link validation, and log the result.

	``TimestampMismatchError`` (concurrent modification) is NOT caught here; it
	propagates immediately. Retries happen only at the job level: the decorated
	sync entry point (``retry_via_reenqueue``) re-enqueues the whole job, which
	then runs in a fresh transaction against freshly-read data.

	An in-place retry (``doc.reload()`` then save again) cannot work: ``reload()``
	is a plain SELECT, and under MariaDB REPEATABLE READ it keeps returning the
	transaction's original snapshot. It never sees the newer committed row that
	caused the mismatch, so every in-place retry fails identically (same class of
	bug as commit 182c879). Only a new transaction can see the newer commit.
	"""
	doc.flags.ignore_links = True
	doc.save(ignore_permissions=True)

	frappe.logger(_LOG).info(f"Synced {label} fields on {doc.doctype} {doc.name}")


def insert_with_retry(doc: Any, max_retries: int = 3) -> None:
	"""Insert doc, retrying on TimestampMismatchError caused by an unrelated
	shared document (e.g. crm's lost-reason sidepanel layout singleton) being
	saved concurrently inside validate(). Since db_insert() only runs after
	validate() succeeds, a TimestampMismatchError here means nothing was
	persisted yet — safe to retry the same doc object as-is.
	"""
	attempt = 0
	while True:
		try:
			doc.insert(ignore_permissions=True)
			return
		except frappe.exceptions.TimestampMismatchError:
			attempt += 1
			if attempt > max_retries:
				raise
			frappe.logger(_LOG).warning(
				f"{doc.doctype} insert hit a concurrent modification on an "
				f"unrelated document during validate — retrying "
				f"(attempt {attempt}/{max_retries})"
			)


def lookup_or_create(
	doctype: str,
	hubspot_id_field: str,
	hubspot_id: str,
	defaults: dict[str, Any] | None = None,
) -> tuple[Any, bool]:
	"""Return ``(doc, is_new)`` for the given HubSpot ID, creating the doc if it doesn't exist."""
	hubspot_id = str(hubspot_id)

	existing_name = frappe.db.get_value(
		doctype,
		{hubspot_id_field: hubspot_id},
		"name",
	)

	if existing_name:
		return frappe.get_doc(doctype, existing_name), False

	doc = frappe.new_doc(doctype)
	doc.set(hubspot_id_field, hubspot_id)
	for key, val in (defaults or {}).items():
		doc.set(key, val)

	frappe.db.savepoint("before_lookup_or_create_insert")
	try:
		insert_with_retry(doc)
		frappe.logger(_LOG).info(f"Created {doctype} {doc.name} (HubSpot ID {hubspot_id})")
		return doc, True
	except (frappe.DuplicateEntryError, frappe.UniqueValidationError) as e:
		frappe.db.rollback(save_point="before_lookup_or_create_insert")
		frappe.logger(_LOG).warning(
			f"HubSpot: duplicate on insert for {doctype} '{doc.name}' — concurrent write, fetching existing"
		)
		existing_name = frappe.db.get_value(
			doctype,
			{hubspot_id_field: hubspot_id},
			"name",
		)
		if existing_name:
			return frappe.get_doc(doctype, existing_name), False

		# Concurrent committer's row may not be visible yet under this
		# transaction's REPEATABLE READ snapshot. Force a fresh snapshot
		# and check once more before giving up.
		frappe.db.commit()
		existing_name = frappe.db.get_value(
			doctype,
			{hubspot_id_field: hubspot_id},
			"name",
		)
		if existing_name:
			return frappe.get_doc(doctype, existing_name), False

		raise ConcurrentCreateConflict(doctype, hubspot_id_field, hubspot_id) from e
	except frappe.QueryDeadlockError as e:
		frappe.db.rollback()
		frappe.logger(_LOG).warning(
			f"HubSpot: deadlock on insert for {doctype} (hubspot_id={hubspot_id}) — signaling re-enqueue"
		)
		raise ConcurrentCreateConflict(doctype, hubspot_id_field, hubspot_id) from e


def upsert_address(
	address_line1: str,
	city: str = "",
	state: str = "",
	country: str = "",
	pincode: str = "",
	link_doctype: str = "",
	link_name: str = "",
) -> str | None:
	"""Create or update an Address linked to *link_doctype* / *link_name*.

	Returns the Address ``name``, or ``None`` if *address_line1* is empty.
	"""
	address_line1 = (address_line1 or "").strip()
	if not address_line1:
		return None

	city, state, country, pincode = ((v or "").strip() for v in (city, state, country, pincode))

	if country and not frappe.db.exists("Country", country):
		frappe.logger(_LOG).warning(
			f"Country '{country}' not found — skipping address for {link_doctype} {link_name}"
		)
		return None

	existing_address = _find_linked_address(link_doctype, link_name)

	if existing_address:
		doc = frappe.get_doc("Address", existing_address)
		doc.address_line1 = address_line1
		for field, value in {"city": city, "state": state, "country": country, "pincode": pincode}.items():
			if value:
				doc.set(field, value)
		doc.save(ignore_permissions=True)
		frappe.logger(_LOG).info(f"Updated Address {doc.name} for {link_doctype} {link_name}")
		return doc.name

	doc = frappe.get_doc(
		{
			"doctype": "Address",
			"address_title": link_name,
			"address_type": "Office",
			"address_line1": address_line1,
			"city": city or "Unknown",
			"state": state,
			"country": country or "United States",
			"pincode": pincode,
			"links": [
				{"link_doctype": link_doctype, "link_name": link_name},
			],
		}
	)
	doc.insert(ignore_permissions=True)
	frappe.logger(_LOG).info(f"Created Address {doc.name} for {link_doctype} {link_name}")

	parent_meta = frappe.get_meta(link_doctype)
	if parent_meta.get_field("address"):
		frappe.db.set_value(link_doctype, link_name, "address", doc.name)

	return doc.name


def _find_linked_address(link_doctype: str, link_name: str) -> str | None:
	"""Find an existing Address linked to the given document via Dynamic Link."""
	if not link_doctype or not link_name:
		return None
	result = frappe.db.get_value(
		"Dynamic Link",
		{"link_doctype": link_doctype, "link_name": link_name, "parenttype": "Address"},
		"parent",
	)
	return result


def bucket_employee_count(count_str: str | None) -> str:
	"""Convert a raw employee count to a Frappe select range."""
	if not count_str:
		return ""
	try:
		count = int(flt(count_str))
	except (ValueError, TypeError):
		return ""
	if count <= 0:
		return ""
	if count <= 10:
		return "1-10"
	if count <= 50:
		return "11-50"
	if count <= 200:
		return "51-200"
	if count <= 500:
		return "201-500"
	if count <= 1000:
		return "501-1000"
	return "1000+"


def set_acting_user(hubspot_user_id: int | str | None = None) -> None:
	"""Set the Frappe session user to the HubSpot integration service account.

	All HubSpot sync operations run as the dedicated ``HUBSPOT_USER`` service
	account so they have consistent, sufficient permissions regardless of
	which HubSpot user triggered the webhook. ``hubspot_user_id`` is accepted
	for backwards compatibility but is no longer used to switch the acting
	user — attribution (e.g. ``doc.owner``, ``doc.assigned_to``) should be
	set explicitly by callers instead of relying on the session user.
	"""
	frappe.set_user(HUBSPOT_USER)
