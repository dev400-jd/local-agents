"""Einstieg „Mein Tag“.

Aufruf:
  python -m local_agents            Mein Tag im Vollbild: Tagesansicht, dann Aufgabe für Aufgabe (braucht ein Terminal)
  python -m local_agents --einfach  Mein Tag ohne Vollbild (einfache Eingabe)
  python -m local_agents heute      nur die Tagesansicht, ohne Modell und ohne Rückfrage

Das Vollbild braucht das Extra ui (pip install -e '.[ui]'); ohne es läuft die einfache Eingabe.
Der Datei-Agent heißt jetzt: python -m local_agents.agent "Frage" [Verzeichnis]
"""

import importlib.util
import sys
from collections.abc import Callable

from local_agents.errors import HELP, guarded

TODAY = "heute"
EASY = "--einfach"
MOVED = (
    'Hinweis: Der Datei-Agent heißt jetzt „python -m local_agents.agent "Frage" [Verzeichnis]“. '
    "Dieser Aufruf geht noch eine Version lang; „python -m local_agents“ allein öffnet „Mein Tag“."
)
NO_TERMINAL = "Ohne Terminal nur die Tagesansicht; „Mein Tag“ mit Rückfragen braucht ein Terminal."
UI_HINT = (
    "Hinweis: Die Vollbild-Oberfläche ist nicht installiert; „Mein Tag“ läuft als einfache Eingabe. "
    "Installation: pip install -e '.[ui]'"
)
UI_BROKEN = (
    "Hinweis: Die Vollbild-Oberfläche lässt sich nicht laden ({reason}); „Mein Tag“ läuft als einfache Eingabe. "
    "Neu installieren: pip install -e '.[ui]'"
)


class UiMissing(Exception):
    """Textual laesst sich nicht laden, obwohl es gefunden wurde (etwa eine unpassende Version)."""


def _session(argv: list[str]) -> int:
    from local_agents import session

    return session.main(argv[:1])


def _today(argv: list[str]) -> int:
    from local_agents import day

    return day.main(argv)


def _demo(argv: list[str]) -> int:
    from local_agents import agent

    return agent.main(argv)


def _ui_available() -> bool:
    return importlib.util.find_spec("textual") is not None


def _tui(argv: list[str]) -> int:
    try:
        from local_agents import tui
    except ImportError as exc:
        raise UiMissing(str(exc)) from exc
    return tui.main(argv[:1])


def main(
    argv: list[str],
    isatty: Callable[[], bool] = lambda: sys.stdin.isatty() and sys.stdout.isatty(),
    session: Callable[[list[str]], int] = _session,
    today: Callable[[list[str]], int] = _today,
    demo: Callable[[list[str]], int] = _demo,
    tui: Callable[[list[str]], int] = _tui,
    ui_available: Callable[[], bool] = _ui_available,
) -> int:
    args = argv[1:]
    if not args or args == [EASY]:
        if not isatty():
            code = today([argv[0], TODAY])
            print(NO_TERMINAL, file=sys.stderr)
            return code
        if args == [EASY]:
            return session(argv[:1])
        if not ui_available():
            print(UI_HINT, file=sys.stderr)
            return session(argv[:1])
        try:
            return tui(argv[:1])
        except UiMissing as exc:  # gefunden, aber nicht ladbar: die einfache Eingabe, mit dem Grund
            print(UI_BROKEN.format(reason=exc), file=sys.stderr)
            return session(argv[:1])
    if args[0] == EASY:
        # --einfach mit weiteren Argumenten ist kein Aufruf der Datei-Demo.
        print(__doc__, file=sys.stderr)
        return 2
    if args[0] == TODAY:
        if len(args) == 1:
            return today(argv)
        # "heute" ist ein Befehl, keine Frage an den Datei-Agenten.
        print(__doc__, file=sys.stderr)
        return 2
    if args[0] in HELP:
        print(__doc__)
        return 0
    if len(args) <= 2:
        # Der alte Aufruf der Datei-Demo, mit Hinweis auf den neuen.
        print(MOVED, file=sys.stderr)
        return demo(["local_agents.agent", *args])
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(guarded(main, sys.argv))
