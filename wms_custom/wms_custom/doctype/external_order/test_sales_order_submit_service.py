from unittest.mock import patch

import frappe
from erpnext.selling.doctype.sales_order.sales_order import SalesOrder
from frappe.utils import nowdate, nowtime

from wms_custom.services.sales_order_service import create_draft_sales_order
from wms_custom.services.sales_order_submit_service import submit_draft_sales_order
from wms_custom.wms_custom.doctype.external_order.test_sales_order_service import (
	TEST_COMPANY,
	TEST_CUSTOMER,
	TEST_DELIVERY_DATE,
	TEST_ORDER_DATE,
	TEST_PRICE_LIST,
	TEST_WAREHOUSE,
	_assert_single_enabled_platform_configuration,
)


TEST_ITEM_PREFIX = "TEST-M4-SUBMIT-"
TEST_ORDER_PREFIX = "M4-SUBMIT-"
TEST_RATE = 100.0


class InjectedSalesOrderSubmitError(Exception):
	pass


def run_sales_order_submit_service_tests():
	"""Run M4.4 regressions plus reserve-stock invariant checks."""
	_assert_single_enabled_platform_configuration()
	results = {
		"sufficient_stock": _test_sufficient_stock(),
		"insufficient_stock": _test_insufficient_stock(),
		"same_item_aggregation": _test_same_item_aggregation(),
		"multi_item_atomicity": _test_multi_item_atomicity(),
		"idempotent_retry": _test_idempotent_retry(),
		"technical_submit_rollback": _test_technical_submit_rollback(),
		"parent_reserve_stock_hard_stop": _test_parent_reserve_stock_hard_stop(),
		"item_reserve_stock_hard_stop": _test_item_reserve_stock_hard_stop(),
	}
	return results


def _test_sufficient_stock():
	item_code = f"{TEST_ITEM_PREFIX}SUFFICIENT"
	order, stock_reconciliations = _prepare_draft_order(
		"SUFFICIENT", [(item_code, 4)], {item_code: 10}
	)
	try:
		bin_before = _get_bin_state(item_code)
		result = submit_draft_sales_order(order.name)
		frappe.db.commit()

		order.reload()
		sales_order = frappe.get_doc("Sales Order", order.internal_sales_order)
		bin_after = _get_bin_state(item_code)
		_assert(sales_order.docstatus == 1, "Sufficient stock must submit the Sales Order")
		_assert(result["submitted_now"], "Expected sufficient stock result to submit now")
		_assert(order.integration_status == "PROCESSING", "Expected External Order PROCESSING")
		_assert(order.current_step == "SALES_ORDER_SUBMITTED", "Expected SALES_ORDER_SUBMITTED")
		_assert(bin_after["actual_qty"] == bin_before["actual_qty"], "Sales Order submission changed actual_qty")
		_assert(
			bin_after["reserved_qty"] == bin_before["reserved_qty"] + 4,
			"Sales Order submission did not reserve the required quantity",
		)
		_assert(
			frappe.db.count("Stock Reservation Entry", {"voucher_no": sales_order.name}) == 0,
			"MVP must not create a Stock Reservation Entry",
		)
		return {
			"sales_order": sales_order.name,
			"docstatus": sales_order.docstatus,
			"bin_before": bin_before,
			"bin_after": bin_after,
			"external_order": _get_external_order_state(order.name),
		}
	finally:
		_cleanup_test_data(order.name, stock_reconciliations)


def _test_insufficient_stock():
	item_code = f"{TEST_ITEM_PREFIX}INSUFFICIENT"
	order, stock_reconciliations = _prepare_draft_order(
		"INSUFFICIENT", [(item_code, 4)], {item_code: 3}
	)
	try:
		bin_before = _get_bin_state(item_code)
		result = submit_draft_sales_order(order.name)
		frappe.db.commit()

		order.reload()
		sales_order = frappe.get_doc("Sales Order", order.internal_sales_order)
		bin_after = _get_bin_state(item_code)
		_assert(result["hard_stop"], "Insufficient stock must be a hard stop")
		_assert(sales_order.docstatus == 0, "Insufficient stock must retain the Draft Sales Order")
		_assert(bin_after == bin_before, "Insufficient stock must not change Bin quantities")
		_assert(order.integration_status == "FAILED", "Expected External Order FAILED")
		_assert(order.current_step == "SALES_ORDER_CREATED", "Draft Sales Order step must be retained")
		_assert("required 4.0, available 3.0" in order.failure_reason, "Failure reason lacks stock quantities")
		return {
			"sales_order": sales_order.name,
			"docstatus": sales_order.docstatus,
			"bin_before": bin_before,
			"bin_after": bin_after,
			"external_order": _get_external_order_state(order.name),
		}
	finally:
		_cleanup_test_data(order.name, stock_reconciliations)


def _test_same_item_aggregation():
	item_code = f"{TEST_ITEM_PREFIX}AGGREGATE"
	order, stock_reconciliations = _prepare_draft_order(
		"AGGREGATE", [(item_code, 3)], {item_code: 5}
	)
	try:
		_append_duplicate_sales_order_item(order.internal_sales_order, qty=3)
		bin_before = _get_bin_state(item_code)
		result = submit_draft_sales_order(order.name)
		frappe.db.commit()

		order.reload()
		sales_order = frappe.get_doc("Sales Order", order.internal_sales_order)
		bin_after = _get_bin_state(item_code)
		_assert(result["hard_stop"], "Aggregated quantity greater than stock must fail")
		_assert(sales_order.docstatus == 0, "Aggregated shortage must not submit the Sales Order")
		_assert(bin_after == bin_before, "Aggregated shortage must not reserve partial stock")
		_assert("required 6.0, available 5.0" in order.failure_reason, "Failure reason lacks aggregated quantity")
		return {"bin_before": bin_before, "bin_after": bin_after, "failure_reason": order.failure_reason}
	finally:
		_cleanup_test_data(order.name, stock_reconciliations)


def _test_multi_item_atomicity():
	item_a = f"{TEST_ITEM_PREFIX}MULTI-A"
	item_b = f"{TEST_ITEM_PREFIX}MULTI-B"
	order, stock_reconciliations = _prepare_draft_order(
		"MULTI", [(item_a, 2), (item_b, 4)], {item_a: 10, item_b: 3}
	)
	try:
		bin_a_before = _get_bin_state(item_a)
		bin_b_before = _get_bin_state(item_b)
		result = submit_draft_sales_order(order.name)
		frappe.db.commit()

		order.reload()
		sales_order = frappe.get_doc("Sales Order", order.internal_sales_order)
		_assert(result["hard_stop"], "One insufficient item must hard stop the whole order")
		_assert(sales_order.docstatus == 0, "Multi-item shortage must retain the whole SO as Draft")
		_assert(_get_bin_state(item_a) == bin_a_before, "Sufficient sibling item was partially reserved")
		_assert(_get_bin_state(item_b) == bin_b_before, "Insufficient item Bin changed")
		return {
			"bin_a": _get_bin_state(item_a),
			"bin_b": _get_bin_state(item_b),
			"failure_reason": order.failure_reason,
		}
	finally:
		_cleanup_test_data(order.name, stock_reconciliations)


def _test_idempotent_retry():
	item_code = f"{TEST_ITEM_PREFIX}IDEMPOTENT"
	order, stock_reconciliations = _prepare_draft_order(
		"IDEMPOTENT", [(item_code, 4)], {item_code: 10}
	)
	try:
		first_result = submit_draft_sales_order(order.name)
		frappe.db.commit()
		order.reload()
		first_sales_order = order.internal_sales_order
		bin_after_first_submit = _get_bin_state(item_code)

		second_result = submit_draft_sales_order(order.name)
		frappe.db.commit()
		order.reload()
		bin_after_retry = _get_bin_state(item_code)
		_assert(first_result["submitted_now"], "Initial submission did not submit")
		_assert(second_result["idempotent"], "Submitted Sales Order retry was not idempotent")
		_assert(order.internal_sales_order == first_sales_order, "Retry changed the linked Sales Order")
		_assert(bin_after_retry == bin_after_first_submit, "Retry changed reserved_qty a second time")
		return {
			"sales_order": first_sales_order,
			"bin_after_first_submit": bin_after_first_submit,
			"bin_after_retry": bin_after_retry,
		}
	finally:
		_cleanup_test_data(order.name, stock_reconciliations)


def _test_technical_submit_rollback():
	item_code = f"{TEST_ITEM_PREFIX}ROLLBACK"
	order, stock_reconciliations = _prepare_draft_order(
		"ROLLBACK", [(item_code, 4)], {item_code: 10}
	)
	try:
		baseline_order = _get_external_order_state(order.name)
		baseline_bin = _get_bin_state(item_code)
		original_update_reserved_qty = SalesOrder.update_reserved_qty

		def update_reserved_qty_then_fail(sales_order):
			original_update_reserved_qty(sales_order)
			raise InjectedSalesOrderSubmitError("injected failure after ERPNext reserved_qty update")

		with patch.object(SalesOrder, "update_reserved_qty", new=update_reserved_qty_then_fail):
			try:
				submit_draft_sales_order(order.name)
			except InjectedSalesOrderSubmitError as exc:
				exception_message = str(exc)
			else:
				raise AssertionError("Expected injected Sales Order submit failure")

		frappe.db.rollback()
		persisted_order = _get_external_order_state(order.name)
		persisted_bin = _get_bin_state(item_code)
		persisted_sales_order = frappe.get_doc("Sales Order", baseline_order["internal_sales_order"])
		_assert(persisted_sales_order.docstatus == 0, "Technical failure left Sales Order submitted")
		_assert(persisted_bin == baseline_bin, "Technical failure left a Bin reservation")
		_assert(persisted_order == baseline_order, "Technical failure partially updated External Order")
		return {
			"exception_type": "InjectedSalesOrderSubmitError",
			"exception_message": exception_message,
			"sales_order_docstatus_after_rollback": persisted_sales_order.docstatus,
			"bin_after_rollback": persisted_bin,
			"external_order_after_rollback": persisted_order,
		}
	finally:
		_cleanup_test_data(order.name, stock_reconciliations)


def _test_parent_reserve_stock_hard_stop():
	return _test_reserve_stock_hard_stop("RESERVE-PARENT", parent_reserve_stock=1)


def _test_item_reserve_stock_hard_stop():
	return _test_reserve_stock_hard_stop("RESERVE-ITEM", item_reserve_stock=1)


def _test_reserve_stock_hard_stop(suffix, parent_reserve_stock=0, item_reserve_stock=0):
	item_code = f"{TEST_ITEM_PREFIX}{suffix}"
	order, stock_reconciliations = _prepare_draft_order(suffix, [(item_code, 4)], {item_code: 10})
	try:
		sales_order = frappe.get_doc("Sales Order", order.internal_sales_order)
		if parent_reserve_stock:
			frappe.db.set_value(
				"Sales Order", sales_order.name, "reserve_stock", parent_reserve_stock, update_modified=False
			)
		if item_reserve_stock:
			frappe.db.set_value(
				"Sales Order Item",
				sales_order.items[0].name,
				"reserve_stock",
				item_reserve_stock,
				update_modified=False,
			)
		frappe.db.commit()
		frappe.clear_document_cache("Sales Order", sales_order.name)

		bin_before = _get_bin_state(item_code)
		with patch(
			"wms_custom.services.sales_order_submit_service._lock_bins",
			side_effect=AssertionError("reserve_stock hard stop reached Bin locking"),
		) as lock_bins:
			result = submit_draft_sales_order(order.name)
		frappe.db.commit()

		order.reload()
		sales_order.reload()
		bin_after = _get_bin_state(item_code)
		_assert(result["hard_stop"], "Non-zero reserve_stock must hard stop submission")
		_assert(lock_bins.call_count == 0, "Non-zero reserve_stock must stop before Bin locking")
		_assert(sales_order.docstatus == 0, "reserve_stock hard stop must retain Draft Sales Order")
		_assert(bin_after == bin_before, "reserve_stock hard stop changed Bin quantities")
		_assert(order.integration_status == "FAILED", "reserve_stock hard stop must mark External Order FAILED")
		_assert(
			order.current_step == "SALES_ORDER_CREATED",
			"reserve_stock hard stop must retain SALES_ORDER_CREATED",
		)
		_assert("must have reserve_stock = 0" in order.failure_reason, "Missing reserve_stock failure reason")
		_assert(
			frappe.db.count("Stock Reservation Entry", {"voucher_no": sales_order.name}) == 0,
			"reserve_stock hard stop must not create a Stock Reservation Entry",
		)
		_assert(
			sales_order.reserve_stock == parent_reserve_stock,
			"Submit service silently changed Sales Order.reserve_stock",
		)
		_assert(
			sales_order.items[0].reserve_stock == item_reserve_stock,
			"Submit service silently changed Sales Order Item.reserve_stock",
		)
		return {
			"sales_order": sales_order.name,
			"docstatus": sales_order.docstatus,
			"parent_reserve_stock": sales_order.reserve_stock,
			"item_reserve_stock": sales_order.items[0].reserve_stock,
			"bin_before": bin_before,
			"bin_after": bin_after,
			"stock_reservation_entry_count": 0,
			"external_order": _get_external_order_state(order.name),
		}
	finally:
		_cleanup_test_data(order.name, stock_reconciliations)


def _prepare_draft_order(suffix, lines, stock_by_item):
	_assert_single_enabled_platform_configuration()
	for item_code in stock_by_item:
		_ensure_stock_item(item_code)

	_cleanup_external_orders_by_external_id(f"{TEST_ORDER_PREFIX}{suffix}")
	_cleanup_test_stock_reconciliations(stock_by_item)
	stock_reconciliations = []
	for item_code, qty in stock_by_item.items():
		stock_reconciliation = _create_test_stock_reconciliation(item_code, qty)
		stock_reconciliations.append(stock_reconciliation.name)
		frappe.db.commit()

	order = frappe.get_doc(
		{
			"doctype": "External Order",
			"platform": "Shopee",
			"external_order_id": f"{TEST_ORDER_PREFIX}{suffix}",
			"external_status": "READY",
			"order_date": TEST_ORDER_DATE,
			"delivery_date": TEST_DELIVERY_DATE,
			"integration_status": "PROCESSING",
			"current_step": "MAPPED",
			"items": [
				{
					"platform_product_id": f"TEST-{idx}",
					"platform_variant_id": f"TEST-{idx}",
					"quantity": qty,
					"unit_price": TEST_RATE,
					"mapped_item": item_code,
					"mapping_status": "MAPPED",
				}
				for idx, (item_code, qty) in enumerate(lines, start=1)
			],
		}
	)
	try:
		order.insert(ignore_permissions=True)
		frappe.db.commit()
		create_draft_sales_order(order.name)
		frappe.db.commit()
		order.reload()
		if order.current_step != "SALES_ORDER_CREATED":
			raise AssertionError("Test fixture did not create a Draft Sales Order")
	except Exception:
		_cleanup_test_data(order.name, stock_reconciliations)
		raise

	return order, stock_reconciliations


def _ensure_stock_item(item_code):
	if frappe.db.exists("Item", item_code):
		return

	frappe.get_doc(
		{
			"doctype": "Item",
			"item_code": item_code,
			"item_name": item_code,
			"item_group": "Products",
			"stock_uom": "Nos",
			"is_stock_item": 1,
		}
	).insert(ignore_permissions=True)
	frappe.db.commit()


def _create_test_stock_reconciliation(item_code, qty):
	stock_adjustment_account = frappe.get_cached_value("Company", TEST_COMPANY, "stock_adjustment_account")
	if not stock_adjustment_account:
		stock_adjustment_account = frappe.db.get_value(
			"Account", {"account_type": "Stock Adjustment", "company": TEST_COMPANY}, "name"
		)
	if not stock_adjustment_account:
		stock_adjustment_account = frappe.db.get_value(
			"Account", {"account_type": "Temporary", "company": TEST_COMPANY}, "name"
		)
	if not stock_adjustment_account:
		raise AssertionError("Test Company has no Stock Adjustment or Temporary account")

	cost_center = frappe.get_cached_value("Company", TEST_COMPANY, "cost_center")
	if not cost_center:
		raise AssertionError("Test Company has no default cost center")

	stock_reconciliation = frappe.new_doc("Stock Reconciliation")
	stock_reconciliation.purpose = "Stock Reconciliation"
	stock_reconciliation.posting_date = nowdate()
	stock_reconciliation.posting_time = nowtime()
	stock_reconciliation.set_posting_time = 1
	stock_reconciliation.company = TEST_COMPANY
	stock_reconciliation.expense_account = stock_adjustment_account
	stock_reconciliation.cost_center = cost_center
	stock_reconciliation.append(
		"items",
		{
			"item_code": item_code,
			"warehouse": TEST_WAREHOUSE,
			"qty": qty,
			"valuation_rate": TEST_RATE,
			"reconcile_all_serial_batch": 1,
		},
	)
	stock_reconciliation.insert(ignore_permissions=True)
	stock_reconciliation.submit()
	return stock_reconciliation


def _get_bin_state(item_code):
	bin_state = frappe.db.get_value(
		"Bin", {"item_code": item_code, "warehouse": TEST_WAREHOUSE}, ["actual_qty", "reserved_qty"], as_dict=True
	)
	if not bin_state:
		raise AssertionError(f"Expected Bin for {item_code} at {TEST_WAREHOUSE}")
	return {"actual_qty": float(bin_state.actual_qty), "reserved_qty": float(bin_state.reserved_qty)}


def _append_duplicate_sales_order_item(sales_order_name, qty):
	sales_order = frappe.get_doc("Sales Order", sales_order_name)
	if len(sales_order.items) != 1:
		raise AssertionError("Expected a one-line Sales Order before adding the aggregation fixture")

	item = sales_order.items[0]
	duplicate = frappe.copy_doc(item)
	duplicate.parent = sales_order.name
	duplicate.parenttype = "Sales Order"
	duplicate.parentfield = "items"
	duplicate.idx = 2
	duplicate.qty = qty
	duplicate.stock_qty = qty
	duplicate.amount = qty * item.rate
	duplicate.base_amount = qty * item.base_rate
	duplicate.insert(ignore_permissions=True)
	frappe.db.commit()


def _get_external_order_state(order_name):
	state = frappe.db.get_value(
		"External Order",
		order_name,
		["internal_sales_order", "integration_status", "current_step", "failure_reason"],
		as_dict=True,
	)
	if not state:
		raise AssertionError(f"External Order {order_name} is missing")
	return dict(state)


def _cleanup_test_data(order_name, stock_reconciliation_names=None):
	frappe.db.rollback()
	if frappe.db.exists("External Order", order_name):
		order = frappe.get_doc("External Order", order_name)
		if order.internal_sales_order and frappe.db.exists("Sales Order", order.internal_sales_order):
			sales_order = frappe.get_doc("Sales Order", order.internal_sales_order)
			if sales_order.docstatus == 1:
				sales_order.cancel()
			frappe.delete_doc("Sales Order", sales_order.name, ignore_permissions=True, force=1)
		frappe.delete_doc("External Order", order.name, ignore_permissions=True, force=1)
		frappe.db.commit()

	for stock_reconciliation_name in stock_reconciliation_names or []:
		if not frappe.db.exists("Stock Reconciliation", stock_reconciliation_name):
			continue
		stock_reconciliation = frappe.get_doc("Stock Reconciliation", stock_reconciliation_name)
		if stock_reconciliation.docstatus == 1:
			stock_reconciliation.cancel()
		frappe.delete_doc("Stock Reconciliation", stock_reconciliation.name, ignore_permissions=True, force=1)
		frappe.db.commit()


def _cleanup_external_orders_by_external_id(external_order_id):
	for order_name in frappe.get_all(
		"External Order", filters={"external_order_id": external_order_id}, pluck="name"
	):
		_cleanup_test_data(order_name)


def _cleanup_test_stock_reconciliations(stock_by_item):
	item_codes = list(stock_by_item)
	if not item_codes:
		return

	placeholders = ", ".join(["%s"] * len(item_codes))
	rows = frappe.db.sql(
		f"""
		SELECT DISTINCT parent
		FROM `tabStock Reconciliation Item`
		WHERE parenttype = 'Stock Reconciliation' AND item_code IN ({placeholders})
		ORDER BY parent DESC
		""",
		item_codes,
		as_dict=True,
	)
	for row in rows:
		stock_reconciliation = frappe.get_doc("Stock Reconciliation", row.parent)
		if stock_reconciliation.docstatus == 1:
			stock_reconciliation.cancel()
		frappe.delete_doc("Stock Reconciliation", stock_reconciliation.name, ignore_permissions=True, force=1)
	frappe.db.commit()


def _assert(condition, message):
	if not condition:
		raise AssertionError(message)
