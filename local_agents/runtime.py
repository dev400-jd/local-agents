"""Laufzeit der Modellaufrufe: Abbruch und Schrittmeldungen, ohne Inhalte.

``run_model(agent, prompt, **kw)`` ersetzt ``agent.run_sync(prompt, **kw)`` an allen
Aufrufstellen der Agenten. Ohne Haken (``RUN_HOOKS`` leer: Kommandozeile, einfache
Eingabe, Messung, Tests) reicht es den Aufruf unveraendert an ``run_sync`` weiter.
Eine Oberflaeche setzt je Befehl frische Haken (``RunHooks``): einen Abbruch (Esc)
und ``on_event`` fuer die Schrittzeilen. Ein Abbruch endet mit ``RunCancelled``; ist
der Befehl schon abgebrochen, startet kein weiterer Lauf mehr (``NOT_STARTED``).

Jeder Lauf bekommt ein frisches ``CancellationToken``, denn pydantic-ai sieht ein
Token nur fuer einen Lauf vor („Single-use“ im Docstring von ``run_sync``); ob der
Befehl abgebrochen ist, merkt sich ``RunHooks`` selbst.

Die Schritte meldet ``StepReport``, eine Faehigkeit mit ``wrap_model_request`` und
``wrap_tool_execute``. Diese schalten den Lauf nicht auf Streaming um (das tun nur
``on_event``, ``wrap_run_event_stream`` und ``event_stream_handler``,
pydantic_ai/run.py:748); die Modelle antworten wie bisher in einem Stueck, die
Pruefer sehen ganze Antworten. Gemeldet werden nur Agent, Modell, Konto,
Werkzeugname und Dauer, nie Prompt, Antwort oder Argumente.

Was ein Abbruch erreicht:

- Er greift sofort, solange der Lauf auf eine asynchrone Antwort wartet (Ollama, die
  OpenAI-API). Ein Schritt, der in einem Thread blockiert (``claude -p`` des
  Claude-Abos, synchrone Werkzeuge: anyio mit ``abandon_on_cancel=False``), laeuft
  erst zu Ende; danach endet der Lauf mit ``RunCancelled`` und die Antwort ist
  verworfen.
- Die Aufrufstellen der Sitzung speichern erst nach der Antwort, nach einem Abbruch
  also nichts; nur der Lauf des Agenten steht im Protokoll auf „fehler“. Schreibt
  dagegen ein Werkzeug waehrend des Laufs (heute nur ``plan_week`` des
  Planungs-Agenten, aus der Sitzung nicht erreichbar), bleibt stehen, was es vor
  dem Abbruch geschrieben hat. Unter Haken sollen deshalb nur Agenten laufen, deren
  Werkzeuge nur lesen.

Die Haken gelten fuer den Kontext, in dem sie gesetzt sind (ContextVar). Das passt,
weil die Sitzung ihre Befehle in einem Thread nacheinander ausfuehrt und zwischen
zwei Befehlen auf die naechste Eingabe wartet. Wer Laeufe in anderen Threads
startet, muss die Haken ausdruecklich mitgeben (``hooks(...)``).

Dieses Modul importiert nur pydantic-ai und die Standardbibliothek, kein Modul aus
``local_agents``; so entsteht kein Kreis mit agent.py und llm.py.
"""

import asyncio
import threading
import time
import warnings
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any

from pydantic_ai import Agent, CancellationToken
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.exceptions import RunCancelled, UserError
from pydantic_ai.run import AgentRunResult

START, REQUEST, TOOL, DONE, CANCELLED, FAILED = "start", "anfrage", "werkzeug", "fertig", "abgebrochen", "fehler"
NOT_STARTED = "Abgebrochen, bevor das Modell gefragt wurde."
# Konto eines Modells, das sich nicht bestimmen laesst (nur ein Name): nie als lokal ausgeben.
UNKNOWN = "?"
MAX_WRAPPERS = 20  # so viele Huellen um ein Modell durchlaeuft model_identity hoechstens


@dataclass(frozen=True)
class Step:
    """Ein Schritt eines Modelllaufs fuer die Anzeige; nie Inhalte (kein Prompt, keine Antwort, keine Argumente)."""

    kind: str  # START, REQUEST, TOOL, DONE, CANCELLED, FAILED
    agent: str  # Kurzname wie in llm.AGENT_CLASSES, etwa "termin"; leer ohne Namen
    model: str = ""  # Modellname, etwa "gpt-oss:20b"
    account: str = ""  # Konto ausserhalb (llm.ACCOUNTS), leer = lokal, UNKNOWN = nicht bestimmbar
    tool: str = ""  # Name des Werkzeugs (TOOL)
    request: int = 0  # die wievielte Modellanfrage dieses Laufs (REQUEST)
    seconds: float = 0.0  # Dauer seit START (DONE, CANCELLED, FAILED)
    error: str = ""  # nur der Klassenname (FAILED)


def _ignore(step: Step) -> None:
    pass


class RunHooks:
    """Haken eines Befehls: Abbruch und Schrittmeldungen.

    ``cancel`` gilt fuer den ganzen Befehl: Der laufende Lauf bricht ab, und jeder
    weitere Lauf startet nicht mehr. ``on_event`` bekommt jeden ``Step``; es laeuft
    im Thread des Laufs und darf nicht blockieren. Ein Fehler darin stoert den Lauf
    nicht.
    """

    def __init__(self, on_event: Callable[[Step], None] = _ignore) -> None:
        self.on_event = on_event
        self._lock = threading.Lock()
        self._cancelled = False
        self._token: CancellationToken | None = None  # Token des laufenden Laufs

    def cancel(self) -> bool:
        """Bricht den Befehl ab; aus jedem Thread, beliebig oft.

        True, wenn der Abbruch beim laufenden Lauf angekommen ist oder keiner laeuft;
        False, wenn pydantic-ai den laufenden Lauf nicht erreicht hat (UserError) oder
        seine Schleife schon zu ist. Abgebrochen ist der Befehl auch dann: Ein
        weiterer Lauf startet nicht mehr.
        """
        with self._lock:
            self._cancelled = True
            token = self._token
        if token is None:
            return True
        try:
            token.cancel()
        except (UserError, RuntimeError):
            return False
        return True

    @property
    def cancelled(self) -> bool:
        with self._lock:
            return self._cancelled

    def emit(self, step: Step) -> None:
        try:
            self.on_event(step)
        except Exception:  # eine Anzeige darf keinen Lauf stoeren
            pass

    def begin(self) -> CancellationToken | None:
        """Ein frisches Token fuer den naechsten Lauf; None, wenn der Befehl schon abgebrochen ist.

        Kommt ``cancel`` zwischen ``begin`` und dem Start des Laufs, ist das Token schon
        abgebrochen, und pydantic-ai startet den Lauf nicht.
        """
        with self._lock:
            if self._cancelled:
                return None
            self._token = CancellationToken()
            return self._token

    def end(self, token: CancellationToken) -> None:
        """Der Lauf mit ``token`` ist zu Ende."""
        with self._lock:
            if self._token is token:
                self._token = None


RUN_HOOKS: ContextVar[RunHooks | None] = ContextVar("local_agents.run_hooks", default=None)


@contextmanager
def hooks(value: RunHooks) -> Iterator[RunHooks]:
    """Setzt Haken fuer den Block (Tests, spaetere Einstiege) und stellt danach die vorigen wieder her."""
    reset = RUN_HOOKS.set(value)
    try:
        yield value
    finally:
        RUN_HOOKS.reset(reset)


def model_identity(model: object) -> tuple[str, str]:
    """Name und Konto eines Modells; Konto leer = lokal.

    Das Konto steht an der Cloud-Huelle (llm.CloudModel hat ``account``); weitere
    Huellen darum herum durchlaeuft es ueber ``wrapped``. Ein Modell, das nur als
    Name kommt, ist nicht bestimmbar (``UNKNOWN``) und gilt nie als lokal.
    """
    if model is None:
        return "", ""
    if isinstance(model, str):
        return model, UNKNOWN
    name = str(getattr(model, "model_name", "") or "")
    current = model
    for _ in range(MAX_WRAPPERS):
        if current is None:
            return name, ""
        account = getattr(current, "account", "")
        if isinstance(account, str) and account:
            return name, account
        current = getattr(current, "wrapped", None)
    return name, UNKNOWN  # zu viele Huellen (oder eine, die auf sich selbst zeigt): nicht bestimmbar


class StepReport(AbstractCapability[Any]):
    """Meldet Modellanfragen und Werkzeugaufrufe eines Laufs, ohne Inhalte.

    Nutzt nur ``wrap_model_request`` und ``wrap_tool_execute``: Beide schalten den
    Lauf nicht auf Streaming um.
    """

    def __init__(self, hooks: RunHooks, agent: str) -> None:
        self.hooks, self.agent, self.requests = hooks, agent, 0

    async def wrap_model_request(self, ctx, *, request_context, handler):
        self.requests += 1
        name, account = model_identity(request_context.model)
        self.hooks.emit(Step(REQUEST, self.agent, name, account, request=self.requests))
        return await handler(request_context)

    async def wrap_tool_execute(self, ctx, *, call, tool_def, args, handler):
        self.hooks.emit(Step(TOOL, self.agent, tool=call.tool_name))
        return await handler(args)


def run_model(agent: Agent, prompt: Any = None, /, **kw: Any) -> AgentRunResult[Any]:
    """``agent.run_sync(prompt, **kw)``; mit gesetzten Haken abbrechbar und mit Schrittmeldungen.

    Ohne Haken genau ``run_sync``. Mit Haken bekommt der Lauf ein frisches Token
    (ausser der Aufrufer gibt selbst eines mit) und die Faehigkeit ``StepReport``;
    gemeldet werden START, dann REQUEST/TOOL, am Ende DONE, CANCELLED oder FAILED.
    Ist der Befehl schon abgebrochen, startet der Lauf nicht: CANCELLED und
    ``RunCancelled(NOT_STARTED)``.
    """
    current = RUN_HOOKS.get()
    if current is None:
        return agent.run_sync(prompt, **kw)  # genau wie bisher
    label = agent.name or ""
    name, account = model_identity(kw["model"] if kw.get("model") is not None else agent.model)
    token = current.begin()
    if token is None:
        current.emit(Step(CANCELLED, label, name, account))
        raise RunCancelled(NOT_STARTED)
    kw.setdefault("cancellation_token", token)
    kw.setdefault("infer_name", False)  # sonst hiesse ein Agent ohne Namen wie die Variable hier
    kw["capabilities"] = [*(kw.get("capabilities") or ()), StepReport(current, label)]
    started = time.monotonic()
    current.emit(Step(START, label, name, account))
    try:
        result = agent.run_sync(prompt, **kw)
    except RunCancelled:
        current.emit(Step(CANCELLED, label, name, account, seconds=time.monotonic() - started))
        raise
    except BaseException as exc:
        current.emit(Step(FAILED, label, name, account, seconds=time.monotonic() - started, error=type(exc).__name__))
        raise
    finally:
        current.end(token)
    current.emit(Step(DONE, label, name, account, seconds=time.monotonic() - started))
    return result


def close_thread_loop() -> None:
    """Schliesst die Ereignisschleife, die ``run_sync`` in diesem Thread angelegt hat; am Ende eines Threads.

    ``run_sync`` legt in einem Thread ausser dem Haupt-Thread eine eigene Schleife an
    und nutzt sie fuer jeden weiteren Lauf dort (pydantic_graph/_utils.py:65-87).
    Ein Thread wie die Sitzung der Oberflaeche ruft das zum Schluss auf; im
    Haupt-Thread tut es nichts.
    """
    if threading.current_thread() is threading.main_thread():
        return
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)
            loop = asyncio.get_event_loop()
    except RuntimeError:  # dieser Thread hat keine Schleife
        return
    asyncio.set_event_loop(None)
    if loop.is_running() or loop.is_closed():
        return
    try:
        loop.run_until_complete(loop.shutdown_asyncgens())
    finally:
        loop.close()
