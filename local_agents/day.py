"""Mein Tag: die Tagesansicht, nur aus Code.

Aufruf: python -m local_agents heute

``build`` stellt zusammen, was heute ansteht, ohne Sprachmodell und ohne
Ausgabe; ``lines`` macht daraus die Zeilen fuers Terminal. Vorher gleicht
``build`` den Kalender selbst ab (``sync.refresh``): Die Aufgaben sollen nicht
davon abhaengen, ob die Kalenderwache gerade Zugriff hat; das Terminal hat
seine eigene Kalenderfreigabe. Den Kalender liest es dabei nur einmal, die
Termine von heute kommen aus demselben Abruf.

Die Ansicht zeigt:

- die Termine von heute, live aus dem Kalender und mit Kontext; ist der
  Kalender nicht lesbar, den gespeicherten Stand (dort stehen nur Termine mit
  Aufgabe, keine ganztaegigen und keine aus ``plan_skip``),
- was jetzt dran ist, in der Reihenfolge des Status-Agenten, ohne dessen Satz,
- Nachrichtenentwuerfe, die auf Freigabe warten (Termin steht noch bevor),
- eigene Asana-Aufgaben, die heute faellig oder ueberfaellig sind, als eigener
  Abschnitt aus dem Spiegel; ohne Spiegel entfaellt er, ein nie abgeglichener
  nennt nur den Aufruf zum Abgleich,
- die offenen Bemerkungen fuer das Daily, wenn heute eines im Kalender steht,
- Hinweise, wenn die Woche nicht geplant ist oder ein Plan auf Freigabe wartet,
- eine Zeile zum Stand der Daten und eine zum Modell je Agent.

Fremder Text (Termintitel, Asana) kommt ohne Steuerzeichen auf den Schirm
(``clean``): Eine Escape-Folge in einem Titel kann das Terminal nicht umstellen.
"""

import re
import sys
import unicodedata
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from local_agents import freshness, llm, sync
from local_agents.asana_mirror import Mirror, MirroredTask, age_text, mirror_path
from local_agents.asana_tasks import ME, TaskFilter, task_lines
from local_agents.asana_tasks import run as filter_tasks
from local_agents.calendar_agent import is_holiday_entry, relevant_events
from local_agents.calendar_events import CalendarAccessError, Event, fetch_events
from local_agents.errors import guarded
from local_agents.holidays import WEEKDAYS
from local_agents.meeting_types import keyword_hint
from local_agents.planner_agent import MOVE
from local_agents.profile import Profile, load_profile
from local_agents.status_agent import OBSOLETE, OVERDUE, TODAY, PlanState, StatusItem, item_line, next_tasks, plan_state
from local_agents.store import IN_PROGRESS, NOTE_OPEN, Store, StoryNote, Task

# So viele Aufgaben zeigt "Jetzt dran"; der Rest steht als Zahl darunter.
MAX_DUE = 5
MAX_ASANA = 8
STORED_HINT = "gespeicherter Stand, nur Termine mit Aufgabe"
UNAPPROVED = " (nicht freigegeben)"
MIRROR_HINT = "python -m local_agents.asana_mirror"
# Der Spiegel wird aus seiner Datei geoeffnet, wenn es sie gibt (Standard von ``build``).
MIRROR_FILE = object()

# Escape-Folgen (CSI und OSC, auch in der 8-Bit-Form, sonst ESC mit Folgezeichen) und Zeichen,
# die die Schreibrichtung umstellen.
ESCAPES = re.compile(
    r"(?:\x1b\[|\x9b)[0-?]*[ -/]*[@-~]"
    r"|(?:\x1b\]|\x9d)[^\x07\x1b\x9c]*(?:\x07|\x1b\\|\x9c)?"
    r"|\x1b[ -/]*[0-~]?"
)
BIDI = dict.fromkeys(map(ord, "‪‫‬‭‮⁦⁧⁨⁩‎‏"))


def clean(text: str, keep_newlines: bool = False) -> str:
    """Text ohne Escape-Folgen und Steuerzeichen; Tabulatoren und Zeilenwechsel werden Leerzeichen.

    Mit ``keep_newlines`` bleiben Zeilenwechsel stehen (mehrzeilige Texte wie ein Entwurf).
    """
    text = ESCAPES.sub("", text.replace("\r\n", "\n")).translate(BIDI)
    kept = []
    for char in text:
        if char == "\n" and keep_newlines:
            kept.append(char)
        elif char in "\t\n\r\v\f":
            kept.append(" ")
        elif unicodedata.category(char) != "Cc":
            kept.append(char)
    return "".join(kept)


@dataclass(frozen=True)
class Meeting:
    """Ein Termin von heute, wie die Ansicht ihn zeigt."""

    start: datetime
    end: datetime
    title: str
    all_day: bool = False
    label: str = ""  # Kontext oder Feiertag; leer ohne Kontexte im Profil


@dataclass(frozen=True)
class AsanaSection:
    """Eigene Asana-Aufgaben aus dem Spiegel: ueberfaellig und heute faellig."""

    overdue: tuple[MirroredTask, ...]
    today: tuple[MirroredTask, ...]
    synced: datetime | None  # letzter Abgleich des Spiegels


@dataclass(frozen=True)
class DayView:
    """Was heute ansteht; alles vom Code zusammengestellt."""

    now: datetime
    agenda: tuple[Meeting, ...]
    agenda_problem: str  # leer = live aus dem Kalender; sonst warum der gespeicherte Stand gilt
    due: tuple[StatusItem, ...]  # offene Aufgaben ohne hinfaellige, die dringendsten zuerst
    inbox: tuple[Task, ...]  # Nachrichtenentwuerfe, die auf Freigabe warten
    asana: AsanaSection | None  # None = kein Spiegel
    daily_notes: tuple[StoryNote, ...]
    plan: PlanState
    synced: tuple[str, ...]  # was der Kalenderabgleich geaendert hat
    status: str  # Stand der Daten, eine Zeile
    models: str  # Modell je Agent, eine Zeile
    due_lines: tuple[str, ...] = ()  # die ersten ``MAX_DUE`` Aufgaben als Zeile, mit Kontext aus dem Profil

    @property
    def banners(self) -> tuple[str, ...]:
        """Hinweise, die oben stehen: Woche nicht geplant, Plan wartet auf Freigabe."""
        banner = self.plan.banner()
        return (banner,) if banner else ()


class _Calendar:
    """Liest den Kalender und merkt sich, was er geliefert hat oder warum nicht.

    Der Abgleich liest von heute bis zum letzten geplanten Tag; die Termine von
    heute kommen dann aus demselben Abruf. Scheitert ein Abruf am Zugriff, wird
    nicht noch einmal gefragt (die erste Anfrage kann bis zu 120 s warten).
    """

    def __init__(self, fetch: Callable[[date, date], list[Event]]) -> None:
        self.fetch = fetch
        self.read: list[tuple[date, date, list[Event]]] = []
        self.error: CalendarAccessError | None = None

    def __call__(self, start: date, end: date) -> list[Event]:
        if self.error is not None:
            raise self.error
        try:
            events = self.fetch(start, end)
        except CalendarAccessError as exc:
            self.error = exc
            raise
        self.read.append((start, end, events))
        return events

    def day(self, day: date) -> list[Event]:
        """Die Termine eines Tages, auch solche, die vorher beginnen und hineinreichen."""
        for start, end, events in self.read:
            if start <= day <= end:
                begin = datetime.combine(day, time.min)
                return [event for event in events if event.start < begin + timedelta(days=1) and event.end > begin]
        return self(day, day)


def _label(profile: Profile, context: str) -> str:
    if not profile.contexts:
        return ""
    try:
        return profile.label(context)
    except KeyError:  # Kontext wurde inzwischen aus dem Profil entfernt
        return context


def live_agenda(events: list[Event], profile: Profile) -> list[Meeting]:
    """Die Termine aus dem Kalender: Feiertage anderer Bundeslaender und doppelte Eintraege fallen weg."""
    seen: set[tuple] = set()
    agenda = []
    for event in sorted(relevant_events(events, profile.state), key=lambda e: (e.start, e.title)):
        key = (event.start, event.end, event.title.strip())
        if key in seen:
            continue
        seen.add(key)
        if is_holiday_entry(event):
            label = "Feiertag"
        else:
            label = _label(profile, profile.classify(event.title, event.organizer_domain, event.attendee_domains))
        agenda.append(Meeting(event.start, event.end, event.title.strip(), event.all_day, label))
    return agenda


def stored_agenda(store: Store, profile: Profile, day: date) -> list[Meeting]:
    """Die gespeicherten Termine des Tages: nur die, zu denen es Aufgaben gibt."""
    return [
        Meeting(event.start, event.end, event.title, False, _label(profile, event.context))
        for event in store.events(day, day)
    ]


def inbox(store: Store, now: datetime) -> list[Task]:
    """Nachrichtenentwuerfe, die auf Freigabe warten: Termin steht noch bevor."""
    upcoming = {event.id for event in store.events(now.date(), date.max) if event.start > now}
    return [
        task
        for task in store.tasks((IN_PROGRESS,))
        if task.kind == MOVE and task.result and task.event_id in upcoming
    ]


def asana_section(mirror: Mirror, today: date) -> AsanaSection:
    """Eigene Aufgaben aus dem Spiegel, ueberfaellig und heute faellig; gefiltert vom Code."""
    tasks = mirror.tasks()
    overdue = filter_tasks(TaskFilter(wem=ME, faellig="überfällig"), tasks, today).tasks
    due_today = filter_tasks(TaskFilter(wem=ME, faellig="heute"), tasks, today).tasks
    return AsanaSection(tuple(overdue), tuple(due_today), mirror.last_sync())


def daily_notes(store: Store, agenda: list[Meeting], today: date) -> list[StoryNote]:
    """Offene Bemerkungen fuer das Daily heute; leer, wenn heute kein Daily im Kalender steht."""
    if not any((hint := keyword_hint(meeting.title)) and hint.id == "daily" for meeting in agenda):
        return []
    return store.story_notes((NOTE_OPEN,), daily_date=today)


def model_line(profile: Profile) -> str:
    """Welches Modell die Agenten nutzen und ob es lokal laeuft, in einer Zeile.

    Zuerst das Standardmodell, dann jeder abweichende Eintrag mit seinen Agenten;
    ein Modell ausserhalb ohne Freigabe ist als solches gekennzeichnet. Gilt das
    fuer die meisten Agenten des Standardmodells, steht die Kennzeichnung schon
    dort und nicht bei jedem Agenten. Liest nur Profil und Freigabe-Datei:
    keinen Schluessel, keine Anmeldung und keine CLI (das tut ``llm.overview``).
    """
    consent = llm.load_consent()
    shown: dict[str, str] = {}
    for agent in llm.AGENT_CLASSES:
        text = llm.badge(profile, agent)
        try:
            choice = llm.choose(profile.model_for(agent))
        except llm.LlmError:
            choice = None
        if choice is not None and choice.remote and llm.consent_problem(consent, choice.account, agent, where=choice.where):
            text += UNAPPROVED
        shown[agent] = text
    base = llm.badge(profile)
    counts = Counter(shown.values())
    if counts[base + UNAPPROVED] > counts[base]:
        base += UNAPPROVED
    other: dict[str, list[str]] = {}
    for agent, text in shown.items():
        if text != base:
            other.setdefault(text, []).append(agent)
    parts = [base, *(f"{', '.join(agents)}: {text}" for text, agents in other.items())]
    return "Modell: " + "; ".join(parts)


def build(
    now: datetime,
    store: Store,
    profile: Profile,
    fetch: Callable[[date, date], list[Event]] = fetch_events,
    mirror: Mirror | None | object = MIRROR_FILE,
    status_line: Callable[[Store, datetime], str] | None = None,
    models: Callable[[Profile], str] = model_line,
) -> DayView:
    """Die Tagesansicht; ruft kein Modell auf und gibt nichts aus.

    Gleicht vorher den Kalender ab (``sync.refresh``, Meldungen landen in
    ``DayView.synced``). ``mirror``: der Asana-Spiegel, None ohne Spiegel;
    ohne Angabe der aus seiner Datei, falls es sie gibt. ``status_line`` liefert
    die Zeile zum Stand der Daten; ohne Angabe ``freshness.status_line``
    (Frische je Quelle, die Hintergrunddienst und Terminal eintragen).
    """
    own = mirror is MIRROR_FILE
    if own:
        mirror = Mirror() if mirror_path().is_file() else None
    try:
        return _build(now, store, profile, _Calendar(fetch), mirror, status_line, models)
    finally:
        if own and mirror is not None:
            mirror.close()


def _build(now, store, profile, calendar, mirror, status_line, models) -> DayView:
    today = now.date()
    synced: list[str] = []

    def check() -> None:
        # Ist noch nichts geplant, liest der Abgleich nicht; die Ansicht braucht heute ohnehin.
        # So steht eine fehlende Freigabe auch in der Fusszeile, und gelesen wird nur einmal.
        calendar.day(today)

    sync.refresh(store, profile, now, fetch=calendar, out=synced.append, check=check)
    try:
        agenda, problem = live_agenda(calendar.day(today), profile), ""
    except CalendarAccessError as exc:
        agenda, problem = stored_agenda(store, profile, today), str(exc)
    else:
        if not agenda and not any(events for *_, events in calendar.read):
            # Ein ganz leerer Kalender heisst meist, dass das Konto gerade nicht geladen ist (wie beim Abgleich).
            stored = stored_agenda(store, profile, today)
            if stored:
                agenda, problem = stored, "Der Kalender liefert keine Termine."
    due = tuple(item for item in next_tasks(store, now) if item.level != OBSOLETE)
    # Erst nach dem Abgleich oben: die Fusszeile zeigt dessen Ergebnis schon mit.
    status = (status_line or freshness.status_line)(store, now)
    return DayView(
        now=now,
        agenda=tuple(agenda),
        agenda_problem=problem,
        due=due,
        inbox=tuple(inbox(store, now)),
        asana=asana_section(mirror, today) if mirror is not None else None,
        daily_notes=tuple(daily_notes(store, agenda, today)),
        plan=plan_state(store, today),
        synced=tuple(line for text in synced for line in text.splitlines() if line.strip()),
        status=status,
        models=models(profile),
        due_lines=tuple(item_line(item, profile) for item in due[:MAX_DUE]),
    )


def _meeting_line(meeting: Meeting) -> str:
    when = "ganztägig" if meeting.all_day else f"{meeting.start:%H:%M}–{meeting.end:%H:%M}"
    label = f" [{meeting.label}]" if meeting.label else ""
    return f"  {when} {meeting.title}{label}"


def lines(view: DayView, commands: bool = True) -> list[str]:
    """Die Ansicht als Zeilen, ohne Steuerzeichen aus fremdem Text.

    ``commands`` nennt die Befehle der Sitzung (/plan); ohne steht dort der Aufruf.
    """
    now = view.now
    plan_hint = "/plan" if commands else "python -m local_agents, dann /plan"
    out = [f"Mein Tag · {WEEKDAYS[now.weekday()]} {now:%d.%m.%Y, %H:%M} Uhr", view.status, view.models]
    out += [f"! {banner} ({plan_hint})" for banner in view.banners]
    out += list(view.synced)

    heading = "Termine heute" + (f" ({STORED_HINT})" if view.agenda_problem else "")
    out += ["", heading]
    # Den Grund nennt meist schon die Meldung des Abgleichs oben; dann nicht noch einmal.
    if view.agenda_problem and not any(view.agenda_problem in line for line in view.synced):
        out.append(f"  {view.agenda_problem}")
    out += [_meeting_line(meeting) for meeting in view.agenda] or ["  keine"]

    out += ["", "Jetzt dran"]
    out += [f"  {line}" for line in view.due_lines] or ["  nichts offen"]
    if len(view.due) > len(view.due_lines):
        more = f"  … und {len(view.due) - len(view.due_lines)} weitere"
        out.append(more + (" (/aufgaben)" if commands else ""))

    if view.inbox:
        out += ["", "Entwürfe warten auf Freigabe"]
        out += [f"  #{task.id} {task.title}" for task in view.inbox]

    if view.asana is not None:
        section = view.asana
        out += ["", f"Asana, dir zugewiesen (Spiegel {age_text(section.synced, now.astimezone())})"]
        for label, tasks in (("überfällig", section.overdue), ("heute fällig", section.today)):
            if not tasks:
                continue
            out.append(f"  {label}:")
            out += [f"    {task_lines(task, now.date())[0]}" for task in tasks[:MAX_ASANA]]
            if len(tasks) > MAX_ASANA:
                out.append(f"    … und {len(tasks) - MAX_ASANA} weitere")
        if section.synced is None:
            # Nichts gelesen, etwa nach einem gescheiterten ersten Abgleich: keine Entwarnung.
            out.append(f"  noch nichts gelesen; abgleichen mit: {MIRROR_HINT}")
        elif not section.overdue and not section.today:
            out.append("  nichts überfällig, nichts heute fällig")

    if view.daily_notes:
        out += ["", "Für das Daily heute"]
        out += [f"  #{note.id} {note.story or 'ohne Story'}: {note.text}" for note in view.daily_notes]
    return [clean(line) for line in out]


def counts(view: DayView) -> dict[str, int]:
    """Die Zahlen der Ansicht ohne Titel, etwa fuer eine Mitteilung."""
    levels = Counter(item.level for item in view.due)
    return {
        "termine": sum(not meeting.all_day for meeting in view.agenda),
        "faellig": levels[OVERDUE] + levels[TODAY],
        "entwuerfe": len(view.inbox),
        "asana": len(view.asana.overdue) + len(view.asana.today) if view.asana else 0,
        "notizen": len(view.daily_notes),
    }


def main(argv: list[str]) -> int:
    """``python -m local_agents heute``: die Ansicht drucken, ohne Modell und ohne Rueckfrage."""
    profile = load_profile()
    store = Store()
    try:
        view = build(datetime.now(), store, profile)
    finally:
        store.close()
    print("\n".join(lines(view, commands=False)))
    print("\nWeiter mit: python -m local_agents (Enter: nächste Aufgabe, /plan, /hilfe)")
    return 0


if __name__ == "__main__":
    sys.exit(guarded(main, sys.argv))
