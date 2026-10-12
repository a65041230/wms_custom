import frappe
from frappe.tests import IntegrationTestCase

from wms_custom.services.mapping_service import PlatformMappingNotFoundError, get_item_code


TEST_ITEM_CODE = "TEST-PLATFORM-MAPPING-ITEM"


class TestPlatformMapping(IntegrationTestCase):
	doctype = "Platform Mapping"

	def setUp(self):
		self._cleanup_mappings()
		frappe.delete_doc_if_exists("Item", TEST_ITEM_CODE, force=1)
		self._ensure_test_item()

	def tearDown(self):
		self._cleanup_mappings()
		frappe.delete_doc_if_exists("Item", TEST_ITEM_CODE, force=1)

	def test_get_item_code_returns_enabled_mapping(self):
		self._make_mapping(enabled=1)

		item_code = get_item_code("Shopee", "87521", "223")

		self.assertEqual(TEST_ITEM_CODE, item_code)

	def test_get_item_code_raises_for_missing_mapping(self):
		with self.assertRaises(PlatformMappingNotFoundError):
			get_item_code("Shopee", "87521", "223")

	def test_get_item_code_ignores_disabled_mapping(self):
		self._make_mapping(enabled=0)

		with self.assertRaises(PlatformMappingNotFoundError):
			get_item_code("Shopee", "87521", "223")

	def _make_mapping(self, enabled):
		return frappe.get_doc(
			{
				"doctype": "Platform Mapping",
				"platform": "Shopee",
				"platform_product_id": "87521",
				"platform_variant_id": "223",
				"platform_product_name": "Test Shopee Product",
				"item_code": TEST_ITEM_CODE,
				"enabled": enabled,
			}
		).insert()

	def _cleanup_mappings(self):
		frappe.db.delete(
			"Platform Mapping",
			{
				"platform": "Shopee",
				"platform_product_id": "87521",
				"platform_variant_id": "223",
			},
		)

	def _ensure_test_item(self):
		if frappe.db.exists("Item", TEST_ITEM_CODE):
			return

		frappe.get_doc(
			{
				"doctype": "Item",
				"item_code": TEST_ITEM_CODE,
				"item_name": TEST_ITEM_CODE,
				"item_group": "Products",
				"stock_uom": "Nos",
			}
		).insert()


def run_lookup_smoke_tests():
	_cleanup_smoke_test_records()
	_ensure_test_item()

	results = {}

	try:
		_ensure_test_item()
		_make_mapping_doc(enabled=1)
		results["correct_mapping"] = get_item_code("Shopee", "87521", "223")
	finally:
		_cleanup_smoke_test_records()

	try:
		get_item_code("Shopee", "87521", "223")
	except PlatformMappingNotFoundError as exc:
		results["missing_mapping"] = exc.__class__.__name__
	else:
		raise AssertionError("missing_mapping should have raised PlatformMappingNotFoundError")

	try:
		_ensure_test_item()
		_make_mapping_doc(enabled=0)
		get_item_code("Shopee", "87521", "223")
	except PlatformMappingNotFoundError as exc:
		results["disabled_mapping"] = exc.__class__.__name__
	else:
		raise AssertionError("disabled_mapping should have raised PlatformMappingNotFoundError")
	finally:
		_cleanup_smoke_test_records()

	return results


def _make_mapping_doc(enabled):
	return frappe.get_doc(
		{
			"doctype": "Platform Mapping",
			"platform": "Shopee",
			"platform_product_id": "87521",
			"platform_variant_id": "223",
			"platform_product_name": "Test Shopee Product",
			"item_code": TEST_ITEM_CODE,
			"enabled": enabled,
		}
	).insert()


def _cleanup_smoke_test_records():
	frappe.db.delete(
		"Platform Mapping",
		{
			"platform": "Shopee",
			"platform_product_id": "87521",
			"platform_variant_id": "223",
		},
	)
	frappe.delete_doc_if_exists("Item", TEST_ITEM_CODE, force=1)


def _ensure_test_item():
	if frappe.db.exists("Item", TEST_ITEM_CODE):
		return

	frappe.get_doc(
		{
			"doctype": "Item",
			"item_code": TEST_ITEM_CODE,
			"item_name": TEST_ITEM_CODE,
			"item_group": "Products",
			"stock_uom": "Nos",
		}
	).insert()
