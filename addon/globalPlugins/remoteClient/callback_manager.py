from logging import getLogger
import wx
import threading
from collections import defaultdict

logger = getLogger("callback_manager")


class CallbackManager:
	"""A simple way of associating multiple callbacks to events and calling them all when that event happens"""

	def __init__(self):
		self.callbacks = defaultdict(list)
		# Callbacks are registered/unregistered from the main thread but call_callbacks
		# iterates them from the network threads: guard the lists with a lock.
		self._lock = threading.Lock()

	def register_callback(self, event_type, callback):
		"""Registers a callback as a callable to an event type, which can be anything hashable"""
		with self._lock:
			self.callbacks[event_type].append(callback)

	def unregister_callback(self, event_type, callback):
		"""Unregisters a callback from an event type"""
		with self._lock:
			self.callbacks[event_type].remove(callback)

	def call_callbacks(self, type, *args, **kwargs):
		"""Calls all callbacks for a given event type with the provided args and kwargs"""
		with self._lock:
			typed = list(self.callbacks[type])
			starred = list(self.callbacks["*"])
		for callback in typed:
			try:
				wx.CallAfter(callback, *args, **kwargs)
			except Exception:
				logger.exception("Error calling callback %r" % callback)
		for callback in starred:
			try:
				wx.CallAfter(callback, type, *args, **kwargs)
			except Exception:
				logger.exception("Error calling callback %r" % callback)
