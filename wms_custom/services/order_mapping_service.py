import frappe

from wms_custom.services.mapping_service import (
	PlatformMappingAmbiguousError,
	PlatformMappingNotFoundError,
	get_item_code,
)


def map_external_order(external_order_name):
	order = frappe.get_doc("External Order", external_order_name)
	order.integration_status = "PROCESSING"
	order.current_step = "MAPPING"

	all_lines_mapped = True
	results = []

	for line in order.items:
		try:
			item_code = get_item_code(
				order.platform,
				line.platform_product_id,
				line.platform_variant_id,
			)
		except (PlatformMappingNotFoundError, PlatformMappingAmbiguousError) as exc:
			line.mapped_item = None
			line.mapping_status = "FAILED"
			all_lines_mapped = False
			results.append(
				{
					"line_name": line.name,
					"platform_product_id": line.platform_product_id,
					"platform_variant_id": line.platform_variant_id,
					"mapped_item": None,
					"mapping_status": line.mapping_status,
					"error": exc.__class__.__name__,
				}
			)
		else:
			line.mapped_item = item_code
			line.mapping_status = "MAPPED"
			results.append(
				{
					"line_name": line.name,
					"platform_product_id": line.platform_product_id,
					"platform_variant_id": line.platform_variant_id,
					"mapped_item": item_code,
					"mapping_status": line.mapping_status,
					"error": None,
				}
			)

	if all_lines_mapped:
		order.integration_status = "PROCESSING"
		order.current_step = "MAPPED"
	else:
		order.integration_status = "FAILED"
		order.current_step = "MAPPING"
	order.save(ignore_permissions=True)

	return {
		"external_order": order.name,
		"external_order_id": order.external_order_id,
		"integration_status": order.integration_status,
		"current_step": order.current_step,
		"all_lines_mapped": all_lines_mapped,
		"results": results,
	}
