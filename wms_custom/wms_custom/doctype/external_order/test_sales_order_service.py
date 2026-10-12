import frappe
from erpnext.selling.doctype.sales_order.sales_order import SalesOrder
from frappe.model.document import Document
from unittest.mock import patch

from wms_custom.services.order_mapping_service import map_external_order
from wms_custom.services.sales_order_service import (
	ExternalOrderPreconditionError,
	create_draft_sales_order,
)
from wms_custom.wms_custom.doctype.external_order.test_order_mapping_service import (
	TEST_ITEM_222,
	TEST_ITEM_223,
	_ensure_s001_order,
	_seed_success_mappings,
)


TEST_ORDER_DATE = "2026-08-19 10:15:00"
TEST_DELIVERY_DATE = "2026-08-26"
TEST_RATE_223 = 123.45
TEST_RATE_222 = 67.89
FAIL_EXTERNAL_ORDER_ID = "S001-PRECONDITION-FAIL"
INSERT_FAILURE_EXTERNAL_ORDER_ID = "WMS-TEST-SO-INSERT-FAIL"
SAVE_FAILURE_EXTERNAL_ORDER_ID = "WMS-TEST-EO-SAVE-FAIL"
TEST_CUSTOMER = "WMS Test Shopee Customer"
TEST_COMPANY = "_Test Company"
TEST_WAREHOUSE = "Stores - _TC"
TEST_PRICE_LIST = "WMS Test Selling"


class InjectedSalesOrderInsertError(Exception):
	pass


class InjectedExternalOrderSaveError(Exception):
	pass


def run_sales_order_service_smoke_tests():
	_assert_single_enabled_platform_configuration()
	success_order = _prepare_success_order()

	before_create_count = frappe.db.count("Sales Order")
	case_1 = create_draft_sales_order(success_order.name)
	frappe.db.commit()

	success_order.reload()
	sales_order = frappe.get_doc("Sales Order", success_order.internal_sales_order)
	_assert_success_case(success_order, sales_order, before_create_count, case_1)

	before_retry_count = frappe.db.count("Sales Order")
	case_2 = create_draft_sales_order(success_order.name)
	frappe.db.commit()
	_assert_retry_case(success_order, sales_order.name, before_retry_count, case_2)

	failure_order = _prepare_failure_order()
	before_failure_count = frappe.db.count("Sales Order")
	case_3 = _run_precondition_failure_case(failure_order.name, before_failure_count)

	reservation_count = frappe.db.count("Stock Reservation Entry", {"voucher_no": sales_order.name})
	stock_ledger_count = frappe.db.count("Stock Ledger Entry", {"voucher_no": sales_order.name})

	return {
		"case_1": {
			"service_result": case_1,
			"sales_order": sales_order.name,
			"docstatus": sales_order.docstatus,
			"transaction_date": str(sales_order.transaction_date),
			"delivery_date": str(sales_order.delivery_date),
			"reserve_stock": sales_order.reserve_stock,
			"items": [
				{
					"item_code": item.item_code,
					"qty": item.qty,
					"warehouse": item.warehouse,
					"rate": item.rate,
					"reserve_stock": item.reserve_stock,
				}
				for item in sales_order.items
			],
			"external_order_status": success_order.integration_status,
			"external_order_step": success_order.current_step,
		},
		"case_2": case_2,
		"case_3": case_3,
		"reservation_entry_count": reservation_count,
		"stock_ledger_entry_count": stock_ledger_count,
	}


def run_sales_order_service_transaction_failure_tests():
	_assert_single_enabled_platform_configuration()
	case_9 = _run_sales_order_insert_failure_test()
	case_10 = _run_external_order_save_failure_rollback_test()

	return {"case_9": case_9, "case_10": case_10}


def _run_sales_order_insert_failure_test():
	order = _prepare_transaction_test_order(INSERT_FAILURE_EXTERNAL_ORDER_ID)
	baseline_state = _get_persisted_external_order_state(order.name)
	baseline_sales_order_count = frappe.db.count("Sales Order")

	try:
		with patch.object(SalesOrder, "insert", side_effect=InjectedSalesOrderInsertError("injected insert failure")):
			try:
				create_draft_sales_order(order.name)
			except InjectedSalesOrderInsertError as exc:
				exception_message = str(exc)
			else:
				raise AssertionError("Expected injected Sales Order insert failure")

		frappe.db.rollback()
		persisted_state = _get_persisted_external_order_state(order.name)
		persisted_sales_order_count = frappe.db.count("Sales Order")
		_assert_transaction_failure_state(
			baseline_state,
			persisted_state,
			baseline_sales_order_count,
			persisted_sales_order_count,
		)

		return {
			"exception_type": "InjectedSalesOrderInsertError",
			"exception_message": exception_message,
			"sales_order_count_before": baseline_sales_order_count,
			"sales_order_count_after_rollback": persisted_sales_order_count,
			"external_order_state_after_rollback": persisted_state,
		}
	finally:
		_cleanup_transaction_test_order(order.name)


def _run_external_order_save_failure_rollback_test():
	order = _prepare_transaction_test_order(SAVE_FAILURE_EXTERNAL_ORDER_ID)
	baseline_state = _get_persisted_external_order_state(order.name)
	baseline_sales_order_count = frappe.db.count("Sales Order")
	captured = {}
	original_save = Document.save

	def fail_only_the_target_external_order(doc, *args, **kwargs):
		if doc.doctype == "External Order" and doc.name == order.name:
			captured["sales_order"] = doc.internal_sales_order
			raise InjectedExternalOrderSaveError("injected External Order save failure")
		return original_save(doc, *args, **kwargs)

	try:
		with patch.object(Document, "save", new=fail_only_the_target_external_order):
			try:
				create_draft_sales_order(order.name)
			except InjectedExternalOrderSaveError as exc:
				exception_message = str(exc)
			else:
				raise AssertionError("Expected injected External Order save failure")

		inserted_sales_order = captured.get("sales_order")
		if not inserted_sales_order:
			raise AssertionError("Expected External Order save to receive the inserted Sales Order link")
		if not frappe.db.exists("Sales Order", inserted_sales_order):
			raise AssertionError("Expected Sales Order insert to succeed before External Order save failed")

		frappe.db.rollback()
		persisted_state = _get_persisted_external_order_state(order.name)
		orphan_exists = bool(frappe.db.exists("Sales Order", inserted_sales_order))
		if orphan_exists:
			raise AssertionError("Rollback left an orphan Draft Sales Order")
		_assert_transaction_failure_state(
			baseline_state,
			persisted_state,
			baseline_sales_order_count=baseline_sales_order_count,
			persisted_sales_order_count=frappe.db.count("Sales Order"),
		)

		return {
			"exception_type": "InjectedExternalOrderSaveError",
			"exception_message": exception_message,
			"inserted_sales_order": inserted_sales_order,
			"orphan_sales_order_exists_after_rollback": orphan_exists,
			"external_order_state_after_rollback": persisted_state,
		}
	finally:
		_cleanup_transaction_test_order(order.name)


def _prepare_transaction_test_order(external_order_id):
	_seed_success_mappings()
	_cleanup_transaction_test_order_by_external_id(external_order_id)

	order = frappe.get_doc(
		{
			"doctype": "External Order",
			"platform": "Shopee",
			"external_order_id": external_order_id,
			"external_status": "READY",
			"order_date": TEST_ORDER_DATE,
			"delivery_date": TEST_DELIVERY_DATE,
			"integration_status": "PROCESSING",
			"current_step": "MAPPED",
			"items": [
				{
					"platform_product_id": "87521",
					"platform_variant_id": "223",
					"quantity": 2,
					"unit_price": TEST_RATE_223,
					"mapped_item": TEST_ITEM_223,
					"mapping_status": "MAPPED",
				},
				{
					"platform_product_id": "87521",
					"platform_variant_id": "222",
					"quantity": 1,
					"unit_price": TEST_RATE_222,
					"mapped_item": TEST_ITEM_222,
					"mapping_status": "MAPPED",
				},
			],
		}
	)
	order.insert(ignore_permissions=True)

	# Commit only the test fixture so rollback assertions inspect persisted baseline state.
	frappe.db.commit()
	return order


def _get_persisted_external_order_state(order_name):
	state = frappe.db.get_value(
		"External Order",
		order_name,
		["internal_sales_order", "integration_status", "current_step"],
		as_dict=True,
	)
	if not state:
		raise AssertionError(f"Expected External Order {order_name} to exist")
	return dict(state)


def _assert_transaction_failure_state(
	baseline_state,
	persisted_state,
	baseline_sales_order_count,
	persisted_sales_order_count,
):
	if persisted_sales_order_count != baseline_sales_order_count:
		raise AssertionError("Failure case changed the persisted Sales Order count")
	if persisted_state != baseline_state:
		raise AssertionError(
			f"Failure case changed persisted External Order state: expected {baseline_state}, got {persisted_state}"
		)
	if persisted_state["internal_sales_order"]:
		raise AssertionError("Failure case persisted External Order.internal_sales_order")
	if persisted_state["current_step"] == "SALES_ORDER_CREATED":
		raise AssertionError("Failure case advanced External Order to SALES_ORDER_CREATED")


def _cleanup_transaction_test_order(order_name):
	frappe.db.rollback()
	if not frappe.db.exists("External Order", order_name):
		return
	frappe.delete_doc("External Order", order_name, ignore_permissions=True, force=1)
	frappe.db.commit()


def _cleanup_transaction_test_order_by_external_id(external_order_id):
	for order_name in frappe.get_all(
		"External Order", filters={"external_order_id": external_order_id}, pluck="name"
	):
		_cleanup_transaction_test_order(order_name)


def _prepare_success_order():
	_seed_success_mappings()
	order = _ensure_s001_order()
	_cleanup_linked_sales_order(order)
	order.reload()
	order.platform = "Shopee"
	order.external_status = "READY"
	order.order_date = TEST_ORDER_DATE
	order.delivery_date = TEST_DELIVERY_DATE
	order.integration_status = "RECEIVED"
	order.current_step = "RECEIVED"
	order.internal_sales_order = None

	for line in order.items:
		line.mapped_item = None
		line.mapping_status = "UNMAPPED"
		if line.platform_variant_id == "223":
			line.unit_price = TEST_RATE_223
		elif line.platform_variant_id == "222":
			line.unit_price = TEST_RATE_222
		else:
			raise AssertionError(f"Unexpected variant id on S001: {line.platform_variant_id}")

	order.save(ignore_permissions=True)
	frappe.db.commit()

	map_external_order(order.name)
	frappe.db.commit()
	order.reload()

	if order.integration_status != "PROCESSING":
		raise AssertionError(f"Expected S001 integration_status PROCESSING, got {order.integration_status}")
	if order.current_step != "MAPPED":
		raise AssertionError(f"Expected S001 current_step MAPPED, got {order.current_step}")

	return order


def _prepare_failure_order():
	_seed_success_mappings()
	orders = frappe.get_all("External Order", filters={"external_order_id": FAIL_EXTERNAL_ORDER_ID}, pluck="name")

	if orders:
		order = frappe.get_doc("External Order", orders[0])
		_cleanup_linked_sales_order(order)
		order.reload()
		order.set("items", [])
	else:
		order = frappe.get_doc(
			{
				"doctype": "External Order",
				"platform": "Shopee",
				"external_order_id": FAIL_EXTERNAL_ORDER_ID,
				"items": [],
			}
		)

	order.platform = "Shopee"
	order.external_status = "READY"
	order.order_date = TEST_ORDER_DATE
	order.delivery_date = TEST_DELIVERY_DATE
	order.integration_status = "PROCESSING"
	order.current_step = "MAPPED"
	order.internal_sales_order = None
	order.append(
		"items",
		{
			"platform_product_id": "87521",
			"platform_variant_id": "223",
			"quantity": 2,
			"unit_price": TEST_RATE_223,
			"mapped_item": TEST_ITEM_223,
			"mapping_status": "MAPPED",
		},
	)
	order.append(
		"items",
		{
			"platform_product_id": "87521",
			"platform_variant_id": "222",
			"quantity": 1,
			"unit_price": TEST_RATE_222,
			"mapped_item": None,
			"mapping_status": "FAILED",
		},
	)
	order.save(ignore_permissions=True)
	frappe.db.commit()
	return order


def _cleanup_linked_sales_order(order):
	if not order.internal_sales_order:
		return

	if not frappe.db.exists("Sales Order", order.internal_sales_order):
		order.internal_sales_order = None
		order.save(ignore_permissions=True)
		frappe.db.commit()
		return

	sales_order = frappe.get_doc("Sales Order", order.internal_sales_order)
	if sales_order.docstatus != 0:
		raise AssertionError(
			f"Refusing to delete non-draft Sales Order {sales_order.name} linked to External Order {order.name}."
		)
	if sales_order.customer != TEST_CUSTOMER:
		raise AssertionError(
			f"Refusing to delete linked Sales Order {sales_order.name} because customer is {sales_order.customer}, expected {TEST_CUSTOMER}."
		)

	frappe.delete_doc("Sales Order", sales_order.name, ignore_permissions=True, force=1)
	order.internal_sales_order = None
	order.save(ignore_permissions=True)
	frappe.db.commit()


def _assert_single_enabled_platform_configuration():
	rows = frappe.get_all(
		"Platform Configuration",
		filters={"platform": "Shopee", "enabled": 1},
		fields=["name", "customer", "company", "warehouse", "selling_price_list"],
	)
	if len(rows) != 1:
		raise AssertionError(f"Expected exactly one enabled Shopee Platform Configuration, found {len(rows)}")

	row = rows[0]
	if row.customer != TEST_CUSTOMER:
		raise AssertionError(f"Expected customer {TEST_CUSTOMER}, got {row.customer}")
	if row.company != TEST_COMPANY:
		raise AssertionError(f"Expected company {TEST_COMPANY}, got {row.company}")
	if row.warehouse != TEST_WAREHOUSE:
		raise AssertionError(f"Expected warehouse {TEST_WAREHOUSE}, got {row.warehouse}")
	if row.selling_price_list != TEST_PRICE_LIST:
		raise AssertionError(f"Expected price list {TEST_PRICE_LIST}, got {row.selling_price_list}")


def _assert_success_case(order, sales_order, before_create_count, result):
	if frappe.db.count("Sales Order") != before_create_count + 1:
		raise AssertionError("Expected exactly one new Sales Order to be created in CASE 1")
	if not result["created_new"]:
		raise AssertionError("Expected CASE 1 to create a new Sales Order")
	if sales_order.docstatus != 0:
		raise AssertionError(f"Expected Draft Sales Order, got docstatus {sales_order.docstatus}")
	if sales_order.reserve_stock != 0:
		raise AssertionError(f"Expected Sales Order.reserve_stock 0, got {sales_order.reserve_stock}")
	if sales_order.customer != TEST_CUSTOMER:
		raise AssertionError(f"Expected customer {TEST_CUSTOMER}, got {sales_order.customer}")
	if sales_order.company != TEST_COMPANY:
		raise AssertionError(f"Expected company {TEST_COMPANY}, got {sales_order.company}")
	if sales_order.selling_price_list != TEST_PRICE_LIST:
		raise AssertionError(f"Expected price list {TEST_PRICE_LIST}, got {sales_order.selling_price_list}")
	if str(sales_order.transaction_date) != TEST_ORDER_DATE.split()[0]:
		raise AssertionError(
			f"Expected transaction_date {TEST_ORDER_DATE.split()[0]}, got {sales_order.transaction_date}"
		)
	if str(sales_order.delivery_date) != TEST_DELIVERY_DATE:
		raise AssertionError(f"Expected delivery_date {TEST_DELIVERY_DATE}, got {sales_order.delivery_date}")
	if order.internal_sales_order != sales_order.name:
		raise AssertionError("Expected External Order.internal_sales_order to link the new Sales Order")
	if order.integration_status != "PROCESSING":
		raise AssertionError(f"Expected External Order PROCESSING, got {order.integration_status}")
	if order.current_step != "SALES_ORDER_CREATED":
		raise AssertionError(f"Expected External Order SALES_ORDER_CREATED, got {order.current_step}")

	expected_items = {
		TEST_ITEM_223: {"qty": 2.0, "warehouse": TEST_WAREHOUSE, "rate": TEST_RATE_223},
		TEST_ITEM_222: {"qty": 1.0, "warehouse": TEST_WAREHOUSE, "rate": TEST_RATE_222},
	}
	if len(sales_order.items) != 2:
		raise AssertionError(f"Expected 2 Sales Order Items, got {len(sales_order.items)}")

	for item in sales_order.items:
		expected = expected_items.get(item.item_code)
		if not expected:
			raise AssertionError(f"Unexpected item_code on Sales Order: {item.item_code}")
		if item.reserve_stock != 0:
			raise AssertionError(
				f"Expected Sales Order Item {item.item_code} reserve_stock 0, got {item.reserve_stock}"
			)
		if item.qty != expected["qty"]:
			raise AssertionError(f"Expected qty {expected['qty']} for {item.item_code}, got {item.qty}")
		if item.warehouse != expected["warehouse"]:
			raise AssertionError(
				f"Expected warehouse {expected['warehouse']} for {item.item_code}, got {item.warehouse}"
			)
		if item.rate != expected["rate"]:
			raise AssertionError(f"Expected rate {expected['rate']} for {item.item_code}, got {item.rate}")


def _assert_retry_case(order, expected_sales_order_name, before_retry_count, result):
	order.reload()
	if frappe.db.count("Sales Order") != before_retry_count:
		raise AssertionError("Expected no additional Sales Order to be created in CASE 2")
	if result["created_new"]:
		raise AssertionError("Expected CASE 2 to return existing Sales Order instead of creating a new one")
	if result["sales_order"] != expected_sales_order_name:
		raise AssertionError(
			f"Expected retry to return {expected_sales_order_name}, got {result['sales_order']}"
		)
	if order.internal_sales_order != expected_sales_order_name:
		raise AssertionError("Expected External Order link to remain unchanged in CASE 2")
	if order.integration_status != "PROCESSING":
		raise AssertionError(f"Expected PROCESSING after retry, got {order.integration_status}")
	if order.current_step != "SALES_ORDER_CREATED":
		raise AssertionError(f"Expected SALES_ORDER_CREATED after retry, got {order.current_step}")


def _run_precondition_failure_case(order_name, before_failure_count):
	try:
		create_draft_sales_order(order_name)
	except ExternalOrderPreconditionError as exc:
		frappe.db.rollback()
		order = frappe.get_doc("External Order", order_name)
		if frappe.db.count("Sales Order") != before_failure_count:
			raise AssertionError("Expected CASE 3 to create no Sales Order")
		if order.internal_sales_order:
			raise AssertionError("Expected CASE 3 External Order.internal_sales_order to stay empty")
		if order.current_step == "SALES_ORDER_CREATED":
			raise AssertionError("Expected CASE 3 not to advance to SALES_ORDER_CREATED")
		return {
			"error_type": exc.__class__.__name__,
			"message": str(exc),
			"integration_status": order.integration_status,
			"current_step": order.current_step,
		}
	else:
		raise AssertionError("Expected CASE 3 to fail precondition validation")
