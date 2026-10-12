import frappe
from frappe.utils import flt, getdate


class ExternalOrderPreconditionError(frappe.ValidationError):
	pass


class PlatformConfigurationNotFoundError(frappe.ValidationError):
	pass


class PlatformConfigurationAmbiguousError(frappe.ValidationError):
	pass


class LinkedSalesOrderMissingError(frappe.ValidationError):
	pass


def create_draft_sales_order(external_order_name):
	order = frappe.get_doc("External Order", external_order_name)
	existing_sales_order = _get_existing_sales_order(order)
	if existing_sales_order:
		return _build_result(order, existing_sales_order, created_new=False)

	_validate_external_order(order)
	platform_configuration = _get_enabled_platform_configuration(order.platform)
	_validate_platform_configuration(platform_configuration)

	sales_order = _build_sales_order(order, platform_configuration)
	sales_order.flags.ignore_permissions = True
	sales_order.set_missing_values()
	sales_order.insert(ignore_permissions=True)

	order.internal_sales_order = sales_order.name
	order.integration_status = "PROCESSING"
	order.current_step = "SALES_ORDER_CREATED"
	order.save(ignore_permissions=True)

	return _build_result(order, sales_order, created_new=True)


def _get_existing_sales_order(order):
	if not order.internal_sales_order:
		return None

	if not frappe.db.exists("Sales Order", order.internal_sales_order):
		raise LinkedSalesOrderMissingError(
			f"External Order {order.name} links missing Sales Order {order.internal_sales_order}."
		)

	return frappe.get_doc("Sales Order", order.internal_sales_order)


def _validate_external_order(order):
	if order.integration_status != "PROCESSING":
		raise ExternalOrderPreconditionError(
			f"External Order {order.name} must be in PROCESSING before creating a Sales Order."
		)

	if order.current_step != "MAPPED":
		raise ExternalOrderPreconditionError(
			f"External Order {order.name} must be at current_step MAPPED before creating a Sales Order."
		)

	if not order.items:
		raise ExternalOrderPreconditionError(
			f"External Order {order.name} must contain at least one item."
		)

	if not order.order_date:
		raise ExternalOrderPreconditionError(
			f"External Order {order.name} must have order_date to derive Sales Order.transaction_date."
		)

	if not order.delivery_date:
		raise ExternalOrderPreconditionError(
			f"External Order {order.name} must have delivery_date before creating a Sales Order."
		)

	for line in order.items:
		if line.mapping_status != "MAPPED":
			raise ExternalOrderPreconditionError(
				f"External Order {order.name} line {line.idx} must be MAPPED before creating a Sales Order."
			)
		if not line.mapped_item:
			raise ExternalOrderPreconditionError(
				f"External Order {order.name} line {line.idx} must have mapped_item before creating a Sales Order."
			)


def _get_enabled_platform_configuration(platform):
	names = frappe.get_all(
		"Platform Configuration",
		filters={"platform": platform, "enabled": 1},
		pluck="name",
		limit=2,
	)
	if not names:
		raise PlatformConfigurationNotFoundError(
			f"No enabled Platform Configuration found for platform {platform}."
		)
	if len(names) > 1:
		raise PlatformConfigurationAmbiguousError(
			f"Expected exactly one enabled Platform Configuration for platform {platform}, found {len(names)}."
		)
	return frappe.get_doc("Platform Configuration", names[0])


def _validate_platform_configuration(platform_configuration):
	if not platform_configuration.customer or not frappe.db.exists("Customer", platform_configuration.customer):
		raise ExternalOrderPreconditionError(
			f"Platform Configuration {platform_configuration.name} has invalid customer {platform_configuration.customer}."
		)
	if frappe.db.get_value("Customer", platform_configuration.customer, "disabled"):
		raise ExternalOrderPreconditionError(
			f"Platform Configuration {platform_configuration.name} customer {platform_configuration.customer} is disabled."
		)

	if not platform_configuration.company or not frappe.db.exists("Company", platform_configuration.company):
		raise ExternalOrderPreconditionError(
			f"Platform Configuration {platform_configuration.name} has invalid company {platform_configuration.company}."
		)

	warehouse = frappe.db.get_value(
		"Warehouse",
		platform_configuration.warehouse,
		["company", "is_group", "disabled"],
		as_dict=True,
	)
	if not warehouse:
		raise ExternalOrderPreconditionError(
			f"Platform Configuration {platform_configuration.name} has invalid warehouse {platform_configuration.warehouse}."
		)
	if warehouse.disabled:
		raise ExternalOrderPreconditionError(
			f"Platform Configuration {platform_configuration.name} warehouse {platform_configuration.warehouse} is disabled."
		)
	if warehouse.is_group:
		raise ExternalOrderPreconditionError(
			f"Platform Configuration {platform_configuration.name} warehouse {platform_configuration.warehouse} cannot be a group warehouse."
		)
	if warehouse.company != platform_configuration.company:
		raise ExternalOrderPreconditionError(
			f"Platform Configuration {platform_configuration.name} warehouse {platform_configuration.warehouse} belongs to {warehouse.company}, not {platform_configuration.company}."
		)

	price_list = frappe.db.get_value(
		"Price List",
		platform_configuration.selling_price_list,
		["enabled", "selling"],
		as_dict=True,
	)
	if not price_list:
		raise ExternalOrderPreconditionError(
			f"Platform Configuration {platform_configuration.name} has invalid selling_price_list {platform_configuration.selling_price_list}."
		)
	if not price_list.enabled:
		raise ExternalOrderPreconditionError(
			f"Platform Configuration {platform_configuration.name} price list {platform_configuration.selling_price_list} is disabled."
		)
	if not price_list.selling:
		raise ExternalOrderPreconditionError(
			f"Platform Configuration {platform_configuration.name} price list {platform_configuration.selling_price_list} is not a selling price list."
		)


def _build_sales_order(order, platform_configuration):
	sales_order = frappe.new_doc("Sales Order")
	sales_order.reserve_stock = 0
	sales_order.customer = platform_configuration.customer
	sales_order.company = platform_configuration.company
	sales_order.selling_price_list = platform_configuration.selling_price_list
	sales_order.order_type = "Sales"
	sales_order.transaction_date = getdate(order.order_date)
	sales_order.delivery_date = order.delivery_date
	sales_order.ignore_pricing_rule = 1

	for line in order.items:
		sales_order.append(
			"items",
			{
				"reserve_stock": 0,
				"item_code": line.mapped_item,
				"qty": line.quantity,
				"warehouse": platform_configuration.warehouse,
				"rate": flt(line.unit_price),
				"price_list_rate": flt(line.unit_price),
				"delivery_date": order.delivery_date,
			},
		)

	return sales_order


def _build_result(order, sales_order, created_new):
	return {
		"external_order": order.name,
		"external_order_id": order.external_order_id,
		"sales_order": sales_order.name,
		"created_new": created_new,
		"integration_status": order.integration_status,
		"current_step": order.current_step,
	}
