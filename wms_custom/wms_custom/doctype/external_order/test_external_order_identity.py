"""M4.6.4 External Order identity application, schema, and concurrency verification."""

import threading
from unittest import TestCase
from unittest.mock import patch

import frappe

from wms_custom.wms_custom.doctype.external_order.identity_fixture_isolation import (
	FixtureRun,
	insert_tracked_document,
)
from wms_custom.identity import (
	EXTERNAL_ORDER_IDENTITY_COLLATION,
	EXTERNAL_ORDER_IDENTITY_CONSTRAINT,
	EXTERNAL_ORDER_IDENTITY_ERROR_CODE,
	ExternalOrderIdentityConflict,
	is_external_order_identity_unique_violation,
)
from wms_custom.patches.v1_0.add_external_order_identity_constraint import (
	verify_identity_schema,
)
from wms_custom.wms_custom.doctype.external_order.external_order import ExternalOrder


TEST_NAME_PREFIX = "M464-IDENTITY-"
_UNSET = object()


class SyntheticMariaDBError(Exception):
	pass


class _FixtureTestCase(TestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		frappe.db.rollback()
		self.fixture_run = FixtureRun()
		print(f"M4.6.4 fixture journal: {self.fixture_run.journal_path}", flush=True)
		self.addCleanup(self._cleanup_fixture_run)

	def _cleanup_fixture_run(self):
		try:
			try:
				frappe.db.rollback()
			except BaseException as error:
				self.fixture_run.unknown("main", f"test transaction rollback failed: {error!r}")
				raise
			self.fixture_run.rolled_back("main")
			self.fixture_run.cleanup(
				lookup=lambda name: frappe.db.get_value(
					"External Order", name, ["name", "platform", "external_order_id"], as_dict=True
				),
				delete=lambda name: frappe.delete_doc(
					"External Order", name, ignore_permissions=True, force=True
				),
				commit=frappe.db.commit,
				rollback=frappe.db.rollback,
			)
		finally:
			frappe.set_user("Administrator")


class TestExternalOrderIdentity(_FixtureTestCase):

	def test_null_platform_is_rejected(self):
		with self.assertRaises(frappe.ValidationError):
			_insert_test_order(self.fixture_run, "NULL-PLATFORM", platform=None)

	def test_null_external_order_id_is_rejected(self):
		with self.assertRaises(frappe.ValidationError):
			_insert_test_order(self.fixture_run, "NULL-ORDER-ID", external_order_id=None)

	def test_blank_identity_components_are_rejected(self):
		with self.subTest(field="platform"):
			with self.assertRaises(frappe.ValidationError):
				_insert_test_order(self.fixture_run, "BLANK-PLATFORM", platform="")
		with self.subTest(field="external_order_id"):
			with self.assertRaises(frappe.ValidationError):
				_insert_test_order(self.fixture_run, "BLANK-ORDER-ID", external_order_id="")

	def test_whitespace_only_identity_components_are_rejected(self):
		with self.subTest(field="platform"):
			with self.assertRaises(frappe.ValidationError):
				_insert_test_order(self.fixture_run, "SPACE-PLATFORM", platform="   ")
		with self.subTest(field="external_order_id"):
			with self.assertRaises(frappe.ValidationError):
				_insert_test_order(self.fixture_run, "SPACE-ORDER-ID", external_order_id="   ")

	def test_leading_and_trailing_whitespace_are_rejected_without_normalization(self):
		identity = _scoped_id(self.fixture_run, "ORDER-123")
		for label, external_order_id in (
			("LEADING", f" {identity}"),
			("TRAILING", f"{identity} "),
		):
			with self.subTest(external_order_id=external_order_id):
				with self.assertRaises(frappe.ValidationError):
					_insert_test_order(self.fixture_run, label, external_order_id=external_order_id)
				self.assertEqual(_count_exact_identity("Shopee", external_order_id), 0)

	def test_invalid_platform_is_rejected(self):
		with self.assertRaises(frappe.ValidationError):
			_insert_test_order(self.fixture_run, "INVALID-PLATFORM", platform="shopee")

	def test_sequential_exact_duplicate_returns_stable_conflict(self):
		identity = _scoped_id(self.fixture_run, "ORDER-123")
		_insert_test_order(self.fixture_run, "DUPLICATE-A", external_order_id=identity)
		with self.assertRaises(ExternalOrderIdentityConflict) as raised:
			_insert_test_order(self.fixture_run, "DUPLICATE-B", external_order_id=identity)

		self.assertEqual(raised.exception.error_code, EXTERNAL_ORDER_IDENTITY_ERROR_CODE)
		self.assertFalse(raised.exception.retryable)

	def test_case_variant_is_a_distinct_identity(self):
		identity = _scoped_id(self.fixture_run, "ORDER-123")
		upper = _insert_test_order(self.fixture_run, "CASE-UPPER", external_order_id=identity)
		lower = _insert_test_order(self.fixture_run, "CASE-LOWER", external_order_id=identity.lower())
		self.assertNotEqual(upper.name, lower.name)

	def test_same_external_order_id_on_different_platform_is_allowed(self):
		identity = _scoped_id(self.fixture_run, "ORDER-123")
		shopee = _insert_test_order(self.fixture_run, "PLATFORM-SHOPEE", platform="Shopee", external_order_id=identity)
		momo = _insert_test_order(self.fixture_run, "PLATFORM-MOMO", platform="MOMO", external_order_id=identity)
		self.assertNotEqual(shopee.name, momo.name)

	def test_platform_is_immutable_after_insert(self):
		order = _insert_test_order(self.fixture_run, "IMMUTABLE-PLATFORM")
		order.platform = "MOMO"
		with self.assertRaises(frappe.ValidationError):
			order.save(ignore_permissions=True)

	def test_external_order_id_is_immutable_after_insert(self):
		order = _insert_test_order(self.fixture_run, "IMMUTABLE-ORDER-ID")
		order.external_order_id = "CHANGED"
		with self.assertRaises(frappe.ValidationError):
			order.save(ignore_permissions=True)


class TestExternalOrderIdentityErrorClassification(TestCase):
	def test_target_1062_constraint_is_classified(self):
		error = _make_unique_error(1062, EXTERNAL_ORDER_IDENTITY_CONSTRAINT)
		self.assertTrue(is_external_order_identity_unique_violation(error))

	def test_other_unique_constraint_is_not_classified(self):
		error = _make_unique_error(1062, "some_other_unique_key")
		self.assertFalse(is_external_order_identity_unique_violation(error))

	def test_non_1062_error_is_not_classified(self):
		error = _make_unique_error(1020, EXTERNAL_ORDER_IDENTITY_CONSTRAINT)
		self.assertFalse(is_external_order_identity_unique_violation(error))


class TestExternalOrderIdentitySchema(TestCase):
	def test_actual_mariadb_schema_matches_identity_contract(self):
		state = verify_identity_schema()
		platform = state["columns"]["platform"]
		external_order_id = state["columns"]["external_order_id"]
		index_rows = state["index"]

		self.assertEqual(platform["IS_NULLABLE"], "NO")
		self.assertEqual(external_order_id["IS_NULLABLE"], "NO")
		self.assertEqual(external_order_id["COLLATION_NAME"], EXTERNAL_ORDER_IDENTITY_COLLATION)
		self.assertEqual([row["COLUMN_NAME"] for row in index_rows], ["platform", "external_order_id"])
		self.assertEqual([int(row["SEQ_IN_INDEX"]) for row in index_rows], [1, 2])
		self.assertTrue(all(int(row["NON_UNIQUE"]) == 0 for row in index_rows))
		self.assertTrue(all(row["SUB_PART"] is None for row in index_rows))


class TestExternalOrderIdentityConcurrency(_FixtureTestCase):
	def test_concurrent_exact_duplicate_creates_exactly_one_order(self):
		results = _run_concurrent_creates(
			self.fixture_run,
			("CONCURRENT-EXACT-A", _scoped_id(self.fixture_run, "ORDER-CONCURRENT-EXACT")),
			("CONCURRENT-EXACT-B", _scoped_id(self.fixture_run, "ORDER-CONCURRENT-EXACT")),
		)

		self.assertEqual(len({result["connection_id"] for result in results.values()}), 2)
		self.assertEqual(sum(result["outcome"] == "CREATED" for result in results.values()), 1)
		self.assertEqual(sum(result["outcome"] == "CONFLICT" for result in results.values()), 1)
		conflict = next(result for result in results.values() if result["outcome"] == "CONFLICT")
		self.assertEqual(conflict["error_code"], EXTERNAL_ORDER_IDENTITY_ERROR_CODE)
		self.assertFalse(conflict["retryable"])

		frappe.db.rollback()
		self.assertEqual(
			_count_exact_identity("Shopee", _scoped_id(self.fixture_run, "ORDER-CONCURRENT-EXACT")),
			1,
		)
		self.assertEqual(_count_test_child_rows(results), 0)

	def test_concurrent_case_variants_both_succeed(self):
		identity = _scoped_id(self.fixture_run, "ORDER-CONCURRENT-CASE")
		results = _run_concurrent_creates(
			self.fixture_run,
			("CONCURRENT-CASE-UPPER", identity),
			("CONCURRENT-CASE-LOWER", identity.lower()),
		)

		self.assertEqual(len({result["connection_id"] for result in results.values()}), 2)
		self.assertTrue(all(result["outcome"] == "CREATED" for result in results.values()))
		frappe.db.rollback()
		self.assertEqual(_count_exact_identity("Shopee", identity), 1)
		self.assertEqual(_count_exact_identity("Shopee", identity.lower()), 1)


def _scoped_id(run, base):
	return f"{base}-{run.run_id}"


def _insert_test_order(run, label, platform="Shopee", external_order_id=_UNSET, worker="main"):
	if external_order_id is _UNSET:
		external_order_id = _scoped_id(run, f"{TEST_NAME_PREFIX}{label}")
	order = frappe.get_doc(
		{
			"doctype": "External Order",
			"platform": platform,
			"external_order_id": external_order_id,
			"integration_status": "RECEIVED",
			"current_step": "RECEIVED",
		}
	)
	return insert_tracked_document(run, worker, order)


def _make_unique_error(database_code, constraint_name):
	database_error = SyntheticMariaDBError(
		database_code,
		f"Duplicate entry 'test' for key '{constraint_name}'",
	)
	return frappe.UniqueValidationError("External Order", "TEST", database_error)


def _run_concurrent_creates(run, *orders):
	barrier = threading.Barrier(len(orders))
	results = {}
	threads = []
	site_name = frappe.local.site
	sites_path = frappe.local.sites_path
	original_precheck = ExternalOrder._validate_duplicate_identity

	def synchronized_precheck(document):
		original_precheck(document)
		barrier.wait(timeout=15)

	def worker(label, external_order_id):
		result = {"run_id": run.run_id, "worker": label, "platform": "Shopee", "external_order_id": external_order_id}
		phase = "starting"
		try:
			frappe.init(site_name, sites_path=sites_path)
			frappe.connect()
			frappe.set_user("Administrator")
			frappe.db.begin()
			phase = "inserting"
			result["connection_id"] = int(frappe.db.sql("SELECT CONNECTION_ID()")[0][0])
			order = _insert_test_order(run, label, external_order_id=external_order_id, worker=label)
			phase = "committing"
			frappe.db.commit()
			phase = "committed"
			run.committed(label)
			result.update({"outcome": "CREATED", "name": order.name})
		except ExternalOrderIdentityConflict as error:
			try:
				frappe.db.rollback()
			except BaseException as rollback_error:
				run.unknown(label, f"rollback failed: {rollback_error!r}")
				result.update({"outcome": "UNKNOWN", "error": repr(error), "rollback_error": repr(rollback_error)})
			else:
				run.rolled_back(label)
				result.update({"outcome": "CONFLICT", "error_code": error.error_code, "retryable": error.retryable})
		except BaseException as error:
			if phase in {"committing", "committed"}:
				run.unknown(label, f"commit outcome unknown: {error!r}")
				result.update({"outcome": "UNKNOWN", "error": repr(error)})
			else:
				try:
					frappe.db.rollback()
				except BaseException as rollback_error:
					run.unknown(label, f"rollback failed: {rollback_error!r}")
					result.update({"outcome": "UNKNOWN", "error": repr(error), "rollback_error": repr(rollback_error)})
				else:
					run.rolled_back(label)
					result.update({"outcome": "ERROR", "error": repr(error)})
		finally:
			results[label] = result
			try:
				frappe.destroy()
			except BaseException as error:
				run.unknown(label, f"worker context cleanup failed: {error!r}")
				result.update({"outcome": "UNKNOWN", "destroy_error": repr(error)})
			finally:
				run.worker_done(label)

	with patch.object(ExternalOrder, "_validate_duplicate_identity", new=synchronized_precheck):
		for label, external_order_id in orders:
			run.worker_started(label)
			thread = threading.Thread(
				target=worker,
				args=(label, external_order_id),
				name=f"m464-{label.lower()}",
				daemon=True,
			)
			threads.append(thread)
			thread.start()
		try:
			for (label, _external_order_id), thread in zip(orders, threads, strict=True):
				thread.join(timeout=30)
				if thread.is_alive():
					run.worker_timeout(label)
					raise AssertionError(
						f"Concurrent identity worker did not finish: {thread.name}; journal: {run.journal_path}"
					)
		except (KeyboardInterrupt, SystemExit) as error:
			for (label, _external_order_id), thread in zip(orders, threads, strict=True):
				if thread.is_alive():
					run.unknown(label, f"coordinator interrupted: {error!r}")
			raise

	return results


def _count_exact_identity(platform, external_order_id):
	return int(
		frappe.db.sql(
			"""
			SELECT COUNT(*)
			FROM `tabExternal Order`
			WHERE BINARY platform = BINARY %s
				AND BINARY external_order_id = BINARY %s
			""",
			(platform, external_order_id),
		)[0][0]
	)


def _count_test_child_rows(results):
	names = [result.get("name") for result in results.values() if result.get("name")]
	if not names:
		return 0
	return frappe.db.count("External Order Line", {"parent": ["in", names]})
