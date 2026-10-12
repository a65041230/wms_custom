from unittest import TestCase
from unittest.mock import patch
from urllib.parse import urljoin

import frappe
from frappe.core.doctype.user.user import generate_keys
from frappe.tests.test_api import make_request
from frappe.utils import get_test_client, get_url

from wms_custom.api import _get_mariadb_error_code
from wms_custom.services.sales_order_service import create_draft_sales_order
from wms_custom.services.sales_order_submit_service import submit_draft_sales_order
from wms_custom.wms_custom.doctype.external_order.test_sales_order_service import (
	TEST_DELIVERY_DATE,
	TEST_ORDER_DATE,
)
from wms_custom.wms_custom.doctype.external_order.test_sales_order_submit_service import (
	TEST_ITEM_PREFIX,
	TEST_ORDER_PREFIX,
	TEST_RATE,
	_get_bin_state,
	_get_external_order_state,
	_cleanup_external_orders_by_external_id,
	_cleanup_test_data,
	_prepare_draft_order,
)


API_METHOD = "wms_custom.api.submit_external_order_sales_order"
TEST_USERS = {
	"no_external_order_write": ("m459-no-eo-write@example.invalid", ("Sales User",)),
	"external_order_only": ("m459-eo-only@example.invalid", ("System Manager",)),
	"allowed": ("m459-allowed@example.invalid", ("System Manager", "Sales User")),
}


class SyntheticMariaDBError(Exception):
	pass


def _make_query_deadlock_error(database_code):
	database_error = SyntheticMariaDBError(database_code, "sensitive database diagnostic")
	error = frappe.QueryDeadlockError(database_error)
	error.__cause__ = database_error
	return error


class TestMariaDBErrorClassifier(TestCase):
	def test_reads_direct_numeric_cause(self):
		self.assertEqual(_get_mariadb_error_code(_make_query_deadlock_error(1020)), 1020)
		self.assertEqual(_get_mariadb_error_code(_make_query_deadlock_error(1213)), 1213)

	def test_fails_closed_without_direct_numeric_cause(self):
		self.assertIsNone(_get_mariadb_error_code(frappe.QueryDeadlockError("missing cause")))
		error = frappe.QueryDeadlockError("invalid code")
		error.__cause__ = SyntheticMariaDBError("1020", "not numeric")
		self.assertIsNone(_get_mariadb_error_code(error))


class TestSalesOrderSubmitAPI(TestCase):
	TEST_CLIENT = get_test_client(use_cookies=False)
	api_tokens = {}

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		frappe.set_user("Administrator")
		for user_email, roles in TEST_USERS.values():
			if frappe.db.exists("User", user_email):
				frappe.delete_doc("User", user_email, ignore_permissions=True, force=True)
			user = frappe.get_doc(
				{
					"doctype": "User",
					"email": user_email,
					"first_name": "M459 Test",
					"enabled": 1,
					"send_welcome_email": 0,
					"user_type": "System User",
				}
			).insert(ignore_permissions=True)
			user.add_roles(*roles)
			keys = generate_keys(user.name)
			cls.api_tokens[user_email] = f"token {keys['api_key']}:{keys['api_secret']}"
		frappe.db.commit()

	@classmethod
	def tearDownClass(cls):
		try:
			frappe.set_user("Administrator")
			frappe.db.rollback()
			for user_email, _roles in TEST_USERS.values():
				if frappe.db.exists("User", user_email):
					frappe.delete_doc("User", user_email, ignore_permissions=True, force=True)
			frappe.db.commit()
		finally:
			super().tearDownClass()

	def setUp(self):
		frappe.set_user("Administrator")

	def tearDown(self):
		frappe.set_user("Administrator")
		super().tearDown()

	def test_guest_is_rejected_before_service_call(self):
		with patch("wms_custom.api.submit_draft_sales_order") as service:
			response = self._post("EO-NOT-USED")

		self.assertEqual(response.status_code, 403)
		service.assert_not_called()

	def test_endpoint_is_post_only(self):
		with patch("wms_custom.api.submit_draft_sales_order") as service:
			response = self.get(
				self.method(API_METHOD),
				{"external_order_name": "EO-NOT-USED"},
				headers=self._headers("allowed"),
			)

		self.assertEqual(response.status_code, 403)
		service.assert_not_called()

	def test_external_order_write_permission_failure_does_not_call_service(self):
		order, stock_reconciliations = _prepare_draft_order(
			"API-NO-EO-WRITE",
			[(f"{TEST_ITEM_PREFIX}API-NO-EO-WRITE", 4)],
			{f"{TEST_ITEM_PREFIX}API-NO-EO-WRITE": 10},
		)
		try:
			baseline = self._business_state(order)
			with patch("wms_custom.api.submit_draft_sales_order") as service:
				response = self._post(order.name, "no_external_order_write")

			self.assertEqual(response.status_code, 403)
			service.assert_not_called()
			self.assertEqual(self._business_state(order), baseline)
		finally:
			_cleanup_test_data(order.name, stock_reconciliations)

	def test_sales_order_native_permission_failure_rolls_back(self):
		item_code = f"{TEST_ITEM_PREFIX}API-NO-SO-SUBMIT"
		order, stock_reconciliations = _prepare_draft_order(
			"API-NO-SO-SUBMIT", [(item_code, 4)], {item_code: 10}
		)
		try:
			baseline = self._business_state(order)
			with patch(
				"wms_custom.api.submit_draft_sales_order",
				wraps=submit_draft_sales_order,
			) as service:
				response = self._post(order.name, "external_order_only")

			self.assertEqual(response.status_code, 403)
			service.assert_called_once_with(order.name)
			self.assertEqual(self._business_state(order), baseline)
		finally:
			_cleanup_test_data(order.name, stock_reconciliations)

	def test_success_and_lost_response_retry_are_idempotent(self):
		item_code = f"{TEST_ITEM_PREFIX}API-SUCCESS"
		order, stock_reconciliations = _prepare_draft_order(
			"API-SUCCESS", [(item_code, 4)], {item_code: 10}
		)
		try:
			bin_before = _get_bin_state(item_code)
			with patch(
				"wms_custom.api.submit_draft_sales_order",
				wraps=submit_draft_sales_order,
			) as service:
				first_response = self._post(order.name, "allowed")
			self.assertEqual(first_response.status_code, 200)
			self.assertEqual(first_response.json["message"]["outcome"], "SUBMITTED")
			service.assert_called_once_with(order.name)

			first_state = self._business_state(order)
			bin_after_first = _get_bin_state(item_code)
			self.assertEqual(first_state["sales_order_docstatus"], 1)
			self.assertEqual(bin_after_first["actual_qty"], bin_before["actual_qty"])
			self.assertEqual(bin_after_first["reserved_qty"], bin_before["reserved_qty"] + 4)

			# Model a committed response that the caller did not receive.
			second_response = self._post(order.name, "allowed")
			self.assertEqual(second_response.status_code, 200)
			self.assertEqual(second_response.json["message"]["outcome"], "ALREADY_SUBMITTED")
			self.assertEqual(_get_bin_state(item_code), bin_after_first)
		finally:
			_cleanup_test_data(order.name, stock_reconciliations)

	def test_business_insufficient_stock_returns_200_and_commits_failure(self):
		item_code = f"{TEST_ITEM_PREFIX}API-INSUFFICIENT"
		order, stock_reconciliations = _prepare_draft_order(
			"API-INSUFFICIENT", [(item_code, 4)], {item_code: 3}
		)
		try:
			bin_before = _get_bin_state(item_code)
			response = self._post(order.name, "allowed")

			self.assertEqual(response.status_code, 200)
			result = response.json["message"]
			self.assertEqual(result["outcome"], "BUSINESS_HARD_STOP")
			self.assertFalse(result["retryable"])
			self.assertIn("Insufficient stock", result["failure_reason"])
			state = self._business_state(order)
			self.assertEqual(state["integration_status"], "FAILED")
			self.assertEqual(state["current_step"], "SALES_ORDER_CREATED")
			self.assertEqual(state["sales_order_docstatus"], 0)
			self.assertEqual(_get_bin_state(item_code), bin_before)
		finally:
			_cleanup_test_data(order.name, stock_reconciliations)

	def test_1020_returns_sanitized_409_rolls_back_then_fresh_request_succeeds(self):
		item_code = f"{TEST_ITEM_PREFIX}API-1020"
		order, stock_reconciliations = _prepare_draft_order(
			"API-1020", [(item_code, 4)], {item_code: 10}
		)
		try:
			baseline = self._business_state(order)
			bin_before = _get_bin_state(item_code)

			def submit_then_conflict(external_order_name):
				submit_draft_sales_order(external_order_name)
				raise _make_query_deadlock_error(1020)

			with (
				patch("wms_custom.api.submit_draft_sales_order", side_effect=submit_then_conflict) as service,
				patch("wms_custom.api.frappe.logger") as logger_factory,
			):
				first_response = self._post(order.name, "allowed")

			self._assert_retryable_conflict(first_response, order.name)
			service.assert_called_once_with(order.name)
			logger_factory.return_value.warning.assert_called_once()
			self.assertEqual(self._business_state(order), baseline)
			self.assertEqual(_get_bin_state(item_code), bin_before)

			second_response = self._post(order.name, "allowed")
			self.assertEqual(second_response.status_code, 200)
			self.assertEqual(second_response.json["message"]["outcome"], "SUBMITTED")
			frappe.db.rollback()
			self.assertEqual(_get_bin_state(item_code)["reserved_qty"], bin_before["reserved_qty"] + 4)
		finally:
			_cleanup_test_data(order.name, stock_reconciliations)

	def test_1213_returns_sanitized_409(self):
		item_code = f"{TEST_ITEM_PREFIX}API-1213"
		order, stock_reconciliations = _prepare_draft_order(
			"API-1213", [(item_code, 4)], {item_code: 10}
		)
		try:
			baseline = self._business_state(order)
			with patch(
				"wms_custom.api.submit_draft_sales_order",
				side_effect=_make_query_deadlock_error(1213),
			) as service:
				response = self._post(order.name, "allowed")

			self._assert_retryable_conflict(response, order.name)
			service.assert_called_once_with(order.name)
			self.assertEqual(self._business_state(order), baseline)
		finally:
			_cleanup_test_data(order.name, stock_reconciliations)

	def test_1205_is_not_translated_to_retryable_conflict(self):
		item_code = f"{TEST_ITEM_PREFIX}API-1205"
		order, stock_reconciliations = _prepare_draft_order(
			"API-1205", [(item_code, 4)], {item_code: 10}
		)
		try:
			baseline = self._business_state(order)
			with patch(
				"wms_custom.api.submit_draft_sales_order",
				side_effect=frappe.QueryTimeoutError("lock wait timeout"),
			):
				response = self._post(order.name, "allowed")

			self.assertEqual(response.status_code, 500)
			self.assertNotIn("WMS_CONCURRENCY_CONFLICT", response.get_data(as_text=True))
			self.assertEqual(self._business_state(order), baseline)
		finally:
			_cleanup_test_data(order.name, stock_reconciliations)

	def test_unknown_exception_is_not_translated_or_committed(self):
		item_code = f"{TEST_ITEM_PREFIX}API-UNKNOWN"
		order, stock_reconciliations = _prepare_draft_order(
			"API-UNKNOWN", [(item_code, 4)], {item_code: 10}
		)
		try:
			baseline = self._business_state(order)
			with patch(
				"wms_custom.api.submit_draft_sales_order",
				side_effect=RuntimeError("unknown technical failure"),
			):
				response = self._post(order.name, "allowed")

			self.assertEqual(response.status_code, 500)
			self.assertNotIn("WMS_CONCURRENCY_CONFLICT", response.get_data(as_text=True))
			self.assertEqual(self._business_state(order), baseline)
		finally:
			_cleanup_test_data(order.name, stock_reconciliations)

	def test_fresh_request_rechecks_latest_stock_and_returns_business_failure(self):
		item_code = f"{TEST_ITEM_PREFIX}API-FRESH-STOCK"
		order_b, stock_reconciliations = _prepare_draft_order(
			"API-FRESH-B", [(item_code, 4)], {item_code: 5}
		)
		order_a = _prepare_draft_order_for_existing_stock("API-FRESH-A", item_code, 4)
		try:
			with patch(
				"wms_custom.api.submit_draft_sales_order",
				side_effect=_make_query_deadlock_error(1020),
			):
				first_response = self._post(order_b.name, "allowed")
			self._assert_retryable_conflict(first_response, order_b.name)

			winner_response = self._post(order_a.name, "allowed")
			self.assertEqual(winner_response.json["message"]["outcome"], "SUBMITTED")
			frappe.db.rollback()
			self.assertEqual(_get_bin_state(item_code)["reserved_qty"], 4)

			second_response = self._post(order_b.name, "allowed")
			self.assertEqual(second_response.status_code, 200)
			self.assertEqual(second_response.json["message"]["outcome"], "BUSINESS_HARD_STOP")
			self.assertEqual(_get_bin_state(item_code), {"actual_qty": 5.0, "reserved_qty": 4.0})
			self.assertEqual(self._business_state(order_b)["sales_order_docstatus"], 0)
		finally:
			_cleanup_test_data(order_a.name)
			_cleanup_test_data(order_b.name, stock_reconciliations)

	def method(self, *parts):
		return urljoin(get_url(), "/".join(("api", "method", *parts)))

	def post(self, path, data, **kwargs):
		return make_request(
			target=self.TEST_CLIENT.post,
			args=(path,),
			kwargs={"json": data, **kwargs},
		)

	def get(self, path, params=None, **kwargs):
		return make_request(
			target=self.TEST_CLIENT.get,
			args=(path,),
			kwargs={"json": params, **kwargs},
		)

	def _post(self, external_order_name, user_key=None):
		headers = self._headers(user_key) if user_key else {}
		return self.post(
			self.method(API_METHOD),
			{"external_order_name": external_order_name},
			headers=headers,
		)

	def _headers(self, user_key):
		user_email = TEST_USERS[user_key][0]
		return {"Authorization": self.api_tokens[user_email]}

	def _business_state(self, order):
		frappe.db.rollback()
		state = _get_external_order_state(order.name)
		state["sales_order_docstatus"] = frappe.db.get_value(
			"Sales Order", state["internal_sales_order"], "docstatus"
		)
		return state

	def _assert_retryable_conflict(self, response, external_order_name):
		self.assertEqual(response.status_code, 409)
		self.assertEqual(
			response.json,
			{
				"error": {
					"code": "WMS_CONCURRENCY_CONFLICT",
					"retryable": True,
					"external_order": external_order_name,
					"message": "The order conflicted with another inventory transaction.",
				}
			},
		)
		body = response.get_data(as_text=True)
		for forbidden_detail in ("1020", "1213", "SELECT", "tabBin", "SyntheticMariaDBError"):
			self.assertNotIn(forbidden_detail, body)


def _prepare_draft_order_for_existing_stock(suffix, item_code, qty):
	external_order_id = f"{TEST_ORDER_PREFIX}{suffix}"
	_cleanup_external_orders_by_external_id(external_order_id)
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
					"platform_product_id": f"TEST-{suffix}",
					"platform_variant_id": f"TEST-{suffix}",
					"quantity": qty,
					"unit_price": TEST_RATE,
					"mapped_item": item_code,
					"mapping_status": "MAPPED",
				}
			],
		}
	).insert(ignore_permissions=True)
	frappe.db.commit()
	create_draft_sales_order(order.name)
	frappe.db.commit()
	order.reload()
	return order
