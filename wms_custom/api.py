"""Synchronous HTTP adapters for WMS business operations."""

import json

import frappe
from frappe.utils import now_datetime

from wms_custom.http_errors import WMSConcurrencyConflict
from wms_custom.services.sales_order_submit_service import submit_draft_sales_order


RETRYABLE_MARIADB_CODES = frozenset({1020, 1213})


@frappe.whitelist(allow_guest=False, methods=["POST"])
def submit_external_order_sales_order(external_order_name):
	"""Submit one External Order's linked Sales Order in the request transaction."""
	external_order_name = _validate_external_order_name(external_order_name)
	frappe.has_permission(
		"External Order",
		ptype="write",
		doc=external_order_name,
		throw=True,
	)

	try:
		service_result = submit_draft_sales_order(external_order_name)
	except frappe.QueryDeadlockError as error:
		database_code = _get_mariadb_error_code(error)
		if database_code not in RETRYABLE_MARIADB_CODES:
			raise

		_log_concurrency_conflict(external_order_name, database_code, error)
		raise WMSConcurrencyConflict(external_order_name) from error

	return _build_business_response(service_result)


def _validate_external_order_name(external_order_name):
	if not isinstance(external_order_name, str) or not external_order_name.strip():
		frappe.throw("external_order_name is required.", frappe.ValidationError)
	return external_order_name.strip()


def _get_mariadb_error_code(error):
	"""Return the numeric code from Frappe's directly chained DB exception."""
	database_error = error.__cause__
	arguments = getattr(database_error, "args", ()) if database_error else ()
	if not arguments or type(arguments[0]) is not int:
		return None
	return arguments[0]


def _log_concurrency_conflict(external_order_name, database_code, error):
	context = {
		"database_code": database_code,
		"exception_class": type(error).__name__,
		"external_order": external_order_name,
		"timestamp": now_datetime().isoformat(),
		"user": frappe.session.user,
	}
	frappe.logger("wms_custom").warning(
		"WMS concurrency conflict %s",
		json.dumps(context, sort_keys=True),
	)


def _build_business_response(service_result):
	if not isinstance(service_result, dict):
		raise RuntimeError("Unexpected Sales Order submission result.")

	if service_result.get("hard_stop"):
		outcome = "BUSINESS_HARD_STOP"
	elif service_result.get("idempotent"):
		outcome = "ALREADY_SUBMITTED"
	elif service_result.get("submitted_now"):
		outcome = "SUBMITTED"
	else:
		raise RuntimeError("Unexpected Sales Order submission result.")

	return {
		"outcome": outcome,
		"retryable": False,
		"external_order": service_result.get("external_order"),
		"sales_order": service_result.get("sales_order"),
		"failure_reason": service_result.get("failure_reason"),
	}
