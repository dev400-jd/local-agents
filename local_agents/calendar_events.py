"""Termine aus dem macOS-Kalender (EventKit) lesen.

Das Exchange-Konto muss in Systemeinstellungen -> Internetaccounts mit
aktiviertem Kalender eingerichtet sein. Die Termine verlassen den Rechner nur,
wenn ein Agent, der sie zeigt, ein freigegebenes Modell ausserhalb nutzt (llm.py).
"""

import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from local_agents.holidays import WEEKDAYS

MAX_LOCATION_CHARS = 60

# EKAuthorizationStatus. FULL_ACCESS heisst vor macOS 14 "Authorized", gleicher Wert.
NOT_DETERMINED, RESTRICTED, DENIED, FULL_ACCESS, WRITE_ONLY = 0, 1, 2, 3, 4
NO_ACCESS = (
    "Kein Zugriff auf den Kalender. Freigabe erteilen unter "
    "Systemeinstellungen -> Datenschutz & Sicherheit -> Kalender "
    "(fuer das Terminal, aus dem der Agent gestartet wird)."
)
STATUS_TEXTS = {
    RESTRICTED: "Der Zugriff ist eingeschränkt, etwa durch eine Richtlinie.",
    DENIED: "Die Freigabe ist verweigert.",
    WRITE_ONLY: "Freigegeben ist nur „Termine hinzufügen“, nötig ist „Vollzugriff“.",
}


class CalendarAccessError(RuntimeError):
    """Der Kalender ist nicht lesbar (fehlende Freigabe oder kein macOS)."""


@contextmanager
def released() -> Iterator[None]:
    """Gibt die Objective-C-Objekte frei, die im Block entstehen (Autorelease-Pool).

    Ein Python-Prozess ohne Cocoa-Oberflaeche leert den Pool von PyObjC sonst
    nie, auch nicht, waehrend ``pump`` die Ereignisschleife laufen laesst
    (nachgeprueft mit Foundation-Objekten). In der Kalenderwache blieben so
    die autoreleasten Objekte jedes Abrufs bis zum Prozessende liegen:
    Termin-Arrays, Termine, Datums- und Praedikatobjekte. Ob sie auch den
    ``EKEventStore`` festhielten, ist ungeprueft. Was als Python-Wert aus dem
    Block herausgereicht wird (Texte, Zeiten, ``Event``), bleibt gueltig.
    Ohne PyObjC ein leerer Block.
    """
    try:
        import objc
    except ImportError:
        objc = None
    if objc is None:
        yield
        return
    with objc.autorelease_pool():
        yield


def access_problem(status: int) -> str:
    """Warum mit diesem Freigabestatus nicht gelesen werden kann; leer, wenn es geht oder noch offen ist."""
    if status in (FULL_ACCESS, NOT_DETERMINED):
        return ""
    return f"{NO_ACCESS} {STATUS_TEXTS.get(status, f'macOS meldet Status {status}.')}"


def status_name(status: int | None) -> str:
    """Freigabestatus fuer das Protokoll, etwa "Vollzugriff"."""
    names = {
        NOT_DETERMINED: "nicht entschieden",
        RESTRICTED: "eingeschränkt",
        DENIED: "verweigert",
        FULL_ACCESS: "Vollzugriff",
        WRITE_ONLY: "nur Termine hinzufügen",
    }
    return "unbekannt" if status is None else names.get(status, f"Status {status}")


def access_status() -> int | None:
    """Freigabestatus fuer Termine, ohne macOS zu fragen; None, wenn er nicht lesbar ist."""
    try:
        import EventKit

        with released():
            return int(EventKit.EKEventStore.authorizationStatusForEntityType_(EventKit.EKEntityTypeEvent))
    except Exception:  # nur fuer das Protokoll; ein Fehler hier darf nichts aufhalten
        return None


@dataclass(frozen=True)
class Event:
    """Ein Termin, reduziert auf das, was die Zusammenfassung braucht."""

    start: datetime
    end: datetime
    title: str
    all_day: bool = False
    location: str = ""
    calendar: str = ""
    # Mail-Domains des Organisators und der Teilnehmer (je Person einmal),
    # ohne Namen oder Adressen.
    organizer_domain: str = ""
    attendee_domains: tuple[str, ...] = ()
    # Anzeigename des Organisators, fuer Aufgaben wie "Nachricht an ...".
    # Steht in Datenbank, gedruckten Listen und Aufgabentiteln; die sieht das
    # Modell von Rueckmeldung und Status (ausserhalb nur nach Freigabe, llm.py).
    organizer: str = ""
    organizer_is_me: bool = False
    # Kennung des Termins im Kalender; Serientermine teilen sie sich.
    uid: str = ""
    # Urspruenglicher Beginn: Bei einem einzeln verschobenen Vorkommen einer
    # Serie bleibt er stehen, daran ist der Termin wiederzuerkennen.
    occurrence: datetime | None = None
    # Vorkommen einer Serie bzw. einzeln geaendertes Vorkommen. Ein geaendertes
    # Vorkommen fuehrt im Kalender eine eigene Kennung, nicht die der Serie.
    recurring: bool = False
    detached: bool = False


def next_week(today: date) -> tuple[date, date]:
    """Montag und Sonntag der Woche nach ``today``."""
    monday = today + timedelta(days=7 - today.weekday())
    return monday, monday + timedelta(days=6)


def format_events(
    events: list[Event], max_chars: int, tag: Callable[[Event], str] | None = None
) -> str:
    """Kompakte Textliste, nach Tagen gruppiert, fuer das Kontextbudget gekuerzt.

    ``tag`` liefert optional eine Markierung je Termin, etwa den Arbeitskontext.
    """
    if not events:
        return "Keine Termine im Zeitraum."
    lines: list[str] = []
    current_day: date | None = None
    for event in sorted(events, key=lambda e: (e.start, e.title)):
        day = event.start.date()
        if day != current_day:
            current_day = day
            lines.append(f"{WEEKDAYS[day.weekday()]} {day:%d.%m.%Y}")
        when = "ganztaegig" if event.all_day else f"{event.start:%H:%M}-{event.end:%H:%M}"
        label = tag(event) if tag else ""
        marker = f"[{label}] " if label else ""
        line = f"  {when} {marker}{event.title}"
        if event.location:
            line += f" (Ort: {event.location[:MAX_LOCATION_CHARS]})"
        lines.append(line)
    text = "\n".join(lines)
    if len(text) > max_chars:
        return text[:max_chars] + f"\n[gekuerzt: {len(events)} Termine insgesamt]"
    return text


def fetch_events(start: date, end: date) -> list[Event]:
    """Liest alle Termine von ``start`` bis einschliesslich ``end`` aus EventKit."""
    # Termine, Datums- und Praedikatobjekte gibt der Pool danach frei; heraus gehen nur Python-Werte.
    with released():
        return _read_events(start, end)


def _read_events(start: date, end: date) -> list[Event]:
    try:
        import EventKit
        from Foundation import NSDate
    except ImportError as exc:
        raise CalendarAccessError(
            "EventKit fehlt. Installation: pip install -e '.[calendar]' (nur macOS)."
        ) from exc

    store = EventKit.EKEventStore.alloc().init()
    _request_access(EventKit, store)

    def ns_date(day: date, at: time) -> "NSDate":
        return NSDate.dateWithTimeIntervalSince1970_(datetime.combine(day, at).timestamp())

    predicate = store.predicateForEventsWithStartDate_endDate_calendars_(
        ns_date(start, time.min), ns_date(end, time.max), None
    )

    def local(ns: "NSDate") -> datetime:
        return datetime.fromtimestamp(ns.timeIntervalSince1970())

    return [
        Event(
            start=local(item.startDate()),
            end=local(item.endDate()),
            title=str(item.title() or "(ohne Titel)"),
            all_day=bool(item.isAllDay()),
            location=str(item.location() or ""),
            calendar=str(item.calendar().title() or ""),
            uid=str(item.calendarItemExternalIdentifier() or item.eventIdentifier() or ""),
            occurrence=local(item.occurrenceDate()) if item.occurrenceDate() is not None else None,
            recurring=bool(item.hasRecurrenceRules()),
            detached=bool(item.isDetached()),
            organizer_domain=_domain(item.organizer()),
            organizer=_name(item.organizer()),
            organizer_is_me=bool(item.organizer() is not None and item.organizer().isCurrentUser()),
            attendee_domains=tuple(
                domain for domain in map(_domain, item.attendees() or []) if domain
            ),
        )
        for item in store.eventsMatchingPredicate_(predicate) or []
        if item.status() != EventKit.EKEventStatusCanceled
    ]


def watch_changes(on_change: Callable[[], None]):
    """Ruft ``on_change`` auf, sobald macOS eine Aenderung am Kalender meldet.

    Die Meldungen kommen nur an, waehrend ``pump`` laeuft. Der Rueckgabewert
    muss am Leben bleiben, solange beobachtet wird.
    """
    try:
        import EventKit
        from Foundation import NSNotificationCenter
    except ImportError as exc:
        raise CalendarAccessError(
            "EventKit fehlt. Installation: pip install -e '.[calendar]' (nur macOS)."
        ) from exc

    with released():  # Store und Beobachter haelt der Rueckgabewert, nicht der Pool
        store = EventKit.EKEventStore.alloc().init()
        _request_access(EventKit, store)
        observer = NSNotificationCenter.defaultCenter().addObserverForName_object_queue_usingBlock_(
            EventKit.EKEventStoreChangedNotification, store, None, lambda notification: on_change()
        )
        return store, observer


def unwatch(handle) -> None:
    """Beendet eine Beobachtung aus ``watch_changes``; danach darf der Store gehen."""
    from Foundation import NSNotificationCenter

    _store, observer = handle
    with released():
        NSNotificationCenter.defaultCenter().removeObserver_(observer)


def pump(seconds: float) -> None:
    """Laesst die Ereignisschleife so lange laufen, damit Kalendermeldungen ankommen."""
    from Foundation import NSDate, NSRunLoop

    with released():
        NSRunLoop.currentRunLoop().runUntilDate_(NSDate.dateWithTimeIntervalSinceNow_(seconds))


def _domain(participant) -> str:
    """Mail-Domain eines EventKit-Teilnehmers, leer ohne Mailadresse."""
    url = "" if participant is None else str(participant.URL() or "")
    return url.rsplit("@", 1)[1].lower() if "@" in url else ""


def _name(participant) -> str:
    """Anzeigename eines EventKit-Teilnehmers, leer ohne Namen."""
    return "" if participant is None else str(participant.name() or "").strip()


def _error_text(error) -> str:
    """Grund aus dem NSError der Freigabe-Anfrage, fuer das Protokoll; leer ohne Fehler."""
    if error is None:
        return ""
    try:
        return f"macOS meldet: {error.localizedDescription()} ({error.domain()} {error.code()})."
    except Exception:  # ein unerwartetes Objekt darf die Meldung nicht verhindern
        return f"macOS meldet: {error}."


def _request_access(kit, store, wait: float = 120) -> None:
    """Prueft die Kalenderfreigabe und fragt nur, wenn noch nicht entschieden ist.

    Ist der Vollzugriff schon erteilt, geht keine Anfrage an macOS; die hat
    im Dauerbetrieb der Wache "nicht erteilt" geliefert, obwohl die Freigabe
    bestand. Ist der Zugriff dann trotzdem gestoert, zeigt sich das nicht
    mehr hier, sondern als Fehler oder leeres Ergebnis beim Lesen; beides
    zaehlt die Wache (``watch.Calendar``). Fehlt die Freigabe, nennt die
    Meldung den Status bzw. den Grund von macOS. ``kit`` ist das Modul
    EventKit (in Tests ein Ersatz).
    """
    status = kit.EKEventStore.authorizationStatusForEntityType_(kit.EKEntityTypeEvent)
    if status == FULL_ACCESS:
        return
    if access_problem(status):
        raise CalendarAccessError(access_problem(status))
    done = threading.Event()
    result: dict[str, object] = {}

    def handler(granted: bool, error) -> None:
        result["granted"] = granted
        result["error"] = error
        done.set()

    # macOS zeigt dazu einmalig einen Dialog.
    if hasattr(store, "requestFullAccessToEventsWithCompletion_"):
        store.requestFullAccessToEventsWithCompletion_(handler)
    else:  # vor macOS 14
        store.requestAccessToEntityType_completion_(kit.EKEntityTypeEvent, handler)
    if not done.wait(timeout=wait):
        raise CalendarAccessError("Keine Antwort auf die Kalenderfreigabe.")
    if not result.get("granted"):
        raise CalendarAccessError(" ".join(filter(None, (NO_ACCESS, _error_text(result.get("error"))))))
