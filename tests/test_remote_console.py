"""Tests du module remote_console (exécuteur et appel au fil principal), sans NVDA."""

import importlib.util
import threading
from pathlib import Path

_chemin = (
	Path(__file__).resolve().parent.parent / "addon" / "globalPlugins" / "remoteClient" / "remote_console.py"
)
_spec = importlib.util.spec_from_file_location("remote_console", _chemin)
remote_console = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(remote_console)


def test_derniere_expression_dans_value():
	r = remote_console.Executor().run("a = 2\na + 3")
	assert r["value"] == "5"
	assert r["exception"] is None


def test_print_dans_stdout():
	r = remote_console.Executor().run("print('bonjour')")
	assert r["stdout"] == "bonjour\n"
	assert r["value"] is None


def test_namespace_conserve():
	ex = remote_console.Executor()
	ex.run("x = 10")
	assert ex.run("x * 2")["value"] == "20"


def test_return_data_json():
	r = remote_console.Executor().run("{'a': 1}", returnData=True)
	assert r["data"] == {"a": 1}


def test_return_data_refuse_non_json():
	r = remote_console.Executor().run("object()", returnData=True)
	assert r["data"] is None
	assert r["exception"]["type"] == "TypeError"


def test_exception_capturee():
	r = remote_console.Executor().run("1 / 0")
	assert r["exception"]["type"] == "ZeroDivisionError"
	assert "ZeroDivisionError" in r["exception"]["traceback"]


def test_troncature():
	r = remote_console.Executor().run("print('x' * 100)", maxChars=10)
	assert r["truncated"] is True
	assert len(r["stdout"]) == 10


def test_clamp_timeout():
	assert remote_console.clamp_timeout(True) == 5.0
	assert remote_console.clamp_timeout("x") == 5.0
	assert remote_console.clamp_timeout(9999) == remote_console.MAX_TIMEOUT
	assert remote_console.clamp_timeout(3) == 3.0


def test_call_on_main_resultat():
	# call_after immédiat, comme si le fil principal répondait tout de suite.
	assert remote_console.call_on_main(lambda f: f(), lambda: 42, 1.0) == 42


def test_call_on_main_relaye_erreur():
	def boom():
		raise ValueError("zut")

	try:
		remote_console.call_on_main(lambda f: f(), boom, 1.0)
	except ValueError as error:
		assert str(error) == "zut"
	else:
		raise AssertionError("l'erreur aurait dû être relayée")


def test_call_on_main_timeout():
	# call_after qui ne lance jamais la fonction : on doit obtenir un timeout « non démarré ».
	try:
		remote_console.call_on_main(lambda f: None, lambda: None, 0.05)
	except remote_console.MainCallTimeout as error:
		assert error.started is False
	else:
		raise AssertionError("un timeout était attendu")


def test_call_on_main_timeout_demarre():
	lent = threading.Event()

	def differer(f):
		threading.Thread(target=f, daemon=True).start()

	def lente():
		lent.wait(1.0)

	try:
		remote_console.call_on_main(differer, lente, 0.05)
	except remote_console.MainCallTimeout as error:
		assert error.started is True
	finally:
		lent.set()
