"""M4.5 verification for one Bin row contested by two independent DB sessions."""

import threading
from unittest.mock import patch

import frappe
from erpnext.selling.doctype.sales_order.sales_order import SalesOrder

from wms_custom.services import sales_order_submit_service
from wms_custom.services.sales_order_submit_service import SAFETY_STOCK, submit_draft_sales_order
from wms_custom.wms_custom.doctype.external_order.test_sales_order_service import (
	TEST_WAREHOUSE,
	_assert_single_enabled_platform_configuration,
)
from wms_custom.wms_custom.doctype.external_order.test_sales_order_submit_service import (
	_cleanup_test_data,
	_get_bin_state,
	_get_external_order_state,
	_prepare_draft_order,
)


TEST_ITEM_CODE = "TEST-M45-CONCURRENT-STOCK"
TEST_QTY = 4
TEST_ACTUAL_QTY = 5


def run_concurrent_order_overselling_verification():
	"""Verify M4.4's one-Bin locking invariant using two MariaDB sessions.

	The function returns NEEDS_FIX, rather than hiding an unexpected lock topology,
	when the second worker cannot reach the Bin lock while the first worker holds it.
	"""
	_assert_single_enabled_platform_configuration()
	order_a, stock_reconciliations = _prepare_draft_order(
		"M45-CONCURRENCY-A", [(TEST_ITEM_CODE, TEST_QTY)], {TEST_ITEM_CODE: TEST_ACTUAL_QTY}
	)
	order_b, _ = _prepare_draft_order("M45-CONCURRENCY-B", [(TEST_ITEM_CODE, TEST_QTY)], {})

	site_name = frappe.local.site
	sites_path = frappe.local.sites_path
	a_start_service = threading.Event()
	b_start_service = threading.Event()
	a_connection_ready = threading.Event()
	b_connection_ready = threading.Event()
	a_ready_to_submit = threading.Event()
	b_started_bin_select = threading.Event()
	a_allow_submit = threading.Event()
	a_finished = threading.Event()
	b_finished = threading.Event()
	a_worker = {}
	b_worker = {}
	a_thread = None
	b_thread = None
	original_submit = SalesOrder.submit
	original_lock_bins = sales_order_submit_service._lock_bins

	def snapshot_locked_bins(locked_bins):
		snapshot = {}
		for (item_code, warehouse), bin_row in locked_bins.items():
			actual_qty = float(bin_row.actual_qty) if bin_row else 0.0
			reserved_qty = float(bin_row.reserved_qty) if bin_row else 0.0
			snapshot[f"{item_code} / {warehouse}"] = {
				"actual_qty": actual_qty,
				"reserved_qty": reserved_qty,
				"available_qty": actual_qty - reserved_qty - SAFETY_STOCK,
			}
		return snapshot

	def trace_bin_lock(required_qty_by_bin):
		worker_name = threading.current_thread().name
		if worker_name == "m45-submit-b":
			# The next operation is the service's actual SELECT ... FOR UPDATE.
			b_started_bin_select.set()
		locked_bins = original_lock_bins(required_qty_by_bin)
		if worker_name == "m45-submit-a":
			a_worker["bin_after_lock"] = snapshot_locked_bins(locked_bins)
		elif worker_name == "m45-submit-b":
			b_worker["bin_after_lock"] = snapshot_locked_bins(locked_bins)
		return locked_bins

	def pause_a_before_submit(sales_order, *args, **kwargs):
		if threading.current_thread().name == "m45-submit-a":
			a_ready_to_submit.set()
			if not a_allow_submit.wait(15):
				raise AssertionError("M4.5 test did not release worker A for submit")
		return original_submit(sales_order, *args, **kwargs)

	def run_worker(order_name, worker, connection_ready, start_service, finished):
		try:
			frappe.init(site_name, sites_path=sites_path)
			frappe.connect()
			frappe.db.begin()
			worker["connection_id"] = int(frappe.db.sql("SELECT CONNECTION_ID()")[0][0])
			worker["autocommit"] = int(frappe.db.sql("SELECT @@autocommit")[0][0])
			worker["transaction_started"] = True
			connection_ready.set()
			if not start_service.wait(15):
				raise AssertionError("M4.5 test did not start the worker service")
			worker["service_result"] = submit_draft_sales_order(order_name)
			frappe.db.commit()
			worker["committed"] = True
		except Exception as exc:
			worker["exception"] = repr(exc)
			frappe.db.rollback()
		finally:
			finished.set()
			frappe.destroy()

	try:
		with patch.object(sales_order_submit_service, "_lock_bins", new=trace_bin_lock):
			with patch.object(SalesOrder, "submit", new=pause_a_before_submit):
				a_thread = threading.Thread(
					target=run_worker,
					args=(order_a.name, a_worker, a_connection_ready, a_start_service, a_finished),
					name="m45-submit-a",
					daemon=True,
				)
				a_thread.start()
				_assert(a_connection_ready.wait(15), "Worker A did not establish its DB connection")
				a_start_service.set()
				_assert(a_ready_to_submit.wait(15), "Worker A did not lock the Bin before submit")

				b_thread = threading.Thread(
					target=run_worker,
					args=(order_b.name, b_worker, b_connection_ready, b_start_service, b_finished),
					name="m45-submit-b",
					daemon=True,
				)
				b_thread.start()
				_assert(b_connection_ready.wait(15), "Worker B did not establish its DB connection")
				_assert(
					a_worker["connection_id"] != b_worker["connection_id"],
					"Workers A and B unexpectedly share one MariaDB session",
				)
				b_start_service.set()

				b_reached_bin_while_a_locked = b_started_bin_select.wait(10)
				b_blocked_on_bin = b_reached_bin_while_a_locked and not b_finished.wait(0)
				a_allow_submit.set()
				_assert(a_finished.wait(20), "Worker A did not finish after the submit release")
				_assert(b_finished.wait(20), "Worker B did not finish after worker A committed")

		result = _collect_result_from_fresh_connection(
			order_a,
			order_b,
			a_worker,
			b_worker,
			b_reached_bin_while_a_locked,
			b_blocked_on_bin,
		)
		return result
	finally:
		a_allow_submit.set()
		if a_thread:
			a_thread.join(timeout=20)
		if b_thread:
			b_thread.join(timeout=20)
		_cleanup_test_data(order_a.name, stock_reconciliations)
		_cleanup_test_data(order_b.name)



def _collect_result_from_fresh_connection(*args):
	"""Read final persisted state outside the fixture connection's read snapshot."""
	current_db = frappe.local.db
	observer_db = None
	try:
		frappe.connect()
		observer_db = frappe.local.db
		return _collect_result(*args)
	finally:
		if observer_db:
			observer_db.close()
		frappe.local.db = current_db

def _collect_result(order_a, order_b, a_worker, b_worker, b_reached_bin_while_a_locked, b_blocked_on_bin):
	bin_final = _get_bin_state(TEST_ITEM_CODE)
	sales_order_a = frappe.get_doc("Sales Order", order_a.internal_sales_order)
	sales_order_b = frappe.get_doc("Sales Order", order_b.internal_sales_order)
	external_order_a = _get_external_order_state(order_a.name)
	external_order_b = _get_external_order_state(order_b.name)
	sales_order_names = [sales_order_a.name, sales_order_b.name]
	sre_count = frappe.db.count("Stock Reservation Entry", {"voucher_no": ["in", sales_order_names]})
	stock_ledger_count = frappe.db.count("Stock Ledger Entry", {"voucher_no": ["in", sales_order_names]})
	delivery_note_count = frappe.db.count("Delivery Note Item", {"against_sales_order": ["in", sales_order_names]})

	submitted_sales_orders = [sales_order for sales_order in (sales_order_a, sales_order_b) if sales_order.docstatus == 1]
	draft_sales_orders = [sales_order for sales_order in (sales_order_a, sales_order_b) if sales_order.docstatus == 0]
	result = {
		"status": "NEEDS_FIX",
		"connections": {"a": a_worker, "b": b_worker},
		"b_reached_bin_while_a_locked": b_reached_bin_while_a_locked,
		"b_blocked_on_bin": b_blocked_on_bin,
		"sales_orders": {
			sales_order_a.name: sales_order_a.docstatus,
			sales_order_b.name: sales_order_b.docstatus,
		},
		"external_orders": {order_a.name: external_order_a, order_b.name: external_order_b},
		"bin_final": bin_final,
		"stock_reservation_entry_count": sre_count,
		"stock_ledger_entry_count": stock_ledger_count,
		"delivery_note_count": delivery_note_count,
	}

	if "exception" in a_worker or "exception" in b_worker:
		result["reason"] = "A worker raised a technical exception."
		return result
	if not b_reached_bin_while_a_locked:
		result["reason"] = "Worker B was blocked before reaching the Bin SELECT ... FOR UPDATE call."
		return result
	if not b_blocked_on_bin:
		result["reason"] = "Worker B did not remain blocked while worker A held the Bin lock."
		return result

	successful_external_orders = [
		external_order
		for external_order in (external_order_a, external_order_b)
		if external_order["integration_status"] == "PROCESSING"
		and external_order["current_step"] == "SALES_ORDER_SUBMITTED"
	]
	failed_external_orders = [
		external_order
		for external_order in (external_order_a, external_order_b)
		if external_order["integration_status"] == "FAILED"
		and external_order["current_step"] == "SALES_ORDER_CREATED"
		and external_order["failure_reason"]
	]
	if (
		len(submitted_sales_orders) == 1
		and len(draft_sales_orders) == 1
		and len(successful_external_orders) == 1
		and len(failed_external_orders) == 1
		and bin_final == {"actual_qty": 5.0, "reserved_qty": 4.0}
		and sre_count == 0
		and stock_ledger_count == 0
		and delivery_note_count == 0
	):
		result["status"] = "PASS"
		result["reason"] = "One submitted order reserved the Bin; the second re-read reserved_qty=4 and hard stopped."
	else:
		result["reason"] = "Final persisted state does not satisfy the M4.5 invariant."

	return result


def _assert(condition, message):
	if not condition:
		raise AssertionError(message)
