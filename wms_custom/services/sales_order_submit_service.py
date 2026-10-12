"""Safe submission of mapped External Orders into ERPNext Sales Orders."""

import frappe
from frappe.utils import flt


SAFETY_STOCK = 0
PROCESSING = "PROCESSING"
FAILED = "FAILED"
SALES_ORDER_CREATED = "SALES_ORDER_CREATED"
SALES_ORDER_SUBMITTED = "SALES_ORDER_SUBMITTED"
MAPPED = "MAPPED"


def submit_draft_sales_order(external_order_name):
	"""Submit one mapped Draft Sales Order after locking its required Bin rows.

	Business hard stops are persisted on the External Order and returned to the caller.
	Unexpected technical exceptions intentionally propagate so Frappe rolls back the
	entire transaction, including any Sales Order or Bin changes made by submit().
	"""
	external_order = _get_external_order_for_update(external_order_name)

	failure_reason = _validate_external_order_identity(external_order)
	if failure_reason:
		return _record_business_failure(external_order, failure_reason)

	sales_order, failure_reason = _get_linked_sales_order_for_update(external_order)
	if failure_reason:
		return _record_business_failure(external_order, failure_reason)

	if sales_order.docstatus == 1:
		_mark_submission_success(external_order, sales_order.name)
		return _result(external_order, sales_order.name, idempotent=True)

	if sales_order.docstatus != 0:
		return _record_business_failure(
			external_order,
			f"Linked Sales Order {sales_order.name} is cancelled and cannot be submitted.",
			sales_order.name,
		)

	failure_reason = _validate_reserve_stock_invariant(sales_order)
	if failure_reason:
		return _record_business_failure(external_order, failure_reason, sales_order.name)

	failure_reason = _validate_sales_order_links(sales_order)
	if failure_reason:
		return _record_business_failure(external_order, failure_reason, sales_order.name)

	failure_reason = _validate_submit_preconditions(external_order)
	if failure_reason:
		return _record_business_failure(external_order, failure_reason, sales_order.name)

	required_qty_by_bin, failure_reason = _get_stock_requirements(sales_order)
	if failure_reason:
		return _record_business_failure(external_order, failure_reason, sales_order.name)

	locked_bins = _lock_bins(required_qty_by_bin)
	insufficient_bins = _get_insufficient_bins(required_qty_by_bin, locked_bins)
	if insufficient_bins:
		return _record_business_failure(
			external_order,
			_format_insufficient_stock_reason(insufficient_bins),
			sales_order.name,
		)

	# ERPNext owns reserved_qty updates during Sales Order submission.
	sales_order.submit()
	_mark_submission_success(external_order, sales_order.name)
	return _result(external_order, sales_order.name, submitted_now=True)


def _get_external_order_for_update(external_order_name):
	rows = frappe.db.sql(
		"""
		SELECT name
		FROM `tabExternal Order`
		WHERE name = %s
		FOR UPDATE
		""",
		external_order_name,
		as_dict=True,
	)
	if not rows:
		raise frappe.DoesNotExistError(f"External Order {external_order_name} does not exist.")

	return frappe.get_doc("External Order", external_order_name)


def _validate_external_order_identity(external_order):
	if not external_order.platform or not external_order.external_order_id:
		return "External Order must have both platform and external_order_id."

	matching_orders = frappe.db.sql(
		"""
		SELECT name
		FROM `tabExternal Order`
		WHERE platform = %s AND external_order_id = %s
		""",
		(external_order.platform, external_order.external_order_id),
		as_dict=True,
	)
	matching_names = {order.name for order in matching_orders}
	if matching_names != {external_order.name}:
		return (
			"External Order identity conflict for "
			f"{external_order.platform} / {external_order.external_order_id}."
		)

	return None


def _get_linked_sales_order_for_update(external_order):
	if not external_order.internal_sales_order:
		return None, "External Order has no linked Sales Order."

	rows = frappe.db.sql(
		"""
		SELECT name
		FROM `tabSales Order`
		WHERE name = %s
		FOR UPDATE
		""",
		external_order.internal_sales_order,
		as_dict=True,
	)
	if not rows:
		return None, f"Linked Sales Order {external_order.internal_sales_order} no longer exists."

	return frappe.get_doc("Sales Order", external_order.internal_sales_order), None


def _validate_submit_preconditions(external_order):
	if external_order.integration_status != PROCESSING:
		return f"External Order integration_status must be {PROCESSING}."
	if external_order.current_step != SALES_ORDER_CREATED:
		return f"External Order current_step must be {SALES_ORDER_CREATED}."
	if not external_order.items:
		return "External Order must contain at least one line."

	for line in external_order.items:
		if line.mapping_status != MAPPED or not line.mapped_item:
			return f"External Order line {line.idx} is not mapped to an Item."

	return None


def _validate_reserve_stock_invariant(sales_order):
	if flt(sales_order.reserve_stock):
		return f"Linked Sales Order {sales_order.name} must have reserve_stock = 0."

	for item in sales_order.items:
		if flt(item.reserve_stock):
			return (
				f"Sales Order Item {item.idx} ({item.item_code or '(missing)'}) "
				"must have reserve_stock = 0."
			)

	return None


def _validate_sales_order_links(sales_order):
	if not sales_order.customer:
		return "Linked Sales Order has no Customer."
	customer = frappe.db.get_value("Customer", sales_order.customer, ["disabled"], as_dict=True)
	if not customer or customer.disabled:
		return f"Customer {sales_order.customer} is missing or disabled."

	if not sales_order.company or not frappe.db.exists("Company", sales_order.company):
		return f"Company {sales_order.company or '(missing)'} is invalid."

	return None


def _get_stock_requirements(sales_order):
	required_qty_by_bin = {}
	for item in sales_order.items:
		failure_reason = _validate_sales_order_item(item, sales_order.company)
		if failure_reason:
			return None, failure_reason

		key = (item.item_code, item.warehouse)
		required_qty_by_bin[key] = required_qty_by_bin.get(key, 0) + flt(item.stock_qty)

	return required_qty_by_bin, None


def _validate_sales_order_item(item, company):
	if not item.item_code:
		return f"Sales Order Item {item.idx} has no item_code."
	if not item.warehouse:
		return f"Sales Order Item {item.idx} has no warehouse."
	if flt(item.stock_qty) <= 0:
		return f"Sales Order Item {item.idx} must have a positive stock_qty."

	item_details = frappe.db.get_value("Item", item.item_code, ["disabled", "is_stock_item"], as_dict=True)
	if not item_details or item_details.disabled:
		return f"Item {item.item_code} is missing or disabled."
	if not item_details.is_stock_item:
		return f"Item {item.item_code} is not a stock item."

	warehouse_details = frappe.db.get_value(
		"Warehouse", item.warehouse, ["disabled", "is_group", "company"], as_dict=True
	)
	if not warehouse_details or warehouse_details.disabled or warehouse_details.is_group:
		return f"Warehouse {item.warehouse} is missing, disabled, or a group warehouse."
	if warehouse_details.company != company:
		return f"Warehouse {item.warehouse} does not belong to Sales Order company {company}."

	return None


def _lock_bins(required_qty_by_bin):
	"""Lock existing Bin rows in a deterministic order for this transaction."""
	locked_bins = {}
	for item_code, warehouse in sorted(required_qty_by_bin):
		rows = frappe.db.sql(
			"""
			SELECT name, item_code, warehouse, actual_qty, reserved_qty
			FROM `tabBin`
			WHERE item_code = %s AND warehouse = %s
			FOR UPDATE
			""",
			(item_code, warehouse),
			as_dict=True,
		)
		locked_bins[(item_code, warehouse)] = rows[0] if rows else None

	return locked_bins


def _get_insufficient_bins(required_qty_by_bin, locked_bins):
	insufficient_bins = []
	for key in sorted(required_qty_by_bin):
		item_code, warehouse = key
		bin_row = locked_bins[key]
		actual_qty = flt(bin_row.actual_qty) if bin_row else 0
		reserved_qty = flt(bin_row.reserved_qty) if bin_row else 0
		available_qty = actual_qty - reserved_qty - SAFETY_STOCK
		required_qty = flt(required_qty_by_bin[key])
		if required_qty > available_qty:
			insufficient_bins.append(
				{
					"item_code": item_code,
					"warehouse": warehouse,
					"required_qty": required_qty,
					"available_qty": available_qty,
				}
			)

	return insufficient_bins


def _format_insufficient_stock_reason(insufficient_bins):
	return "; ".join(
		"Insufficient stock for {item_code} at {warehouse}: required {required_qty}, available {available_qty}.".format(
			**insufficient_bin
		)
		for insufficient_bin in insufficient_bins
	)


def _record_business_failure(external_order, failure_reason, sales_order_name=None):
	external_order.integration_status = FAILED
	external_order.current_step = SALES_ORDER_CREATED
	external_order.failure_reason = failure_reason
	external_order.save(ignore_permissions=True)
	return _result(external_order, sales_order_name, hard_stop=True, failure_reason=failure_reason)


def _mark_submission_success(external_order, sales_order_name):
	external_order.integration_status = PROCESSING
	external_order.current_step = SALES_ORDER_SUBMITTED
	external_order.internal_sales_order = sales_order_name
	external_order.failure_reason = None
	external_order.save(ignore_permissions=True)


def _result(
	external_order,
	sales_order_name=None,
	submitted_now=False,
	idempotent=False,
	hard_stop=False,
	failure_reason=None,
):
	return {
		"external_order": external_order.name,
		"sales_order": sales_order_name or external_order.internal_sales_order,
		"submitted_now": submitted_now,
		"idempotent": idempotent,
		"hard_stop": hard_stop,
		"failure_reason": failure_reason,
	}
