"""Ausloeser des Hintergrunddienstes, je Name und Schluessel hoechstens einmal.

Tabelle ``triggers`` in der Agenten-Datenbank: Was dort steht, hat schon
gefeuert. So feuert ein Ausloeser auch nach einem Neustart des Dienstes oder
nach dem Ruhezustand nicht doppelt, und was verpasst wurde, laesst sich
nachholen.

- ``neustart``: Neustart der Wache wegen verlorenen Kalenderzugriffs, je
  Zeitpunkt (``watch.py`` zaehlt sie, hoechstens drei in sechs Stunden).
"""

from dataclasses import dataclass
from datetime import datetime

from local_agents.store import Store

RESTART = "neustart"


@dataclass(frozen=True)
class Fired:
    name: str
    key: str
    fired_at: datetime
    outcome: str = ""


def _aware(moment: datetime) -> datetime:
    return moment if moment.tzinfo is not None else moment.astimezone()


def fire(store: Store, name: str, key: str, now: datetime, outcome: str = "") -> bool:
    """Vermerkt, dass der Ausloeser ``name`` fuer ``key`` gefeuert hat; False, wenn schon vermerkt."""
    with store.db:
        return store.db.execute(
            "INSERT OR IGNORE INTO triggers (name, key, fired_at, outcome) VALUES (?, ?, ?, ?)",
            (name, key, _aware(now).isoformat(timespec="seconds"), outcome),
        ).rowcount == 1


def has_fired(store: Store, name: str, key: str) -> bool:
    return store.db.execute("SELECT 1 FROM triggers WHERE name = ? AND key = ?", (name, key)).fetchone() is not None


def fired(store: Store, name: str) -> list[Fired]:
    """Alle Vermerke eines Ausloesers, die aeltesten zuerst."""
    rows = store.db.execute(
        "SELECT * FROM triggers WHERE name = ? ORDER BY fired_at, key", (name,)
    ).fetchall()
    return [Fired(row["name"], row["key"], _aware(datetime.fromisoformat(row["fired_at"])), row["outcome"]) for row in rows]
