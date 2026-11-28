"""Einstieg „Mein Tag“.

Aufruf:
  python -m local_agents          Mein Tag: Tagesansicht, dann Aufgabe für Aufgabe (braucht ein Terminal)
  python -m local_agents heute    nur die Tagesansicht, ohne Modell und ohne Rückfrage

Der Datei-Agent heißt jetzt: python -m local_agents.agent "Frage" [Verzeichnis]
"""

import sys
from collections.abc import Callable

from local_agents.errors import guarded

TODAY = "heute"
HELP = ("-h", "--help", "--hilfe", "hilfe")
MOVED = (
    'Hinweis: Der Datei-Agent heißt jetzt „python -m local_agents.agent "Frage" [Verzeichnis]“. '
    "Dieser Aufruf geht noch eine Version lang; „python -m local_agents“ allein öffnet „Mein Tag“."
)
NO_TERMINAL = "Ohne Terminal nur die Tagesansicht; „Mein Tag“ mit Rückfragen braucht ein Terminal."


def _session(argv: list[str]) -> int:
    from local_agents import session

    return session.main(argv[:1])


def _today(argv: list[str]) -> int:
    from local_agents import day

    return day.main(argv)


def _demo(argv: list[str]) -> int:
    from local_agents import agent

    return agent.main(argv)


def main(
    argv: list[str],
    isatty: Callable[[], bool] = lambda: sys.stdin.isatty() and sys.stdout.isatty(),
    session: Callable[[list[str]], int] = _session,
    today: Callable[[list[str]], int] = _today,
    demo: Callable[[list[str]], int] = _demo,
) -> int:
    args = argv[1:]
    if not args:
        if isatty():
            return session(argv)
        code = today([argv[0], TODAY])
        print(NO_TERMINAL, file=sys.stderr)
        return code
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
