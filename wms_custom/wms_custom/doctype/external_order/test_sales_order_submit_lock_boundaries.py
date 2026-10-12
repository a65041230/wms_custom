"""M4.5.2 database lock-boundary verification using the production submit service."""

import os
import threading
import time
from unittest.mock import patch

import MySQLdb
import MySQLdb.cursors
import frappe
from erpnext.selling.doctype.sales_order.sales_order import SalesOrder

from wms_custom.identity import EXTERNAL_ORDER_IDENTITY_ERROR_CODE, ExternalOrderIdentityConflict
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


BIN_TEST_ITEM = "TEST-M452-BIN-LOCK"
SAME_EO_TEST_ITEM = "TEST-M452-SAME-EO"
TEST_QTY = 4
TEST_ACTUAL_QTY = 5


def run_m45_2_lock_boundary_verification():
	"""Run the three M4.5.2 production-service lock regressions."""
	_assert_single_enabled_platform_configuration()
	return {
		"bin_concurrency": run_true_bin_lock_concurrency_regression(),
		"same_external_order": run_same_external_order_concurrency_regression(),
		"duplicate_identity": run_duplicate_identity_regression(),
	}


def run_true_bin_lock_concurrency_regression():
	"""Prove two different orders compete on the same Bin record lock."""
	order_a, stock_reconciliations = _prepare_draft_order(
		"M452-BIN-A", [(BIN_TEST_ITEM, TEST_QTY)], {BIN_TEST_ITEM: TEST_ACTUAL_QTY}
	)
	order_b, _ = _prepare_draft_order("M452-BIN-B", [(BIN_TEST_ITEM, TEST_QTY)], {})

	site_name = frappe.local.site
	sites_path = frappe.local.sites_path
	a_start = threading.Event()
	b_start = threading.Event()
	a_connected = threading.Event()
	b_connected = threading.Event()
	a_entered = threading.Event()
	b_entered = threading.Event()
	a_ready_to_submit = threading.Event()
	b_started_bin_select = threading.Event()
	a_allow_submit = threading.Event()
	a_finished = threading.Event()
	b_finished = threading.Event()
	a_worker = {}
	b_worker = {}
	a_thread = None
	b_thread = None
	lock_evidence = None
	original_submit = SalesOrder.submit
	original_lock_bins = sales_order_submit_service._lock_bins

	def trace_bin_lock(required_qty_by_bin):
		worker_name = threading.current_thread().name
		if worker_name == "m452-bin-b":
			b_started_bin_select.set()
		locked_bins = original_lock_bins(required_qty_by_bin)
		if worker_name == "m452-bin-a":
			a_worker["bin_after_lock"] = _snapshot_locked_bins(locked_bins)
		elif worker_name == "m452-bin-b":
			b_worker["bin_after_lock"] = _snapshot_locked_bins(locked_bins)
		return locked_bins

	def pause_a_before_submit(sales_order, *args, **kwargs):
		if threading.current_thread().name == "m452-bin-a":
			a_ready_to_submit.set()
			if not a_allow_submit.wait(15):
				raise AssertionError("M4.5.2 did not release worker A for submit")
		return original_submit(sales_order, *args, **kwargs)

	try:
		with patch.object(sales_order_submit_service, "_lock_bins", new=trace_bin_lock):
			with patch.object(SalesOrder, "submit", new=pause_a_before_submit):
				a_thread = _start_worker_thread(
					"m452-bin-a",
					order_a.name,
					a_worker,
					a_connected,
					a_start,
					a_entered,
					a_finished,
					site_name,
					sites_path,
				)
				_assert(a_connected.wait(15), "Worker A did not establish its DB connection")
				a_start.set()
				_assert(a_ready_to_submit.wait(15), "Worker A did not acquire and read the Bin lock")

				b_thread = _start_worker_thread(
					"m452-bin-b",
					order_b.name,
					b_worker,
					b_connected,
					b_start,
					b_entered,
					b_finished,
					site_name,
					sites_path,
				)
				_assert(b_connected.wait(15), "Worker B did not establish its DB connection")
				_assert(a_worker["connection_id"] != b_worker["connection_id"], "Workers share one DB session")
				b_start.set()
				_assert(b_entered.wait(15), "Worker B did not enter the production service")
				_assert(b_started_bin_select.wait(15), "Worker B did not reach the production Bin lock")
				lock_evidence = _wait_for_lock_evidence(
					b_worker["connection_id"], a_worker["connection_id"], "tabBin"
				)
				_assert(not b_finished.is_set(), "Worker B completed while worker A still held the Bin lock")

				a_allow_submit.set()
				_assert(a_finished.wait(20), "Worker A did not commit after release")
				_assert(b_finished.wait(20), "Worker B did not finish after worker A committed")

		return _with_fresh_connection(
			_collect_bin_concurrency_result, order_a, order_b, a_worker, b_worker, lock_evidence
		)
	finally:
		a_allow_submit.set()
		_join_worker(a_thread)
		_join_worker(b_thread)
		_cleanup_test_data(order_a.name, stock_reconciliations)
		_cleanup_test_data(order_b.name)


def run_same_external_order_concurrency_regression():
	"""Prove one EO primary-key lock serializes two production-service calls."""
	order, stock_reconciliations = _prepare_draft_order(
		"M452-SAME-EO", [(SAME_EO_TEST_ITEM, TEST_QTY)], {SAME_EO_TEST_ITEM: TEST_ACTUAL_QTY}
	)
	site_name = frappe.local.site
	sites_path = frappe.local.sites_path
	a_start = threading.Event()
	b_start = threading.Event()
	a_connected = threading.Event()
	b_connected = threading.Event()
	a_entered = threading.Event()
	b_entered = threading.Event()
	a_ready_to_submit = threading.Event()
	a_allow_submit = threading.Event()
	a_finished = threading.Event()
	b_finished = threading.Event()
	a_worker = {}
	b_worker = {}
	a_thread = None
	b_thread = None
	lock_evidence = None
	original_submit = SalesOrder.submit

	def pause_a_before_submit(sales_order, *args, **kwargs):
		if threading.current_thread().name == "m452-same-eo-a":
			a_ready_to_submit.set()
			if not a_allow_submit.wait(15):
				raise AssertionError("M4.5.2 did not release same-EO worker A")
		return original_submit(sales_order, *args, **kwargs)

	try:
		with patch.object(SalesOrder, "submit", new=pause_a_before_submit):
			a_thread = _start_worker_thread(
				"m452-same-eo-a",
				order.name,
				a_worker,
				a_connected,
				a_start,
				a_entered,
				a_finished,
				site_name,
				sites_path,
			)
			_assert(a_connected.wait(15), "Same-EO worker A did not connect")
			a_start.set()
			_assert(a_ready_to_submit.wait(15), "Same-EO worker A did not reach submit")

			b_thread = _start_worker_thread(
				"m452-same-eo-b",
				order.name,
				b_worker,
				b_connected,
				b_start,
				b_entered,
				b_finished,
				site_name,
				sites_path,
			)
			_assert(b_connected.wait(15), "Same-EO worker B did not connect")
			_assert(a_worker["connection_id"] != b_worker["connection_id"], "Same-EO workers share a DB session")
			b_start.set()
			_assert(b_entered.wait(15), "Same-EO worker B did not enter the production service")
			lock_evidence = _wait_for_lock_evidence(
				b_worker["connection_id"], a_worker["connection_id"], "tabExternal Order", "PRIMARY"
			)
			_assert(order.name in str(lock_evidence["requested_lock_data"]), "Wait was not on the current EO row")
			_assert(not b_finished.is_set(), "Same-EO worker B bypassed the EO row lock")

			a_allow_submit.set()
			_assert(a_finished.wait(20), "Same-EO worker A did not commit")
			_assert(b_finished.wait(20), "Same-EO worker B did not finish after A committed")

		return _with_fresh_connection(
			_collect_same_external_order_result, order, a_worker, b_worker, lock_evidence
		)
	finally:
		a_allow_submit.set()
		_join_worker(a_thread)
		_join_worker(b_thread)
		_cleanup_test_data(order.name, stock_reconciliations)


def run_duplicate_identity_regression():
	"""Verify identity hardening rejects a second row before submit can start."""
	order, stock_reconciliations = _prepare_draft_order(
		"M452-DUPLICATE", [(BIN_TEST_ITEM, 1)], {BIN_TEST_ITEM: TEST_ACTUAL_QTY}
	)
	try:
		bin_before = _get_bin_state(BIN_TEST_ITEM)
		conflict = None
		try:
			frappe.get_doc(
				{
					"doctype": "External Order",
					"platform": order.platform,
					"external_order_id": order.external_order_id,
					"integration_status": "RECEIVED",
					"current_step": "RECEIVED",
				}
			).insert(ignore_permissions=True)
		except ExternalOrderIdentityConflict as error:
			conflict = error

		_assert(conflict is not None, "Duplicate identity creation unexpectedly succeeded")
		_assert(conflict.error_code == EXTERNAL_ORDER_IDENTITY_ERROR_CODE, "Stable conflict code is wrong")
		_assert(not conflict.retryable, "Duplicate identity conflict must not be retryable")
		_assert(
			frappe.db.count(
				"External Order",
				{"platform": order.platform, "external_order_id": order.external_order_id},
			)
			== 1,
			"Duplicate identity left more than one database row",
		)
		sales_order = frappe.get_doc("Sales Order", order.internal_sales_order)
		bin_after = _get_bin_state(BIN_TEST_ITEM)
		_assert(sales_order.docstatus == 0, "Duplicate identity submitted the Sales Order")
		_assert(bin_after == bin_before, "Duplicate identity changed Bin quantities")
		return {
			"status": "PASS",
			"identity": f"{order.platform} / {order.external_order_id}",
			"owner": order.name,
			"error_code": conflict.error_code,
			"retryable": conflict.retryable,
			"sales_order_docstatus": sales_order.docstatus,
			"bin_before": bin_before,
			"bin_after": bin_after,
		}
	finally:
		_cleanup_test_data(order.name, stock_reconciliations)


def _start_worker_thread(name, order_name, worker, connected, start, entered, finished, site_name, sites_path):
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
		worker["autocommit"] = int(frappe.db.sql("SELECT @@autocommit")[0][0])
		worker["transaction_started"] = True
		connected.set()
		if not start.wait(15):
			raise AssertionError("M4.5.2 did not start the worker service")
		entered.set()
		worker["service_result"] = submit_draft_sales_order(order_name)
		frappe.db.commit()
		worker["committed"] = True
	except Exception as exc:
		worker["exception"] = repr(exc)
		frappe.db.rollback()
	finally:
		finished.set()
		frappe.destroy()


def _connect_lock_observer():
	user = os.environ.get("M45_DB_OBSERVER_USER")
	password = os.environ.get("M45_DB_OBSERVER_PASSWORD")
	if not user or password is None:
		raise AssertionError("M4.5.2 lock observer credentials were not provided")

	connection = MySQLdb.connect(
		host=os.environ.get("M45_DB_OBSERVER_HOST", frappe.conf.db_host or "mariadb"),
		port=int(os.environ.get("M45_DB_OBSERVER_PORT", frappe.conf.db_port or 3306)),
		user=user,
		passwd=password,
		db=frappe.conf.db_name,
		charset="utf8mb4",
		cursorclass=MySQLdb.cursors.DictCursor,
	)
	connection.autocommit(True)
	return connection


def _wait_for_lock_evidence(requesting_connection_id, blocking_connection_id, expected_table, expected_index=None):
	"""Poll only to capture MariaDB evidence; polling does not provide synchronization correctness."""
	deadline = time.monotonic() + 10
	poll_pause = threading.Event()
	observer = _connect_lock_observer()
	try:
		with observer.cursor() as cursor:
			cursor.execute("SELECT CONNECTION_ID() AS connection_id")
			observer_connection_id = int(cursor.fetchone()["connection_id"])

		while time.monotonic() < deadline:
			with observer.cursor() as cursor:
				cursor.execute(
					"""
					SELECT
						rt.trx_mysql_thread_id AS requesting_connection_id,
						bt.trx_mysql_thread_id AS blocking_connection_id,
						rl.lock_mode AS requested_lock_mode,
						rl.lock_type AS requested_lock_type,
						rl.lock_table AS requested_lock_table,
						rl.lock_index AS requested_lock_index,
						rl.lock_data AS requested_lock_data,
						bl.lock_mode AS blocking_lock_mode,
						bl.lock_type AS blocking_lock_type,
						bl.lock_table AS blocking_lock_table,
						bl.lock_index AS blocking_lock_index,
						bl.lock_data AS blocking_lock_data
					FROM information_schema.INNODB_LOCK_WAITS wait_row
					JOIN information_schema.INNODB_TRX rt
						ON rt.trx_id = wait_row.requesting_trx_id
					JOIN information_schema.INNODB_TRX bt
						ON bt.trx_id = wait_row.blocking_trx_id
					JOIN information_schema.INNODB_LOCKS rl
						ON rl.lock_id = wait_row.requested_lock_id
					JOIN information_schema.INNODB_LOCKS bl
						ON bl.lock_id = wait_row.blocking_lock_id
					WHERE rt.trx_mysql_thread_id = %s AND bt.trx_mysql_thread_id = %s
					""",
					(requesting_connection_id, blocking_connection_id),
				)
				rows = cursor.fetchall()
			for row in rows:
				evidence = dict(row)
				if f"`{expected_table}`" not in evidence["requested_lock_table"]:
					continue
				if f"`{expected_table}`" not in evidence["blocking_lock_table"]:
					continue
				if expected_index and evidence["requested_lock_index"] != expected_index:
					continue
				evidence["observer_connection_id"] = observer_connection_id
				return evidence
			poll_pause.wait(0.05)
	finally:
		observer.close()

	raise AssertionError(
		f"No MariaDB lock wait observed on {expected_table} between connections "
		f"{requesting_connection_id} and {blocking_connection_id}"
	)


def _snapshot_locked_bins(locked_bins):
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


def _collect_bin_concurrency_result(order_a, order_b, a_worker, b_worker, lock_evidence):
	_assert("exception" not in a_worker, f"Worker A failed: {a_worker.get('exception')}")
	_assert("exception" not in b_worker, f"Worker B failed: {b_worker.get('exception')}")
	bin_key = f"{BIN_TEST_ITEM} / {TEST_WAREHOUSE}"
	a_lock_read = a_worker["bin_after_lock"][bin_key]
	b_lock_read = b_worker["bin_after_lock"][bin_key]
	_assert(a_lock_read == {"actual_qty": 5.0, "reserved_qty": 0.0, "available_qty": 5.0}, "A lock read is wrong")
	_assert(b_lock_read == {"actual_qty": 5.0, "reserved_qty": 4.0, "available_qty": 1.0}, "B lock read is stale")

	sales_order_a = frappe.get_doc("Sales Order", order_a.internal_sales_order)
	sales_order_b = frappe.get_doc("Sales Order", order_b.internal_sales_order)
	external_order_a = _get_external_order_state(order_a.name)
	external_order_b = _get_external_order_state(order_b.name)
	bin_final = _get_bin_state(BIN_TEST_ITEM)
	_assert(sales_order_a.docstatus == 1 and sales_order_b.docstatus == 0, "Expected one Submitted and one Draft SO")
	_assert(bin_final == {"actual_qty": 5.0, "reserved_qty": 4.0}, "Final Bin invariant failed")
	_assert(external_order_a["integration_status"] == "PROCESSING", "A EO status is wrong")
	_assert(external_order_a["current_step"] == "SALES_ORDER_SUBMITTED", "A EO step is wrong")
	_assert(external_order_b["integration_status"] == "FAILED", "B EO status is wrong")
	_assert(external_order_b["current_step"] == "SALES_ORDER_CREATED", "B EO step is wrong")
	_assert("required 4.0, available 1.0" in external_order_b["failure_reason"], "B failure reason is wrong")
	_assert(frappe.db.count("Stock Reservation Entry", {"voucher_no": ["in", [sales_order_a.name, sales_order_b.name]]}) == 0, "SRE created")
	_assert(frappe.db.count("Stock Ledger Entry", {"voucher_no": ["in", [sales_order_a.name, sales_order_b.name]]}) == 0, "Stock Ledger changed")
	return {
		"status": "PASS",
		"connections": {"a": a_worker, "b": b_worker},
		"lock_evidence": lock_evidence,
		"lock_reads": {"a": a_lock_read, "b": b_lock_read},
		"sales_orders": {sales_order_a.name: sales_order_a.docstatus, sales_order_b.name: sales_order_b.docstatus},
		"external_orders": {order_a.name: external_order_a, order_b.name: external_order_b},
		"bin_final": bin_final,
	}


def _collect_same_external_order_result(order, a_worker, b_worker, lock_evidence):
	_assert("exception" not in a_worker, f"Same-EO worker A failed: {a_worker.get('exception')}")
	_assert("exception" not in b_worker, f"Same-EO worker B failed: {b_worker.get('exception')}")
	sales_order = frappe.get_doc("Sales Order", order.internal_sales_order)
	external_order = _get_external_order_state(order.name)
	bin_final = _get_bin_state(SAME_EO_TEST_ITEM)
	_assert(a_worker["service_result"]["submitted_now"], "Same-EO worker A did not submit")
	_assert(b_worker["service_result"]["idempotent"], "Same-EO worker B was not idempotent")
	_assert(sales_order.docstatus == 1, "Same-EO Sales Order is not Submitted")
	_assert(bin_final == {"actual_qty": 5.0, "reserved_qty": 4.0}, "Same-EO retry duplicated reservation")
	_assert(external_order["integration_status"] == "PROCESSING", "Same-EO final status is wrong")
	_assert(external_order["current_step"] == "SALES_ORDER_SUBMITTED", "Same-EO final step is wrong")
	return {
		"status": "PASS",
		"connections": {"a": a_worker, "b": b_worker},
		"lock_evidence": lock_evidence,
		"sales_order": sales_order.name,
		"docstatus": sales_order.docstatus,
		"external_order": external_order,
		"bin_final": bin_final,
	}


def _with_fresh_connection(callback, *args):
	current_db = frappe.local.db
	observer_db = None
	try:
		frappe.connect()
		observer_db = frappe.local.db
		return callback(*args)
	finally:
		if observer_db:
			observer_db.close()
		frappe.local.db = current_db


def _join_worker(thread):
	if thread:
		thread.join(timeout=20)


def _assert(condition, message):
	if not condition:
		raise AssertionError(message)
