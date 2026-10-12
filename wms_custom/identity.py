"""External Order business-identity contract and database error classification."""

import re

import frappe


CANONICAL_PLATFORMS = frozenset({"Shopee", "MOMO", "PChome"})
EXTERNAL_ORDER_IDENTITY_COLLATION = "utf8mb4_bin"
EXTERNAL_ORDER_IDENTITY_CONSTRAINT = "uniq_external_order_identity"
EXTERNAL_ORDER_IDENTITY_ERROR_CODE = "EXTERNAL_ORDER_IDENTITY_CONFLICT"
MARIADB_DUPLICATE_KEY_CODE = 1062

_DUPLICATE_KEY_PATTERN = re.compile(r"for key ['`](?P<key>[^'`]+)['`]", re.IGNORECASE)


class ExternalOrderIdentityConflict(frappe.ValidationError):
	"""Stable, non-retryable conflict for one External Order business identity."""

	http_status_code = 409
	error_code = EXTERNAL_ORDER_IDENTITY_ERROR_CODE
	retryable = False

	def __init__(self):
		super().__init__(
			"EXTERNAL_ORDER_IDENTITY_CONFLICT: An External Order with this identity already exists."
		)


def validate_external_order_identity(platform, external_order_id):
	"""Validate without normalizing or changing either identity component."""
	if platform not in CANONICAL_PLATFORMS:
		frappe.throw(
			"Platform must be one of: Shopee, MOMO, PChome.",
			frappe.ValidationError,
		)

	if not isinstance(external_order_id, str) or not external_order_id:
		frappe.throw("External Order ID is required.", frappe.ValidationError)

	if not external_order_id.strip():
		frappe.throw("External Order ID cannot contain only whitespace.", frappe.ValidationError)

	if external_order_id != external_order_id.strip():
		frappe.throw(
			"External Order ID cannot have leading or trailing whitespace.",
			frappe.ValidationError,
		)


def is_external_order_identity_unique_violation(error):
	"""Return true only for MariaDB 1062 on the named identity constraint."""
	if not isinstance(error, frappe.UniqueValidationError):
		return False

	database_error = _get_wrapped_database_error(error)
	if not database_error or type(database_error.args[0]) is not int:
		return False
	if database_error.args[0] != MARIADB_DUPLICATE_KEY_CODE or len(database_error.args) < 2:
		return False

	match = _DUPLICATE_KEY_PATTERN.search(str(database_error.args[1]))
	if not match:
		return False

	key_name = match.group("key").rsplit(".", 1)[-1]
	return key_name == EXTERNAL_ORDER_IDENTITY_CONSTRAINT


def _get_wrapped_database_error(error):
	candidates = (*error.args, error.__cause__, error.__context__)
	for candidate in candidates:
		if not isinstance(candidate, BaseException):
			continue
		arguments = getattr(candidate, "args", ())
		if arguments and type(arguments[0]) is int:
			return candidate
	return None
