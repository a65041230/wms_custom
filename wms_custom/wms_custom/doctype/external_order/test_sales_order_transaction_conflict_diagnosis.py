"""M4.5.3 diagnosis for MariaDB ER_CHECKREAD during Bin lock competition."""

import threading

import frappe
from erpnext.selling.doctype.sales_order.sales_order import SalesOrder

from wms_custom.services import sales_order_submit_service
from wms_custom.services.sales_order_submit_service import SAFETY_STOCK, submit_draft_sales_order
from wms_custom.wms_custom.doctype.external_order.test_sales_order_service import TEST_WAREHOUSE
from wms_custom.wms_custom.doctype.external_order.test_sales_order_submit_lock_boundaries import (
	_snapshot_locked_bins,
	_wait_for_lock_evidence,
	_with_fresh_connection,
)
from wms_custom.wms_custom.doctype.external_order.test_sales_order_submit_service import (
	_cleanup_test_data,
	_get_bin_state,
	_get_external_order_state,
	_prepare_draft_order,
)


TEST_QTY = 4
TEST_ACTUAL_QTY = 5
RELEVANT_TABLES = (
	"tabExternal Order",
	"tabExternal Order Line",
	"tabSales Order",
	"tabSales Order Item",
	"tabCustomer",
	"tabCompany",
	"tabItem",
	"tabWarehouse",
	"tabBin",
)


def run_m453_transaction_conflict_diagnosis():
	"""Reproduce ER_CHECKREAD three times and retry only in a fresh diagnostic transaction."""
	attempts = [_run_diagnostic_attempt(attempt) for attempt in range(1, 4)]
	reproduced_count = sum(attempt["b_first_transaction"]["error_code"] == 1020 for attempt in attempts)
	fresh_success_count = sum(
		attempt["fresh_b_transaction"]["hard_stop"]
		and attempt["fresh_b_transaction"]["bin_lock_read"]
		== {"actual_qty": 5.0, "reserved_qty": 4.0, "available_qty": 1.0}
		for attempt in attempts
	)
	return {
		"status": "CONFIRMED" if reproduced_count == 3 and fresh_success_count == 3 else "INCONCLUSIVE",
		"reproduced_1020": f"{reproduced_count}/3",
		"fresh_transaction_hard_stop": f"{fresh_success_count}/3",
		"attempts": attempts,
	}


def _run_diagnostic_attempt(attempt):
	item_code = f"TEST-M453-CONFLICT-{attempt}"
	order_a, stock_reconciliations = _prepare_draft_order(
		f"M453-{attempt}-A", [(item_code, TEST_QTY)], {item_code: TEST_ACTUAL_QTY}
	)
	order_b, _ = _prepare_draft_order(f"M453-{attempt}-B", [(item_code, TEST_QTY)], {})

	site_name = frappe.local.site
	sites_path = frappe.local.sites_path
	a_worker = {}
	b_worker = {}
	fresh_b_worker = {}
	workers = {
		f"m453-{attempt}-a": a_worker,
		f"m453-{attempt}-b": b_worker,
		f"m453-{attempt}-fresh-b": fresh_b_worker,
	}
	a_connected = threading.Event()
	b_connected = threading.Event()
	fresh_b_connected = threading.Event()
	a_start = threading.Event()
	b_start = threading.Event()
	fresh_b_start = threading.Event()
	a_entered = threading.Event()
	b_entered = threading.Event()
	fresh_b_entered = threading.Event()
	a_finished = threading.Event()
	b_finished = threading.Event()
	fresh_b_finished = threading.Event()
	a_ready_to_submit = threading.Event()
	a_allow_submit = threading.Event()
	b_started_bin_select = threading.Event()
	a_thread = None
	b_thread = None
	fresh_b_thread = None
	lock_evidence = None
	original_submit = SalesOrder.submit
	original_lock_bins = sales_order_submit_service._lock_bins

	def trace_bin_lock(required_qty_by_bin):
		worker_name = threading.current_thread().name
		worker = workers.get(worker_name)
		if worker_name == f"m453-{attempt}-b":
			b_started_bin_select.set()
		try:
			locked_bins = original_lock_bins(required_qty_by_bin)
		except Exception as exc:
			if worker is not None:
				worker["bin_lock_exception"] = _exception_details(exc)
			raise
		if worker is not None:
			worker["bin_after_lock"] = _snapshot_locked_bins(locked_bins)
		return locked_bins

	def pause_a_before_submit(sales_order, *args, **kwargs):
		if threading.current_thread().name == f"m453-{attempt}-a":
			a_ready_to_submit.set()
			if not a_allow_submit.wait(15):
				raise AssertionError("M4.5.3 did not release worker A")
		return original_submit(sales_order, *args, **kwargs)

	try:
		with _patch_submit_service(trace_bin_lock, pause_a_before_submit):
			a_thread = _start_worker(
				f"m453-{attempt}-a",
				order_a.name,
				a_worker,
				a_connected,
				a_start,
				a_entered,
				a_finished,
				site_name,
				sites_path,
			)
			_assert(a_connected.wait(15), "Worker A did not connect")
			a_start.set()
			_assert(a_ready_to_submit.wait(15), "Worker A did not acquire the Bin lock")

			b_thread = _start_worker(
				f"m453-{attempt}-b",
				order_b.name,
				b_worker,
				b_connected,
				b_start,
				b_entered,
				b_finished,
				site_name,
				sites_path,
			)
			_assert(b_connected.wait(15), "Worker B did not connect")
			_assert(a_worker["connection_id"] != b_worker["connection_id"], "A and B share a session")
			b_start.set()
			_assert(b_entered.wait(15), "Worker B did not enter production service")
			_assert(b_started_bin_select.wait(15), "Worker B did not reach Bin FOR UPDATE")
			lock_evidence = _wait_for_lock_evidence(
				b_worker["connection_id"], a_worker["connection_id"], "tabBin"
			)
			_assert(not b_finished.is_set(), "Worker B was not blocked on the observed Bin lock")

			a_allow_submit.set()
			_assert(a_finished.wait(20), "Worker A did not finish")
			_assert(b_finished.wait(20), "Worker B did not finish after A commit")

			if b_worker.get("exception", {}).get("error_code") == 1020:
				fresh_b_thread = _start_worker(
					f"m453-{attempt}-fresh-b",
					order_b.name,
					fresh_b_worker,
					fresh_b_connected,
					fresh_b_start,
					fresh_b_entered,
					fresh_b_finished,
					site_name,
					sites_path,
				)
				_assert(fresh_b_connected.wait(15), "Fresh B did not connect")
				fresh_b_start.set()
				_assert(fresh_b_entered.wait(15), "Fresh B did not enter production service")
				_assert(fresh_b_finished.wait(20), "Fresh B did not finish")

		return _with_fresh_connection(
			_collect_attempt_result,
			attempt,
			item_code,
			order_a,
			order_b,
			a_worker,
			b_worker,
			fresh_b_worker,
			lock_evidence,
		)
	finally:
		a_allow_submit.set()
		_join(a_thread)
		_join(b_thread)
		_join(fresh_b_thread)
		_cleanup_test_data(order_a.name, stock_reconciliations)
		_cleanup_test_data(order_b.name)


class _patch_submit_service:
	def __init__(self, lock_bins, submit):
		self.lock_bins = lock_bins
		self.submit = submit

	def __enter__(self):
		self.original_lock_bins = sales_order_submit_service._lock_bins
		self.original_submit = SalesOrder.submit
		sales_order_submit_service._lock_bins = self.lock_bins
		SalesOrder.submit = self.submit

	def __exit__(self, exc_type, exc_value, traceback):
		sales_order_submit_service._lock_bins = self.original_lock_bins
		SalesOrder.submit = self.original_submit


def _start_worker(name, order_name, worker, connected, start, entered, finished, site_name, sites_path):
	thread = threading.Thread(
		target=_run_worker,
		args=(order_name, worker, connected, start, entered, finished, site_name, sites_path),
		name=name,
		daemon=True,
	)
	thread.start()
	return thread


def _run_worker(order_name, worker, connected, start, entered, finished, site_name, sites_path):
	try:
		frappe.init(site_name, sites_path=sites_path)
		frappe.connect()
		frappe.db.begin()
		worker["connection_id"] = int(frappe.db.sql("SELECT CONNECTION_ID()")[0][0])
		worker["transaction_isolation"] = frappe.db.sql("SELECT @@SESSION.tx_isolation")[0][0]
		worker["autocommit"] = int(frappe.db.sql("SELECT @@SESSION.autocommit")[0][0])
		worker["sql_trace"] = []
		_install_sql_trace(worker)
		connected.set()
		if not start.wait(15):
			raise AssertionError("M4.5.3 did not start worker service")
		entered.set()
		worker["service_result"] = submit_draft_sales_order(order_name)
		frappe.db.commit()
		worker["committed"] = True
	except Exception as exc:
		worker["exception"] = _exception_details(exc)
		frappe.db.rollback()
		worker["rolled_back"] = True
	finally:
		finished.set()
		frappe.destroy()


def _install_sql_trace(worker):
	original_sql = frappe.db.sql

	def traced_sql(query, *args, **kwargs):
		query_text = " ".join(str(query).split())
		event = None
		if query_text.upper().startswith("SELECT") and any(table in query_text for table in RELEVANT_TABLES):
			event = {
				"sequence": len(worker["sql_trace"]) + 1,
				"read_type": "locking/current" if "FOR UPDATE" in query_text.upper() else "plain/consistent",
				"sql": query_text,
				"values": repr(args[0] if args else kwargs.get("values")),
			}
			worker["sql_trace"].append(event)
		try:
			return original_sql(query, *args, **kwargs)
		except Exception as exc:
			if event is not None:
				event["error"] = _exception_details(exc)
			raise

	frappe.db.sql = traced_sql


def _exception_details(exc):
	root = exc
	while root.__cause__ is not None:
		root = root.__cause__
	root_args = getattr(root, "args", ())
	return {
		"wrapper": type(exc).__name__,
		"wrapper_repr": repr(exc),
		"root_type": type(root).__name__,
		"error_code": root_args[0] if root_args and isinstance(root_args[0], int) else None,
		"error_message": root_args[1] if len(root_args) > 1 else str(root),
	}


def _collect_attempt_result(attempt, item_code, order_a, order_b, a_worker, b_worker, fresh_b_worker, lock_evidence):
	sales_order_a = frappe.get_doc("Sales Order", order_a.internal_sales_order)
	sales_order_b = frappe.get_doc("Sales Order", order_b.internal_sales_order)
	external_order_a = _get_external_order_state(order_a.name)
	external_order_b = _get_external_order_state(order_b.name)
	bin_final = _get_bin_state(item_code)
	bin_key = f"{item_code} / {TEST_WAREHOUSE}"
	fresh_lock_read = fresh_b_worker.get("bin_after_lock", {}).get(bin_key)
	return {
		"attempt": attempt,
		"connections": {
			"a": a_worker.get("connection_id"),
			"b": b_worker.get("connection_id"),
			"observer": lock_evidence.get("observer_connection_id"),
			"fresh_b": fresh_b_worker.get("connection_id"),
		},
		"transaction_isolation": {
			"a": a_worker.get("transaction_isolation"),
			"b": b_worker.get("transaction_isolation"),
			"fresh_b": fresh_b_worker.get("transaction_isolation"),
		},
		"tabbin_wait_evidence": lock_evidence,
		"a_transaction": {
			"committed": a_worker.get("committed", False),
			"bin_lock_read": a_worker.get("bin_after_lock", {}).get(bin_key),
		},
		"b_first_transaction": {
			"rolled_back": b_worker.get("rolled_back", False),
			"error_code": b_worker.get("exception", {}).get("error_code"),
			"exception": b_worker.get("exception"),
			"bin_lock_exception": b_worker.get("bin_lock_exception"),
			"sql_trace": b_worker.get("sql_trace", []),
		},
		"fresh_b_transaction": {
			"committed": fresh_b_worker.get("committed", False),
			"exception": fresh_b_worker.get("exception"),
			"hard_stop": fresh_b_worker.get("service_result", {}).get("hard_stop", False),
			"failure_reason": fresh_b_worker.get("service_result", {}).get("failure_reason"),
			"bin_lock_read": fresh_lock_read,
			"sql_trace": fresh_b_worker.get("sql_trace", []),
		},
		"final_state": {
			"sales_orders": {
				sales_order_a.name: sales_order_a.docstatus,
				sales_order_b.name: sales_order_b.docstatus,
			},
			"external_orders": {
				order_a.name: external_order_a,
				order_b.name: external_order_b,
			},
			"bin": bin_final,
		},
	}


def _join(thread):
	if thread:
		thread.join(timeout=20)


def _assert(condition, message):
	if not condition:
		raise AssertionError(message)
