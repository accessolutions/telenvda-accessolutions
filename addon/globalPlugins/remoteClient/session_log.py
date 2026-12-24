"""Journal of the sessions opened from the controlling computer.

For each connection as controlling computer, it records when it started and ended,
the computer it reached, and how the time was split between controlling the other
computer (the keyboard is sent to it) and staying on the local computer while
connected. Only the last RETENTION_DAYS days are kept.

The journal is written when control changes hands and when the session ends, so a
crash of NVDA loses at most the time since the last change.
"""

import datetime
import json
import os
import threading
import time

import globalVars
from logHandler import log


LOG_FILENAME = "teleNVDA-sessions.json"
RETENTION_DAYS = 30

_lock = threading.Lock()


def log_path():
	return os.path.join(os.path.abspath(globalVars.appArgs.configPath), LOG_FILENAME)


def _can_write():
	return not getattr(globalVars.appArgs, "secure", False) and bool(
		getattr(globalVars.appArgs, "configPath", ""),
	)


def _parse(value):
	try:
		return datetime.datetime.fromisoformat(value)
	except (TypeError, ValueError):
		return None


def _recent(entries, now):
	limit = now - datetime.timedelta(days=RETENTION_DAYS)
	kept = []
	for entry in entries:
		start = _parse(entry.get("start"))
		if start is not None and start >= limit:
			kept.append(entry)
	return kept


def load(now=None):
	"""Return the sessions of the last RETENTION_DAYS days, the most recent first."""
	now = now or datetime.datetime.now()
	try:
		with open(log_path(), "r", encoding="utf-8") as stream:
			entries = json.load(stream)
	except FileNotFoundError:
		return []
	except (OSError, ValueError):
		log.warning("Unreadable TeleNVDA session journal", exc_info=True)
		return []
	if not isinstance(entries, list):
		return []
	entries = [entry for entry in entries if isinstance(entry, dict)]
	entries = _recent(entries, now)
	entries.sort(key=lambda entry: entry.get("start", ""), reverse=True)
	return entries


def _save(entry, now):
	"""Add or replace ``entry`` (same id) and drop the sessions that are too old."""
	if not _can_write():
		return
	with _lock:
		entries = [other for other in load(now) if other.get("id") != entry["id"]]
		entries.append(dict(entry))
		entries.sort(key=lambda other: other.get("start", ""))
		path = log_path()
		temporary = path + ".tmp"
		try:
			os.makedirs(os.path.dirname(path), exist_ok=True)
			with open(temporary, "w", encoding="utf-8") as stream:
				json.dump(entries, stream, ensure_ascii=False, indent=1)
			os.replace(temporary, path)
		except OSError:
			log.warning("Could not write the TeleNVDA session journal", exc_info=True)


def clear():
	if not _can_write():
		return
	with _lock:
		try:
			os.unlink(log_path())
		except FileNotFoundError:
			pass
		except OSError:
			log.warning("Could not clear the TeleNVDA session journal", exc_info=True)


def format_duration(seconds):
	"""Return a duration such as ``1 h 05 min``, ``4 min 10 s`` or ``12 s``."""
	seconds = int(round(seconds or 0))
	hours, rest = divmod(seconds, 3600)
	minutes, seconds = divmod(rest, 60)
	if hours:
		return f"{hours} h {minutes:02d} min"
	if minutes:
		return f"{minutes} min {seconds:02d} s"
	return f"{seconds} s"


def totals(entries):
	"""Return the remote and local seconds of ``entries``."""
	remote = sum(entry.get("remote_seconds", 0) or 0 for entry in entries)
	local = sum(entry.get("local_seconds", 0) or 0 for entry in entries)
	return remote, local


class SessionTracker:
	"""Measure one connection at a time, split between remote and local control.

	``clock`` measures durations and must not jump with the wall clock; ``now``
	gives the dates shown to the user.
	"""

	def __init__(self, clock=time.monotonic, now=datetime.datetime.now):
		self._clock = clock
		self._now = now
		self._entry = None
		self._remote = False
		self._since = 0.0

	@property
	def active(self):
		return self._entry is not None

	def start(self, computer):
		"""Begin a session; does nothing if one is already being measured.

		A connection that comes back after an interruption is the same session.
		"""
		if self._entry is not None:
			return
		now = self._now()
		self._entry = {
			"id": now.strftime("%Y%m%d%H%M%S%f"),
			"start": now.isoformat(timespec="seconds"),
			"end": now.isoformat(timespec="seconds"),
			"computer": computer or "",
			"remote_seconds": 0,
			"local_seconds": 0,
		}
		self._remote = False
		self._since = self._clock()
		_save(self._entry, now)

	def _accumulate(self):
		now = self._clock()
		elapsed = max(0.0, now - self._since)
		self._since = now
		field = "remote_seconds" if self._remote else "local_seconds"
		self._entry[field] = round(self._entry[field] + elapsed, 1)
		self._entry["end"] = self._now().isoformat(timespec="seconds")

	def set_remote(self, remote):
		"""Note that the keyboard now goes to the other computer (True) or stays local."""
		remote = bool(remote)
		if self._entry is None or remote == self._remote:
			return
		self._accumulate()
		self._remote = remote
		_save(self._entry, self._now())

	def stop(self):
		"""End the session and return what was recorded, or None."""
		if self._entry is None:
			return None
		self._accumulate()
		entry = self._entry
		_save(entry, self._now())
		self._entry = None
		self._remote = False
		return entry
