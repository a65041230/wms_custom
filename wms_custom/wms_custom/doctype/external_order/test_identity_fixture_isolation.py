"""Pure Python checks for M4.6.4 identity fixture cleanup; no site connection."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from wms_custom.wms_custom.doctype.external_order.identity_fixture_isolation import (
	FixtureCleanupError,
	FixtureRun,
	insert_tracked_document,
)


class FakeDocument:
	def __init__(self, platform, external_order_id, actual_name, error=None):
		self.platform = platform
		self.external_order_id = external_order_id
		self.name = None
		self.actual_name = actual_name
		self.error = error

	def insert(self, ignore_permissions=False):
		assert ignore_permissions
		if self.error:
			raise self.error
		self.name = self.actual_name
		return self


class TestFixtureIsolation(unittest.TestCase):
	def setUp(self):
		self.tempdir = tempfile.TemporaryDirectory()
		self.addCleanup(self.tempdir.cleanup)
		self.run = FixtureRun(self.tempdir.name)
		self.rows = {}
		self.deleted = []
		self.commits = 0
		self.rollbacks = 0

	def _journal(self):
		return [json.loads(line) for line in Path(self.run.journal_path).read_text().splitlines()]

	def _insert(self, worker, name="actual-random-name", external_order_id="ORDER-123"):
		document = FakeDocument("Shopee", external_order_id, name)
		inserted = insert_tracked_document(self.run, worker, document)
		self.rows[inserted.name] = {
			"name": inserted.name,
			"platform": inserted.platform,
			"external_order_id": inserted.external_order_id,
		}
		return inserted

	def _cleanup(self, delete=None):
		def remove(name):
			self.deleted.append(name)
			del self.rows[name]

		def commit():
			self.commits += 1

		def rollback():
			self.rollbacks += 1

		self.run.cleanup(self.rows.get, delete or remove, commit, rollback)

	def test_insert_tracks_actual_name_and_exact_cleanup(self):
		inserted = self._insert("worker-A")
		self.run.committed("worker-A")
		self.rows["existing-other-run"] = dict(self.rows[inserted.name])
		self._cleanup()

		self.assertEqual(self.deleted, ["actual-random-name"])
		self.assertIn("existing-other-run", self.rows)
		self.assertEqual(self.commits, 1)
		attempt = next(entry for entry in self._journal() if entry["event"] == "ATTEMPTED")
		created = next(entry for entry in self._journal() if entry["event"] == "COMMITTED")
		self.assertIsNone(attempt["name"])
		self.assertEqual(created["name"], "actual-random-name")
		self.assertEqual(created["platform"], "Shopee")
		self.assertEqual(created["external_order_id"], "ORDER-123")
		self.assertEqual(created["worker"], "worker-A")
		self.assertEqual(created["run_id"], self.run.run_id)

	def test_insert_failure_and_rollback_are_not_committed(self):
		document = FakeDocument("Shopee", "ORDER-FAIL", "unused", ValueError("insert failed"))
		with self.assertRaisesRegex(ValueError, "insert failed"):
			insert_tracked_document(self.run, "worker-B", document)
		self.run.rolled_back("worker-B")
		self._cleanup()

		self.assertEqual(self.deleted, [])
		self.assertEqual(self.commits, 0)
		self.assertFalse(any(entry["event"] == "COMMITTED" for entry in self._journal()))
		self.assertTrue(any(entry["event"] == "ROLLED_BACK" for entry in self._journal()))

	def test_insert_then_rollback_does_not_become_cleanup_target(self):
		inserted = self._insert("main")
		del self.rows[inserted.name]
		self.run.rolled_back("main")
		self._cleanup()

		self.assertEqual(self.deleted, [])
		self.assertEqual(self.commits, 0)

	def test_identity_mismatch_stops_before_any_delete(self):
		inserted = self._insert("worker-A")
		self.run.committed("worker-A")
		self.rows[inserted.name]["external_order_id"] = "SOMEONE-ELSES-ORDER"
		with self.assertRaises(FixtureCleanupError) as raised:
			self._cleanup()

		self.assertEqual(self.deleted, [])
		self.assertEqual(self.commits, 0)
		self.assertIn(str(self.run.journal_path), str(raised.exception))

	def test_name_mismatch_stops_before_any_delete(self):
		inserted = self._insert("worker-A")
		self.run.committed("worker-A")
		self.rows[inserted.name]["name"] = "OTHER-DOCUMENT"
		with self.assertRaises(FixtureCleanupError):
			self._cleanup()
		self.assertEqual(self.deleted, [])

	def test_unknown_commit_outcome_is_never_cleaned_automatically(self):
		self._insert("worker-A")
		self.run.unknown("worker-A", "commit returned an unknown result")
		with self.assertRaises(FixtureCleanupError):
			self._cleanup()
		self.assertEqual(self.deleted, [])
		self.assertTrue(any(entry["event"] == "UNKNOWN" for entry in self._journal()))

	def test_successful_commit_followed_by_journal_fsync_failure_stays_unknown(self):
		self.run.worker_started("worker-A")
		inserted = self._insert("worker-A", name="actual-random-name", external_order_id="ORDER-123")
		self.commits += 1  # Simulated DB commit has already returned successfully.
		original_error = OSError("COMMITTED journal fsync failed")

		with patch(
			"wms_custom.wms_custom.doctype.external_order.identity_fixture_isolation.os.fsync",
			side_effect=original_error,
		):
			with self.assertRaises(OSError) as raised:
				self.run.committed("worker-A")
			self.assertIs(raised.exception, original_error)
			self.run.unknown("worker-A", f"post-commit journal failure: {original_error!r}")
			self.run.worker_done("worker-A")
			with self.assertRaises(FixtureCleanupError) as cleanup_error:
				self._cleanup()

		self.assertEqual(self.run.last_confirmed_event["event"], "INSERTED")
		self.assertEqual(next(iter(self.run._attempts.values()))["state"], "UNKNOWN")
		self.assertIn("worker-A", self.run._unknown_workers)
		self.assertEqual(self.deleted, [])
		self.assertIn(inserted.name, self.rows)
		self.assertEqual(self.rows[inserted.name]["platform"], "Shopee")
		self.assertEqual(self.rows[inserted.name]["external_order_id"], "ORDER-123")
		self.assertIn("ORDER-123", str(cleanup_error.exception))
		self.assertIn("journal fsync failed", str(original_error))
		self.assertIn("actual-random-name", " ".join(original_error.__notes__))

	def test_unknown_or_active_worker_blocks_cleanup(self):
		self.run.worker_started("worker-A")
		self._insert("worker-A")
		self.run.worker_timeout("worker-A")
		with self.assertRaises(FixtureCleanupError):
			self._cleanup()
		self.assertEqual(self.deleted, [])
		self.assertTrue(any(entry["event"] == "WORKER_TIMEOUT" for entry in self._journal()))

	def test_cleanup_failure_keeps_original_test_error_and_residual_journal(self):
		self._insert("worker-A")
		self.run.committed("worker-A")

		def broken_delete(_name):
			raise OSError("cleanup failed")

		class FailingTest(unittest.TestCase):
			def runTest(inner_self):
				inner_self.addCleanup(self._cleanup, broken_delete)
				raise ValueError("original test failure")

		result = unittest.TestResult()
		FailingTest().run(result)
		self.assertEqual(len(result.errors), 1)
		self.assertEqual(len(result.failures), 1)
		self.assertIn("original test failure", result.errors[0][1])
		self.assertIn("fixture deletion failed", result.failures[0][1])
		self.assertIn("actual-random-name", self.rows)
		self.assertEqual(self.rollbacks, 1)
		self.assertTrue(any(entry["event"] == "CLEANUP_BLOCKED" for entry in self._journal()))


if __name__ == "__main__":
	unittest.main()
