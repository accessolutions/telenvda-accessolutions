# TeleNVDA
# Copyright (C) 2026 Accessolutions
# Ce fichier est couvert par la GNU General Public License, version 2 ou suivante.

"""Exécution de code Python envoyé par le poste contrôleur, pour mettre au point des scripts à distance.

Le poste contrôlé exécute le code dans un espace de noms conservé d'un appel à l'autre et renvoie
le résultat (sortie, valeur, erreur). La fonction n'est disponible que sur une connexion chiffrée par
mot de passe (voir ``remote_allowed``). Ce module n'importe pas NVDA : il peut être testé seul.
"""

import ast
import contextlib
import io
import itertools
import json
import linecache
import threading
import traceback
from collections.abc import Callable
from typing import Any

DEFAULT_MAX_CHARS = 100_000
#: Nombre de morceaux de code dont on garde le texte, pour les traces d'erreur.
KEPT_SOURCES = 50
#: Bornes du délai d'exécution, en secondes.
MIN_TIMEOUT = 0.0
MAX_TIMEOUT = 600.0

#: Types de messages échangés sur le transport.
MESSAGE_EXEC = "nc_exec"
MESSAGE_RESULT = "nc_result"


class Executor:
	"""Exécute du code comme une console : la valeur de la dernière expression est renvoyée."""

	def __init__(self, namespace: dict | None = None) -> None:
		self.namespace: dict = namespace if namespace is not None else {}
		self._counter = itertools.count(1)
		self._filenames: list = []

	def run(self, code: str, maxChars: int = DEFAULT_MAX_CHARS, returnData: bool = False) -> dict:
		"""Exécute ``code`` et renvoie ``stdout``, ``value``, ``data``, ``exception`` et ``truncated``.

		Avec ``returnData``, la dernière expression revient telle quelle dans ``data`` (elle doit
		pouvoir s'écrire en JSON). Une erreur dans le code n'est pas levée : elle est dans ``exception``.
		"""
		filename = self._register_source(code)
		output = io.StringIO()
		value = None
		data = None
		exception = None
		try:
			with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
				tree = ast.parse(code, filename, "exec")
				last_expression = None
				if tree.body and isinstance(tree.body[-1], ast.Expr):
					last_expression = ast.Expression(tree.body.pop().value)
				exec(compile(tree, filename, "exec"), self.namespace)
				if last_expression is not None:
					result = eval(compile(last_expression, filename, "eval"), self.namespace)
					if returnData:
						json.dumps(result)  # lève si le résultat ne s'écrit pas en JSON
						data = result
					elif result is not None:
						self.namespace["_"] = result
						value = repr(result)
		except BaseException as error:  # y compris SystemExit : le code ne doit jamais arrêter NVDA
			exception = _describe_exception(error)
		stdout, stdout_cut = _truncate(output.getvalue(), maxChars)
		value_cut = False
		if value is not None:
			value, value_cut = _truncate(value, maxChars)
		return {
			"stdout": stdout,
			"value": value,
			"data": data,
			"exception": exception,
			"truncated": stdout_cut or value_cut,
		}

	def _register_source(self, code: str) -> str:
		"""Donne un nom de fichier fictif au code, pour que les traces montrent ses lignes."""
		filename = "<remote-%d>" % next(self._counter)
		linecache.cache[filename] = (len(code), None, code.splitlines(True), filename)
		self._filenames.append(filename)
		while len(self._filenames) > KEPT_SOURCES:
			linecache.cache.pop(self._filenames.pop(0), None)
		return filename


class MainCallTimeout(Exception):
	"""Le fil principal n'a pas fini à temps. ``started`` dit si la fonction avait commencé."""

	def __init__(self, started: bool) -> None:
		super().__init__("délai dépassé")
		self.started = started


def call_on_main(call_after: Callable, function: Callable, timeout: float) -> Any:
	"""Fait exécuter ``function`` par le fil principal (``wx.CallAfter``) et attend son résultat.

	Renvoie ce que ``function`` renvoie, relaie ce qu'elle lève, et lève ``MainCallTimeout`` au délai.
	Appelé depuis un fil de fond : NVDA n'est pas figé pendant l'attente.
	"""
	done = threading.Event()
	lock = threading.Lock()
	state = {"started": False, "cancelled": False}
	outcome: dict = {}

	def run() -> None:
		with lock:
			if state["cancelled"]:
				return
			state["started"] = True
		try:
			outcome["result"] = function()
		except BaseException as error:
			outcome["error"] = error
		finally:
			done.set()

	call_after(run)
	if not done.wait(timeout):
		with lock:
			if not state["started"]:
				state["cancelled"] = True
			started = state["started"]
		if not (started and done.is_set()):
			raise MainCallTimeout(started)
	if "error" in outcome:
		raise outcome["error"]
	return outcome["result"]


def clamp_timeout(timeout: Any) -> float:
	"""Ramène un délai reçu du pair à une valeur sûre, bornée."""
	if isinstance(timeout, bool) or not isinstance(timeout, (int, float)):
		return 5.0
	return float(min(max(timeout, MIN_TIMEOUT + 0.001), MAX_TIMEOUT))


def _describe_exception(error: BaseException) -> dict:
	tb = error.__traceback__
	while tb is not None and tb.tb_frame.f_code.co_filename == __file__:
		tb = tb.tb_next
	return {
		"type": type(error).__name__,
		"message": str(error),
		"traceback": "".join(traceback.format_exception(type(error), error, tb)),
	}


def _truncate(text: str, maxChars: int) -> tuple:
	if maxChars > 0 and len(text) > maxChars:
		return text[:maxChars], True
	return text, False
