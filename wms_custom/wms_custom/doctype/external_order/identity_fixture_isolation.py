"""Test-only tracking and exact cleanup for External Order identity fixtures."""

import json
import os
import tempfile
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path


class FixtureCleanupError(AssertionError):
	pass


class FixtureRun:
	def __init__(self, journal_dir=None):
		self.run_id = uuid.uuid4().hex
		self.journal_path = Path(journal_dir or tempfile.gettempdir()) / (
			f"wms-m464-fixtures-{self.run_id}.jsonl"
		)
		self._lock = threading.RLock()
		self._attempts = {}
		self._active_workers = set()
		self._unknown_workers = set()
		self._journal_error = None
		self.last_confirmed_event = None
		fd = os.open(self.journal_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
		os.close(fd)
		self._emit("RUN_STARTED")

	def _emit(self, event, **details):
		entry = {
			"run_id": self.run_id,
			"timestamp_utc": datetime.now(timezone.utc).isoformat(),
			"event": event,
			**details,
		}
		with self._lock:
			if self._journal_error is not None:
				raise self._journal_error
			try:
				with self.journal_path.open("a", encoding="utf-8") as journal:
					journal.write(json.dumps(entry, sort_keys=True) + "\n")
					journal.flush()
					os.fsync(journal.fileno())
			except BaseException as error:
				self._journal_error = error
				raise
			self.last_confirmed_event = entry

	def begin(self, worker, platform, external_order_id):
		attempt_id = uuid.uuid4().hex
		with self._lock:
			self._attempts[attempt_id] = {
				"attempt_id": attempt_id,
				"worker": worker,
				"platform": platform,
				"external_order_id": external_order_id,
				"name": None,
				"state": "ATTEMPTED",
			}
			self._emit("ATTEMPTED", **self._attempts[attempt_id])
		return attempt_id

	def inserted(self, attempt_id, name):
		if not name:
			raise FixtureCleanupError("An inserted fixture has no actual document name")
		with self._lock:
			record = self._attempts[attempt_id]
			if record["state"] != "ATTEMPTED":
				raise FixtureCleanupError(f"Unexpected insert state: {record!r}")
			record.update(name=name, state="INSERTED")
			self._emit("INSERTED", **record)

	def insert_failed(self, attempt_id, name, error):
		with self._lock:
			record = self._attempts[attempt_id]
			record.update(name=name, state="INSERT_FAILED")
			self._emit("INSERT_FAILED", **record, error=repr(error))

	def committed(self, worker):
		with self._lock:
			for record in self._attempts.values():
				if record["worker"] == worker and record["state"] == "INSERTED":
					record["state"] = "COMMITTED"
					try:
						self._emit("COMMITTED", **record)
					except BaseException as error:
						record["state"] = "UNKNOWN"
						self._unknown_workers.add(worker)
						error.add_note(
							f"Post-commit journal outcome unknown; run={self.run_id}; worker={worker}; "
							f"name={record['name']}; platform={record['platform']}; "
							f"external_order_id={record['external_order_id']}; "
							f"last_confirmed_event={self.last_confirmed_event['event'] if self.last_confirmed_event else None}; "
							f"journal={self.journal_path}. The journal tail after this event is unverified."
						)
						raise

	def rolled_back(self, worker):
		with self._lock:
			for record in self._attempts.values():
				if record["worker"] == worker and record["state"] != "COMMITTED":
					record["state"] = "ROLLED_BACK"
					self._emit("ROLLED_BACK", **record)

	def unknown(self, worker, reason):
		with self._lock:
			self._unknown_workers.add(worker)
			for record in self._attempts.values():
				if record["worker"] == worker:
					record["state"] = "UNKNOWN"
					if self._journal_error is None:
						self._emit("UNKNOWN", **record, reason=reason)
			if self._journal_error is None:
				self._emit("WORKER_UNKNOWN", worker=worker, reason=reason)

	def worker_started(self, worker):
		with self._lock:
			self._active_workers.add(worker)
			self._emit("WORKER_STARTED", worker=worker)

	def worker_done(self, worker):
		with self._lock:
			self._active_workers.discard(worker)
			if self._journal_error is None:
				self._emit("WORKER_DONE", worker=worker)

	def worker_timeout(self, worker):
		self.unknown(worker, "worker did not finish before join timeout")
		self._emit("WORKER_TIMEOUT", worker=worker)

	def cleanup(self, lookup, delete, commit, rollback):
		with self._lock:
			if self._active_workers or self._unknown_workers:
				self._blocked("worker active or outcome unknown")

			targets = []
			try:
				for record in self._attempts.values():
					if record["state"] in {"ATTEMPTED", "INSERTED", "UNKNOWN"}:
						self._blocked(f"unresolved attempt: {record!r}")
					if not record["name"]:
						continue
					actual = lookup(record["name"])
					if record["state"] == "COMMITTED":
						if not actual or (
							actual["name"], actual["platform"], actual["external_order_id"]
						) != (record["name"], record["platform"], record["external_order_id"]):
							self._blocked(f"fixture identity mismatch or missing: {record!r}; actual={actual!r}")
						targets.append(record["name"])
					elif actual is not None:
						self._blocked(f"unconfirmed fixture exists: {record!r}; actual={actual!r}")
			except FixtureCleanupError:
				raise
			except BaseException as error:
				self._blocked(f"fixture lookup failed: {error!r}")

			try:
				for name in targets:
					delete(name)
				if targets:
					commit()
			except BaseException as error:
				try:
					rollback()
				except BaseException as rollback_error:
					self._emit("CLEANUP_ROLLBACK_FAILED", error=repr(rollback_error))
				self._blocked(f"fixture deletion failed: {error!r}")

			try:
				residual = [name for name in targets if lookup(name) is not None]
			except BaseException as error:
				self._blocked(f"post-cleanup lookup failed: {error!r}")
			if residual:
				self._blocked(f"fixtures remain after cleanup: {residual!r}")
			self._emit("CLEANUP_COMPLETE", names=targets)

	def _blocked(self, reason):
		attempts = list(self._attempts.values())
		if self._journal_error is None:
			try:
				self._emit("CLEANUP_BLOCKED", reason=reason, attempts=attempts)
			except BaseException:
				pass
		raise FixtureCleanupError(
			f"{reason}; attempts={attempts!r}; "
			f"last confirmed journal event={self.last_confirmed_event['event'] if self.last_confirmed_event else None}; "
			f"journal write error={self._journal_error!r}; fixture journal: {self.journal_path}"
		)


def insert_tracked_document(run, worker, document):
	"""Record insert success only after Frappe returns the actual document name."""
	attempt_id = run.begin(worker, document.platform, document.external_order_id)
	try:
		inserted = document.insert(ignore_permissions=True)
	except BaseException as error:
		try:
			run.insert_failed(attempt_id, getattr(document, "name", None), error)
		except Exception as journal_error:
			error.add_note(f"Fixture journal failed: {journal_error!r}")
		raise
	run.inserted(attempt_id, inserted.name)
	return inserted
