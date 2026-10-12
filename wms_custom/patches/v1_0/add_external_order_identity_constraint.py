"""Enforce External Order business identity at the MariaDB schema boundary."""

import frappe

from wms_custom.identity import (
	CANONICAL_PLATFORMS,
	EXTERNAL_ORDER_IDENTITY_COLLATION,
	EXTERNAL_ORDER_IDENTITY_CONSTRAINT,
)


TABLE_NAME = "tabExternal Order"
PLATFORM_COLLATION = "utf8mb4_unicode_ci"


def execute():
	if frappe.db.db_type != "mariadb":
		raise RuntimeError("External Order identity migration currently requires MariaDB.")

	_assert_preflight_clean()
	state = get_identity_schema_state()
	if is_expected_identity_schema(state):
		return
	_assert_pristine_schema(state)

	frappe.db.sql_ddl(
		f"""
		ALTER TABLE `{TABLE_NAME}`
			MODIFY `platform` VARCHAR(140)
				CHARACTER SET utf8mb4 COLLATE {PLATFORM_COLLATION} NOT NULL,
			MODIFY `external_order_id` VARCHAR(140)
				CHARACTER SET utf8mb4 COLLATE {EXTERNAL_ORDER_IDENTITY_COLLATION} NOT NULL,
			ADD CONSTRAINT `{EXTERNAL_ORDER_IDENTITY_CONSTRAINT}`
				UNIQUE (`platform`, `external_order_id`)
		"""
	)

	verify_identity_schema()


def get_identity_schema_state():
	column_rows = frappe.db.sql(
		"""
		SELECT COLUMN_NAME, COLUMN_TYPE, COLLATION_NAME, IS_NULLABLE
		FROM information_schema.COLUMNS
		WHERE TABLE_SCHEMA = DATABASE()
			AND TABLE_NAME = %s
			AND COLUMN_NAME IN ('platform', 'external_order_id')
		ORDER BY COLUMN_NAME
		""",
		TABLE_NAME,
		as_dict=True,
	)
	index_rows = frappe.db.sql(
		"""
		SELECT INDEX_NAME, NON_UNIQUE, SEQ_IN_INDEX, COLUMN_NAME, SUB_PART, INDEX_TYPE
		FROM information_schema.STATISTICS
		WHERE TABLE_SCHEMA = DATABASE()
			AND TABLE_NAME = %s
			AND INDEX_NAME = %s
		ORDER BY SEQ_IN_INDEX
		""",
		(TABLE_NAME, EXTERNAL_ORDER_IDENTITY_CONSTRAINT),
		as_dict=True,
	)
	return {
		"columns": {row["COLUMN_NAME"]: dict(row) for row in column_rows},
		"index": [dict(row) for row in index_rows],
	}


def is_expected_identity_schema(state):
	platform = state["columns"].get("platform")
	external_order_id = state["columns"].get("external_order_id")
	index_rows = state["index"]
	return bool(
		platform
		and external_order_id
		and platform["COLUMN_TYPE"].lower() == "varchar(140)"
		and platform["COLLATION_NAME"] == PLATFORM_COLLATION
		and platform["IS_NULLABLE"] == "NO"
		and external_order_id["COLUMN_TYPE"].lower() == "varchar(140)"
		and external_order_id["COLLATION_NAME"] == EXTERNAL_ORDER_IDENTITY_COLLATION
		and external_order_id["IS_NULLABLE"] == "NO"
		and len(index_rows) == 2
		and [row["COLUMN_NAME"] for row in index_rows] == ["platform", "external_order_id"]
		and [int(row["SEQ_IN_INDEX"]) for row in index_rows] == [1, 2]
		and all(int(row["NON_UNIQUE"]) == 0 for row in index_rows)
		and all(row["SUB_PART"] is None for row in index_rows)
	)


def verify_identity_schema():
	state = get_identity_schema_state()
	if not is_expected_identity_schema(state):
		raise RuntimeError(f"External Order identity schema verification failed: {state!r}")
	return state


def _assert_preflight_clean():
	canonical_placeholders = ", ".join(["%s"] * len(CANONICAL_PLATFORMS))
	invalid_rows = frappe.db.sql(
		f"""
		SELECT name, platform, external_order_id
		FROM `{TABLE_NAME}`
		WHERE platform IS NULL
			OR platform = ''
			OR TRIM(platform) = ''
			OR platform <> TRIM(platform)
			OR platform NOT IN ({canonical_placeholders})
			OR external_order_id IS NULL
			OR external_order_id = ''
			OR TRIM(external_order_id) = ''
			OR external_order_id <> TRIM(external_order_id)
		ORDER BY name
		LIMIT 10
		""",
		tuple(sorted(CANONICAL_PLATFORMS)),
		as_dict=True,
	)
	if invalid_rows:
		raise RuntimeError(f"External Order identity preflight found invalid rows: {invalid_rows!r}")

	duplicate_rows = frappe.db.sql(
		f"""
		SELECT HEX(platform) AS platform_hex,
			HEX(external_order_id) AS external_order_id_hex,
			COUNT(*) AS duplicate_count,
			GROUP_CONCAT(name ORDER BY name) AS names
		FROM `{TABLE_NAME}`
		GROUP BY BINARY platform, BINARY external_order_id
		HAVING COUNT(*) > 1
		LIMIT 10
		""",
		as_dict=True,
	)
	if duplicate_rows:
		raise RuntimeError(f"External Order identity preflight found exact duplicates: {duplicate_rows!r}")


def _assert_pristine_schema(state):
	platform = state["columns"].get("platform")
	external_order_id = state["columns"].get("external_order_id")
	pristine = bool(
		platform
		and external_order_id
		and platform["COLUMN_TYPE"].lower() == "varchar(140)"
		and platform["COLLATION_NAME"] == PLATFORM_COLLATION
		and platform["IS_NULLABLE"] == "YES"
		and external_order_id["COLUMN_TYPE"].lower() == "varchar(140)"
		and external_order_id["COLLATION_NAME"] == PLATFORM_COLLATION
		and external_order_id["IS_NULLABLE"] == "YES"
		and not state["index"]
	)
	if not pristine:
		raise RuntimeError(
			"External Order identity schema is neither pristine nor fully migrated; "
			f"refusing automatic repair: {state!r}"
		)
