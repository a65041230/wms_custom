"""Sanitized HTTP errors exposed by wms_custom adapters."""

import json

from werkzeug.exceptions import Conflict


class WMSConcurrencyConflict(Conflict):
	"""A retryable WMS transaction conflict safe to expose to HTTP callers."""

	description = "The order conflicted with another inventory transaction."

	def __init__(self, external_order):
		self.external_order = external_order
		super().__init__(description=self.description)

	def get_body(self, environ=None, scope=None):
		return json.dumps(
			{
				"error": {
					"code": "WMS_CONCURRENCY_CONFLICT",
					"retryable": True,
					"external_order": self.external_order,
					"message": self.description,
				}
			},
			separators=(",", ":"),
		)

	def get_headers(self, environ=None, scope=None):
		return [("Content-Type", "application/json; charset=utf-8")]
