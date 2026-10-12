import frappe
from frappe.model.document import Document

from wms_custom.identity import (
	ExternalOrderIdentityConflict,
	is_external_order_identity_unique_violation,
	validate_external_order_identity,
)


class ExternalOrder(Document):
	def validate(self):
		validate_external_order_identity(self.platform, self.external_order_id)
		self._validate_duplicate_identity()

	def db_insert(self, *args, **kwargs):
		try:
			return super().db_insert(*args, **kwargs)
		except frappe.UniqueValidationError as error:
			if is_external_order_identity_unique_violation(error):
				raise ExternalOrderIdentityConflict from error
			raise

	def _validate_duplicate_identity(self):
		filters = {
			"platform": self.platform,
			"external_order_id": self.external_order_id,
		}
		if self.name:
			filters["name"] = ["!=", self.name]

		existing_order = frappe.db.get_value(
			"External Order",
			filters,
			"name",
		)
		if existing_order:
			raise ExternalOrderIdentityConflict
