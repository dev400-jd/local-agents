"""Fehler als deutscher Hinweis statt Traceback.

Zwei Funktionen fuer alle Einstiege:

- ``explain(exc)``: der Hinweis zu einem bekannten Fehler (was los ist und was
  hilft), sonst None. Bekannt sind die Fehler des Sprachmodells (Ollama laeuft
  nicht, Modell fehlt, Schluessel fehlt oder ist falsch, Anmeldung beim Abo
  fehlt, Drosselung, Kontingent bzw. Limit des Abos, zu grosse Anfrage, keine
  brauchbare Antwort der claude-CLI), ein abgebrochener Modelllauf (Esc in der
  Oberflaeche, runtime.py), ein fehlendes Paket, eine gesperrte
  Datenbank und die eigenen Fehler des Projekts (Profil, Freigabe fuer
  Cloud-Modelle, Anmeldung beim ChatGPT-Abo, Schluesselbund, Kalender, Asana,
  Telegram), die ihren deutschen Text schon mitbringen.
- ``wants_help(args, doc)``: ob ein Aufruf nach Hilfe fragt (``-h``, ``--help``,
  ``--hilfe``, ``hilfe``); dann steht der Aufruf da. Fuer Einstiege, die ein
  freies Argument als Frage nehmen: Hilfe ist keine Frage an ein Modell.
- ``guarded(main, argv)``: fuehrt ein ``main`` aus. Ein bekannter Fehler endet
  als Hinweis mit Code 1; ein unbekannter bleibt ein Traceback, weil er auf
  einen Fehler im Code zeigt. Mit ``LOCAL_AGENTS_DEBUG=1`` steht der Traceback
  auch bei bekannten Fehlern da.

``Problem`` trennt Text und Abhilfe, falls eine Oberflaeche beides getrennt zeigt.
"""

import os
import sqlite3
import sys
import traceback
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from pydantic_ai.exceptions import (
    ModelAPIError,
    ModelAuthenticationError,
    ModelConnectionError,
    ModelContextWindowExceededError,
    ModelHTTPError,
    ModelNotFoundError,
    ModelQuotaExceededError,
    ModelRateLimitError,
    ModelRequestTimeout,
    ModelTimeoutError,
    RunCancelled,
)

from local_agents.claude_abo import ClaudeCliError
from local_agents.runtime import NOT_STARTED

DEBUG_ENV = "LOCAL_AGENTS_DEBUG"
# So markiert die Cloud-Huelle (llm.CloudModel) einen Fehler mit dem Konto, ueber das die Anfrage lief.
ACCOUNT_ATTR = "llm_account"
LOCAL = "ollama"  # Konto des lokalen Ollama
LLAMACPP_ACCOUNT = "llamacpp"  # so markiert llm.LocalServerModel Fehler des eigenen llama-servers (kein Konto in llm.ACCOUNTS)
DEBUG_HINT = f"Einzelheiten mit {DEBUG_ENV}=1."
HELP = ("-h", "--help", "--hilfe", "hilfe")
# Ein Modelllauf, den der Nutzer abgebrochen hat (runtime.py); die Aufrufstellen speichern erst nach der Antwort.
CANCELLED = "Abgebrochen: Die Antwort des Modells ist verworfen, gespeichert wurde nichts."


@dataclass(frozen=True)
class Problem:
    """Was los ist und was hilft."""

    text: str
    remedy: str = ""

    def __str__(self) -> str:
        return self.text + (f"\n{self.remedy}" if self.remedy else "")


def debug() -> bool:
    return os.environ.get(DEBUG_ENV, "") not in ("", "0")


def _account(exc: BaseException) -> str:
    return getattr(exc, ACCOUNT_ATTR, "") or LOCAL


def _entry(account: str):
    """Der Eintrag des Kontos in llm.ACCOUNTS; None fuer das lokale Ollama und Unbekanntes."""
    if account == LOCAL:
        return None
    from local_agents import llm  # erst hier: llm baut auf vielen Modulen auf

    return llm.ACCOUNTS.get(account)


def _label(account: str) -> str:
    """Anzeigename des Kontos, etwa "OpenAI"; das lokale Ollama heisst "Ollama"."""
    if account == LOCAL:
        return "Ollama"
    if account == LLAMACPP_ACCOUNT:
        return "llama.cpp"
    entry = _entry(account)
    return entry.label if entry else account


def _login(account: str) -> str:
    """Der Befehl zum Anmelden, wenn das Konto ein Abo ist, dessen Anmeldung das Programm prueft; sonst leer.

    Dasselbe Merkmal wie in ``llm.refusal``: Ollama Cloud hat zwar eine Anmeldung,
    aber kein Abo-Limit, und behaelt seine eigenen Texte.
    """
    entry = _entry(account)
    return entry.login if entry is not None and entry.check_login is not None else ""


def _caused_by(exc: BaseException, kind: type) -> bool:
    """Ob ``exc`` oder ein Fehler, aus dem er entstand, von der Art ``kind`` ist."""
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        if isinstance(current, kind):
            return True
        seen.add(id(current))
        current = current.__cause__ or current.__context__
    return False


def _server_context_overflow(exc: BaseException) -> bool:
    """Ob llama-server die Anfrage als zu lang abgelehnt hat (HTTP 400, ``exceed_context_size_error``).

    Pydantic AI erkennt seine Wortwahl nicht als Fehler des Kontextfensters.
    """
    if isinstance(exc, ModelContextWindowExceededError):
        return True
    body = getattr(exc, "body", None)
    if not isinstance(body, dict):
        return False
    error = body["error"] if isinstance(body.get("error"), dict) else body
    return error.get("type") == "exceed_context_size_error"


def _model_problem(exc: ModelAPIError) -> Problem:
    account = _account(exc)
    who = _label(account)
    name = exc.model_name
    via_daemon = account in (LOCAL, "ollama-cloud")  # Ollama Cloud laeuft ueber den eigenen Ollama
    login = _login(account)
    if login:
        from pydantic_ai.providers.openai_chatgpt import CredentialsPersistenceError, CredentialsRefreshError

        # Erneuern der Anmeldung abgelehnt (etwa Refresh-Token schon verbraucht): neu anmelden.
        if _caused_by(exc, CredentialsRefreshError):
            return Problem(f"{who}: Die Anmeldung ist abgelaufen oder zurückgezogen.", f"Neu anmelden mit: {login}")
        # Erneuert, aber nicht gespeichert: Das alte Refresh-Token im Schluesselbund gilt nicht mehr.
        if _caused_by(exc, CredentialsPersistenceError):
            return Problem(
                f"{who}: Die erneuerte Anmeldung ließ sich nicht im Schlüsselbund speichern.",
                f"Scheitert die nächste Anfrage, neu anmelden mit: {login}",
            )
    # Vor ModelConnectionError: Eine Zeitueberschreitung ist auch ein Verbindungsfehler,
    # aber der Dienst laeuft, nur zu langsam.
    if isinstance(exc, (ModelTimeoutError, ModelRequestTimeout)):
        return Problem(
            f"Das Sprachmodell ({who}, {name}) hat nicht rechtzeitig geantwortet.",
            "Die Frage enger fassen oder ein kleineres Modell eintragen (unter [models] im Profil), "
            "dann erneut versuchen.",
        )
    if isinstance(exc, ModelConnectionError):
        if account == LLAMACPP_ACCOUNT:
            from local_agents.agent import LLAMACPP_BASE_URL

            return Problem(
                f"Das Sprachmodell antwortet nicht: Der llama-server läuft nicht oder ist unter {LLAMACPP_BASE_URL} "
                "nicht erreichbar.",
                "llama-server starten (Befehl: README, „llama-server“) und erneut versuchen; "
                "die Adresse steht in LLAMACPP_BASE_URL.",
            )
        if via_daemon:
            from local_agents.agent import OLLAMA_BASE_URL

            return Problem(
                f"Das Sprachmodell antwortet nicht: Ollama läuft nicht oder ist unter {OLLAMA_BASE_URL} nicht erreichbar.",
                "Ollama starten (App öffnen oder „ollama serve“) und erneut versuchen.",
            )
        if account == "ollama-fern":
            return Problem(
                "Der Ollama-Rechner aus OLLAMA_BASE_URL antwortet nicht.",
                "Prüfen, ob er läuft und erreichbar ist (Netz, VPN), dann erneut versuchen.",
            )
        return Problem(f"{who} ist nicht erreichbar.", "Netzverbindung prüfen und erneut versuchen.")
    if isinstance(exc, ModelNotFoundError):
        if account == LLAMACPP_ACCOUNT:
            from local_agents.agent import LLAMACPP_BASE_URL

            return Problem(
                f"Der llama-server kennt das Modell „{name}“ nicht.",
                "Die Kennung unter [models] im Profil („llamacpp:NAME“) mit dem vergleichen, was "
                f"„curl {LLAMACPP_BASE_URL}/models“ nennt.",
            )
        if account in (LOCAL, "ollama-cloud", "ollama-fern"):
            return Problem(
                f"Ollama kennt das Modell „{name}“ nicht.",
                f"Laden mit „ollama pull {name}“ oder unter [models] im Profil einen vorhandenen Namen "
                "eintragen (ollama list).",
            )
        return Problem(f"{who} kennt das Modell „{name}“ nicht.", "Den Namen unter [models] im Profil prüfen.")
    if isinstance(exc, ModelAuthenticationError):
        if account == "ollama-cloud":
            return Problem(
                "Ollama Cloud lehnt die Anmeldung ab.", "Mit „ollama signin“ beim eigenen Ollama-Konto anmelden."
            )
        if login:
            return Problem(f"{who}: Die Anmeldung fehlt oder ist abgelaufen.", f"Anmelden mit: {login}")
        return Problem(
            f"{who} lehnt den Schlüssel ab (falsch, abgelaufen oder ohne Berechtigung).",
            f"Neu ablegen mit: python -m local_agents.llm schluessel {account}",
        )
    if isinstance(exc, ModelQuotaExceededError):
        if login:
            return Problem(
                f"Das Nutzungslimit deines Abos ist erreicht ({who}).",
                "Es setzt sich nach einer Weile zurück, den Stand zeigt der Anbieter. Bis dahin unter [models] im "
                "Profil ein lokales Modell eintragen.",
            )
        return Problem(
            f"Das Kontingent bei {who} ist aufgebraucht.", "Guthaben, Abo oder Limit beim Anbieter prüfen."
        )
    if isinstance(exc, ModelRateLimitError):
        return Problem(f"{who} drosselt die Anfragen.", "In ein paar Minuten erneut versuchen.")
    if account == LLAMACPP_ACCOUNT and _server_context_overflow(exc):
        return Problem(
            f"Die Anfrage ist zu groß für das Kontextfenster des llama-servers ({name}).",
            "Die Frage enger fassen oder den llama-server mit größerem -c neu starten.",
        )
    if isinstance(exc, ModelContextWindowExceededError):
        return Problem(
            f"Die Anfrage ist zu groß für das Kontextfenster von {name}.",
            "Die Frage enger fassen. Lokal hilft eine Variante mit 16K: python -m local_agents.context_window einrichten",
        )
    if isinstance(exc, ModelHTTPError):
        return Problem(f"{who} meldet einen Fehler (HTTP {exc.status_code}).", f"Später erneut versuchen. {DEBUG_HINT}")
    if isinstance(exc, ClaudeCliError):
        return Problem(
            f"Die claude-CLI hat keine brauchbare Antwort geliefert ({exc.detail}).",
            f"Im Terminal prüfen: claude --version und claude auth status; dann erneut versuchen. {DEBUG_HINT}",
        )
    return Problem(f"Das Sprachmodell ({who}, {name}) hat nicht geantwortet.", f"Erneut versuchen. {DEBUG_HINT}")


def _own(cls: type) -> bool:
    """Ob eine Fehlerklasse aus diesem Projekt stammt.

    Laeuft ein Modul als ``python -m local_agents.x``, heissen seine Klassen
    ``__main__.Klasse``; dann zaehlt der Name, unter dem es gestartet wurde.
    """
    module = cls.__module__
    if module == "__main__":
        spec = getattr(sys.modules.get("__main__"), "__spec__", None)
        module = getattr(spec, "name", "") or ""
    return module.startswith("local_agents.")


def problem(exc: BaseException) -> Problem | None:
    """Der Hinweis zu einem bekannten Fehler; None bei einem unbekannten."""
    if isinstance(exc, ModelAPIError):
        return _model_problem(exc)
    if isinstance(exc, RunCancelled):  # Abbruch ueber runtime.RunHooks; auch RunTimedOut, timeout= nutzt das Projekt nicht
        if str(exc) == NOT_STARTED:
            return Problem(NOT_STARTED)
        return Problem(CANCELLED)
    if _own(type(exc)):
        # Eigene Fehler des Projekts (ProfileError, die Freigabe-Fehler aus llm,
        # CalendarAccessError, AsanaAccessError, ...) bringen ihren Text mit.
        return Problem(str(exc))
    if isinstance(exc, sqlite3.OperationalError) and "locked" in str(exc):
        return Problem(
            "Die Datenbank ist gerade gesperrt, ein anderer Prozess schreibt (etwa die Kalenderwache).",
            "In ein paar Sekunden erneut versuchen.",
        )
    # Ein fehlendes Paket, auch ein Extra von Pydantic AI ("Please install ..."); kein Importfehler im Code.
    if isinstance(exc, ModuleNotFoundError) or (isinstance(exc, ImportError) and "install" in str(exc)):
        return Problem(
            f"Es fehlt ein Python-Paket: {exc}",
            "Installieren mit „.venv/bin/pip install -e .“, für ein Extra wie in der README, etwa '.[evals]'.",
        )
    return None


def explain(exc: BaseException) -> str | None:
    """Der Hinweis als Text (Problem und Abhilfe in zwei Zeilen); None bei einem unbekannten Fehler."""
    found = problem(exc)
    return None if found is None else str(found)


def wants_help(args: Sequence[str], doc: str | None, out=None) -> bool:
    """Ob ``args`` (ohne Programmnamen) nach Hilfe fragen; dann steht ``doc`` auf stdout.

    Ein Einstieg, der ein freies Argument als Frage nimmt, ruft das vor Profil
    und Modell: „--help“ geht so nie als Frage an ein Modell, womoeglich
    ausserhalb des Rechners.
    """
    if not args or args[0] not in HELP:
        return False
    print((doc or "").strip(), file=out or sys.stdout)
    return True


def guarded(main: Callable[[list[str]], int], argv: list[str], err=None) -> int:
    """Fuehrt ``main(argv)`` aus; ein bekannter Fehler endet als Hinweis auf stderr mit Code 1.

    Ein unbekannter Fehler geht weiter (Traceback). Strg+C endet mit 130 ohne Traceback.
    """
    err = err or sys.stderr
    try:
        return main(argv)
    except KeyboardInterrupt:
        print("\nAbgebrochen.", file=err)
        return 130
    except Exception as exc:
        text = explain(exc)
        if text is None:
            raise
        if debug():
            traceback.print_exc(file=err)
        print(text, file=err)
        return 1
