import frappe


class PlatformMappingNotFoundError(frappe.ValidationError):
	pass


class PlatformMappingAmbiguousError(frappe.ValidationError):
	pass


def get_item_code(platform, product_id, variant_id):
	filters = {
		"platform": platform,
		"platform_product_id": product_id,
		"platform_variant_id": variant_id,
		"enabled": 1,
	}
	mappings = frappe.get_all("Platform Mapping", filters=filters, pluck="item_code", limit=2)

	if not mappings:
		raise PlatformMappingNotFoundError(
			f"Mapping Not Found: platform={platform}, product_id={product_id}, variant_id={variant_id}"
		)

	if len(mappings) > 1:
		raise PlatformMappingAmbiguousError(
			f"Multiple enabled mappings found: platform={platform}, product_id={product_id}, variant_id={variant_id}"
		)

	return mappings[0]
