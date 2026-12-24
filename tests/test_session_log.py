import datetime
import importlib.util
import json
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace

import pytest


PACKAGE_PATH = Path(__file__).parents[1] / "addon/globalPlugins/remoteClient"
PACKAGE_NAME = "session_log_test_remote_client"


def _load_session_log():
	"""Load the journal against a fake NVDA, removed once the module is loaded."""
	global_vars = ModuleType("globalVars")
	global_vars.appArgs = SimpleNamespace(secure=False, launcher=False, configPath="")
	log_handler = ModuleType("logHandler")
	log_handler.log = SimpleNamespace(warning=lambda *args, **kwargs: None)
	replaced = {name: sys.modules.get(name) for name in ("globalVars", "logHandler")}
	sys.modules["globalVars"] = global_vars
	sys.modules["logHandler"] = log_handler
	try:
		package = ModuleType(PACKAGE_NAME)
		package.__path__ = [str(PACKAGE_PATH)]
		sys.modules[PACKAGE_NAME] = package
		spec = importlib.util.spec_from_file_location(
			f"{PACKAGE_NAME}.session_log",
			PACKAGE_PATH / "session_log.py",
		)
		assert spec is not None and spec.loader is not None
		module = importlib.util.module_from_spec(spec)
		sys.modules[f"{PACKAGE_NAME}.session_log"] = module
		spec.loader.exec_module(module)
	finally:
		for name, previous in replaced.items():
			if previous is None:
				del sys.modules[name]
			else:
				sys.modules[name] = previous
	return module, global_vars


session_log, globalVars = _load_session_log()


class FakeTime:
	def __init__(self):
		self.seconds = 1000.0
		self.date = datetime.datetime(2026, 12, 15, 9, 0, 0)

	def clock(self):
		return self.seconds

	def now(self):
		return self.date

	def advance(self, seconds):
		self.seconds += seconds
		self.date += datetime.timedelta(seconds=seconds)


@pytest.fixture(autouse=True)
def config_dir(tmp_path):
	previous = (globalVars.appArgs.secure, globalVars.appArgs.configPath)
	globalVars.appArgs.secure = False
	globalVars.appArgs.configPath = str(tmp_path)
	yield tmp_path
	globalVars.appArgs.secure, globalVars.appArgs.configPath = previous


@pytest.fixture
def fake_time():
	return FakeTime()


def _tracker(fake_time):
	return session_log.SessionTracker(clock=fake_time.clock, now=fake_time.now)


def test_time_is_split_between_remote_and_local(fake_time):
	tracker = _tracker(fake_time)
	tracker.start("client (relay)")
	fake_time.advance(60)
	tracker.set_remote(True)
	fake_time.advance(600)
	tracker.set_remote(False)
	fake_time.advance(30)
	entry = tracker.stop()
	assert entry["remote_seconds"] == 600
	assert entry["local_seconds"] == 90
	assert entry["computer"] == "client (relay)"
	assert entry["start"] == "2026-12-15T09:00:00"
	assert entry["end"] == "2026-12-15T09:11:30"
	assert session_log.load(fake_time.now()) == [entry]


def test_session_ended_while_controlling_counts_as_remote(fake_time):
	tracker = _tracker(fake_time)
	tracker.start("client")
	tracker.set_remote(True)
	fake_time.advance(120)
	entry = tracker.stop()
	assert entry["remote_seconds"] == 120
	assert entry["local_seconds"] == 0
	assert not tracker.active


def test_reconnection_continues_the_same_session(fake_time):
	tracker = _tracker(fake_time)
	tracker.start("client")
	fake_time.advance(10)
	tracker.start("client")
	fake_time.advance(10)
	tracker.stop()
	entries = session_log.load(fake_time.now())
	assert len(entries) == 1
	assert entries[0]["local_seconds"] == 20


def test_changes_are_saved_before_the_end_of_the_session(fake_time):
	tracker = _tracker(fake_time)
	tracker.start("client")
	tracker.set_remote(True)
	fake_time.advance(300)
	tracker.set_remote(False)
	# NVDA stops here without ending the session: the time controlling remains.
	entries = session_log.load(fake_time.now())
	assert entries[0]["remote_seconds"] == 300


def test_without_session_nothing_is_recorded(fake_time):
	tracker = _tracker(fake_time)
	tracker.set_remote(True)
	assert tracker.stop() is None
	assert session_log.load(fake_time.now()) == []


def test_sessions_older_than_30_days_are_dropped(fake_time, config_dir):
	old = {"id": "old", "start": "2026-11-01T10:00:00", "end": "2026-11-01T11:00:00"}
	recent = {"id": "recent", "start": "2026-12-01T10:00:00", "end": "2026-12-01T11:00:00"}
	(config_dir / session_log.LOG_FILENAME).write_text(json.dumps([old, recent]), encoding="utf-8")
	tracker = _tracker(fake_time)
	tracker.start("client")
	tracker.stop()
	stored = json.loads((config_dir / session_log.LOG_FILENAME).read_text(encoding="utf-8"))
	assert [entry["id"] for entry in stored] == ["recent", "20261215090000000000"]
	assert [entry["id"] for entry in session_log.load(fake_time.now())] == [
		"20261215090000000000",
		"recent",
	]


def test_unreadable_journal_is_ignored(fake_time, config_dir):
	(config_dir / session_log.LOG_FILENAME).write_text("{not json", encoding="utf-8")
	assert session_log.load(fake_time.now()) == []


def test_secure_mode_writes_nothing(fake_time, config_dir):
	globalVars.appArgs.secure = True
	tracker = _tracker(fake_time)
	tracker.start("client")
	tracker.stop()
	assert not (config_dir / session_log.LOG_FILENAME).exists()


def test_clear_erases_the_journal(fake_time):
	tracker = _tracker(fake_time)
	tracker.start("client")
	tracker.stop()
	session_log.clear()
	assert session_log.load(fake_time.now()) == []


@pytest.mark.parametrize(
	("seconds", "text"),
	[(0, "0 s"), (12.4, "12 s"), (250, "4 min 10 s"), (3900, "1 h 05 min"), (None, "0 s")],
)
def test_format_duration(seconds, text):
	assert session_log.format_duration(seconds) == text


def test_totals():
	entries = [
		{"remote_seconds": 60, "local_seconds": 5},
		{"remote_seconds": 30},
	]
	assert session_log.totals(entries) == (90, 5)
