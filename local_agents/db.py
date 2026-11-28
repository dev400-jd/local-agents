"""Gemeinsame Verbindung zu den SQLite-Dateien des Projekts.

Agenten-Datenbank, Asana-Spiegel, Suchindex und das Asana-Protokoll oeffnen
ihre Datei hier. Der Hintergrunddienst und ein Agent im Terminal greifen so
gleichzeitig zu, ohne dass ein Leser einen Schreiber sperrt:

- ``journal_mode = WAL``: Lesende sehen den letzten bestaetigten Stand,
  waehrend ein anderer Prozess schreibt. Die Einstellung bleibt in der Datei
  stehen; daneben liegen im Betrieb ``<datei>-wal`` und ``<datei>-shm``.
  Wer eine Datenbank zuruecksetzt, loescht diese beiden mit.
- ``synchronous = NORMAL``: im WAL-Modus sicher gegen Abstuerze des Programms;
  nur ein Stromausfall kann die letzten Schreibvorgaenge kosten, nie die Datei.
- ``timeout = 10``: Ein zweiter Schreiber wartet bis zu zehn Sekunden auf den
  ersten, statt sofort mit "database is locked" abzubrechen.

``:memory:`` (Tests) bleibt ohne WAL, das gibt es dort nicht.
"""

import sqlite3
from pathlib import Path

MEMORY = ":memory:"
TIMEOUT_SECONDS = 10.0


def connect(path: Path | str, cross_thread: bool = False) -> sqlite3.Connection:
    """Oeffnet die Datei (der Ordner muss existieren) mit WAL, ``synchronous = NORMAL`` und Wartezeit.

    ``cross_thread`` erlaubt die Verbindung auch in anderen Threads als dem,
    der sie geoeffnet hat (``check_same_thread = False``); wer das setzt, sorgt
    selbst dafuer, dass immer nur ein Thread zugreift.
    """
    db = sqlite3.connect(str(path), timeout=TIMEOUT_SECONDS, check_same_thread=not cross_thread)
    db.row_factory = sqlite3.Row
    if str(path) != MEMORY:
        try:
            db.execute("PRAGMA journal_mode = WAL")
        except sqlite3.OperationalError:
            # Haelt ein anderer Prozess die Datei noch im alten Modus belegt, bleibt
            # sie fuer diese Verbindung, wie sie ist; die naechste versucht es wieder.
            pass
        db.execute("PRAGMA synchronous = NORMAL")
    return db
