import frappe

from wms_custom.services.order_mapping_service import map_external_order


TEST_ITEM_223 = "TEST-EXT-ORDER-223"
TEST_ITEM_222 = "TEST-EXT-ORDER-222"


def run_order_mapping_smoke_tests():
	success_order = _ensure_s001_order()
	_seed_success_mappings()
	success_result = map_external_order(success_order.name)
	frappe.db.commit()

	success_order.reload()
	_assert_success(success_order)

	_disable_mapping("87521", "222")
	failure_result = map_external_order(success_order.name)
	frappe.db.commit()

	success_order.reload()
	_assert_failure(success_order)

	return {
		"success_case": success_result,
		"failure_case": failure_result,
		"final_external_order_status": success_order.integration_status,
	}


def _ensure_s001_order():
	orders = frappe.get_all("External Order", filters={"external_order_id": "S001"}, pluck="name")

	if orders:
		order = frappe.get_doc("External Order", orders[0])
		order.platform = "Shopee"
		order.integration_status = "RECEIVED"
		order.current_step = "RECEIVED"
		order.set("items", [])
	else:
		order = frappe.get_doc(
			{
				"doctype": "External Order",
				"platform": "Shopee",
				"external_order_id": "S001",
				"integration_status": "RECEIVED",
				"current_step": "RECEIVED",
				"items": [],
			}
		)

	order.append(
		"items",
		{
			"platform_product_id": "87521",
			"platform_variant_id": "223",
			"quantity": 2,
			"mapping_status": "UNMAPPED",
		},
	)
	order.append(
		"items",
		{
			"platform_product_id": "87521",
			"platform_variant_id": "222",
			"quantity": 1,
			"mapping_status": "UNMAPPED",
		},
	)
	order.save(ignore_permissions=True)
	frappe.db.commit()
	return order


def _seed_success_mappings():
	_ensure_item(TEST_ITEM_223)
	_ensure_item(TEST_ITEM_222)
	_upsert_mapping("87521", "223", TEST_ITEM_223, enabled=1)
	_upsert_mapping("87521", "222", TEST_ITEM_222, enabled=1)
	frappe.db.commit()


def _ensure_item(item_code):
	if frappe.db.exists("Item", item_code):
		return

	frappe.get_doc(
		{
			"doctype": "Item",
			"item_code": item_code,
			"item_name": item_code,
			"item_group": "Products",
			"stock_uom": "Nos",
		}
	).insert(ignore_permissions=True)


def _upsert_mapping(product_id, variant_id, item_code, enabled):
	filters = {
		"platform": "Shopee",
		"platform_product_id": product_id,
		"platform_variant_id": variant_id,
	}
	name = frappe.db.exists("Platform Mapping", filters)

	if name:
		doc = frappe.get_doc("Platform Mapping", name)
		doc.item_code = item_code
		doc.enabled = enabled
		doc.platform_product_name = f"Test Product {variant_id}"
		doc.save(ignore_permissions=True)
		return

	frappe.get_doc(
		{
			"doctype": "Platform Mapping",
			"platform": "Shopee",
			"platform_product_id": product_id,
			"platform_variant_id": variant_id,
			"platform_product_name": f"Test Product {variant_id}",
			"item_code": item_code,
			"enabled": enabled,
		}
	).insert(ignore_permissions=True)


def _disable_mapping(product_id, variant_id):
	name = frappe.db.exists(
		"Platform Mapping",
		{
			"platform": "Shopee",
			"platform_product_id": product_id,
			"platform_variant_id": variant_id,
		},
	)
	if not name:
		raise AssertionError("Expected mapping to exist before disabling it")

	doc = frappe.get_doc("Platform Mapping", name)
	doc.enabled = 0
	doc.save(ignore_permissions=True)
	frappe.db.commit()


def _assert_success(order):
	if order.integration_status != "PROCESSING":
		raise AssertionError(f"Expected PROCESSING, got {order.integration_status}")
	if order.current_step != "MAPPED":
		raise AssertionError(f"Expected MAPPED, got {order.current_step}")

	expected = {
		("87521", "223"): TEST_ITEM_223,
		("87521", "222"): TEST_ITEM_222,
	}
	for line in order.items:
		key = (line.platform_product_id, line.platform_variant_id)
		if line.mapping_status != "MAPPED":
			raise AssertionError(f"Expected MAPPED for {key}, got {line.mapping_status}")
		if line.mapped_item != expected[key]:
			raise AssertionError(f"Expected {expected[key]} for {key}, got {line.mapped_item}")


def _assert_failure(order):
	if order.integration_status != "FAILED":
		raise AssertionError(f"Expected FAILED, got {order.integration_status}")
	if order.current_step != "MAPPING":
		raise AssertionError(f"Expected MAPPING, got {order.current_step}")

	results = {(line.platform_product_id, line.platform_variant_id): line for line in order.items}

	if results[("87521", "223")].mapping_status != "MAPPED":
		raise AssertionError("Expected 223 line to remain MAPPED")
	if results[("87521", "223")].mapped_item != TEST_ITEM_223:
		raise AssertionError("Expected 223 line mapped item to remain set")

	if results[("87521", "222")].mapping_status != "FAILED":
		raise AssertionError("Expected 222 line to be FAILED")
	if results[("87521", "222")].mapped_item:
		raise AssertionError("Expected 222 line mapped item to be cleared")
