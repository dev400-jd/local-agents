"""Planungs-Agent: leitet aus den Terminen Aufgaben mit Fertig-bis-Datum ab
und schreibt sie in die Agenten-Datenbank.

Aufruf: python -m local_agents.planner_agent [--stumm] ["Frage"]
        python -m local_agents.planner_agent absegnen [--stumm]

Ohne Frage waehlt der Code den Zeitraum (``planning.week_to_plan``): freitags
bis sonntags die naechste Woche, montags bis donnerstags den Rest der
laufenden Woche, solange sie nicht geplant ist; sonst wie bisher die naechste
Woche. Dann plant der Agent ohne Modell (``plan_range``), und die Ausgabe
beginnt mit der Aufgabenliste, ohne Kommentar des Modells. Mit Frage ("Plane
die Woche ab dem 23.11.2026") waehlt das Modell den Zeitraum und kommentiert
das Ergebnis.

``absegnen`` plant nicht neu: Es zeigt nach einem Kalenderabgleich den
gespeicherten Plan, der auf Freigabe wartet (etwa im Hintergrund vorgeplant),
sonst den fuer den Zeitraum, um den es gerade geht, und stellt dieselbe
Rueckfrage. Eine Antwort segnet nur die Plaene ab, die zu sehen waren; wartet
danach noch einer, sagt der Agent das zum Schluss.

Nach dem Plan folgt eine kurze Uebersicht der wichtigsten Aufgaben mit der
Rueckfrage "Passt das so fuer dich?". Ein Ja laesst alles stehen, sonst nimmt
der Agent Aufgaben heraus oder ergaenzt welche (``feedback.py``). Die Uebersicht
wird vorgelesen und die Antwort gesprochen (``voice.py``, ``listen.py``, beides
lokal). Mit ``--stumm`` oder ``[voice] enabled = false`` im Profil bleibt es
still: Die Uebersicht steht nur im Terminal, die Antwort wird getippt. Getippt
wird auch, wenn die Spracheingabe nichts hoert oder nicht funktioniert.
Ohne Terminal (etwa als geplanter Lauf) entfaellt die Rueckfrage.

Je Termin entsteht eine Aufgabe "Vorbereitung", fertig ``lead_days`` Tage vor
dem Termin (Profil, Standard 1).
Interne Termine, die laut ``planning.py`` weichen sollten (Kundentag, interner
Block bei Stress), bekommen zusaetzlich eine Aufgabe "Nachricht an <Organisator>",
faellig ``move_lead_days`` Tage vorher (Standard 3), fruehestens heute.
Ein zweiter Lauf legt nichts doppelt an: Er gleicht ab, was sich geaendert hat,
und verwirft Aufgaben zu Terminen, die es nicht mehr gibt.

Was in der Datenbank landet, entscheidet der Code. Das Modell waehlt nur auf
eine Frage hin den Zeitraum und kommentiert das Ergebnis; ausserdem wertet es
eine Rueckmeldung aus, die kein schlichtes Ja ist (``settle``).
"""

import re
import sys
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta

from pydantic_ai import Agent, ModelRetry, RunContext

from local_agents import feedback, listen, llm, voice
from local_agents.agent import MODEL_SETTINGS, answer_with_notes, format_notes
from local_agents.briefing import spoken_summary
from local_agents.calendar_agent import MAX_RANGE_DAYS, is_holiday_entry
from local_agents.calendar_events import CalendarAccessError, Event, fetch_events, next_week
from local_agents.errors import guarded, wants_help
from local_agents.holidays import WEEKDAYS
from local_agents.planning import is_large_round, move_groups, planning_range, week_to_plan
from local_agents.profile import Profile, ProfileError, load_profile
from local_agents.store import (
    CHANGED,
    DISCARDED,
    REJECTED,
    IN_PROGRESS,
    NEW,
    OPEN,
    UNCHANGED,
    Store,
    StoredEvent,
    Task,
)

AGENT_NAME = "planner"
PREPARATION = "vorbereitung"
MOVE = "verschieben"
APPROVAL = "freigabe"
APPROVE_COMMAND = "absegnen"
PROMPT = "\nDeine Antwort (Enter = passt so): "


@dataclass(frozen=True)
class Move:
    """Ein Termin, der seit dem letzten Abgleich verschoben wurde."""

    title: str
    old_start: datetime
    new_start: datetime


@dataclass(frozen=True)
class Plan:
    """Ergebnis eines Planungslaufs fuer einen Zeitraum."""

    start: date
    end: date
    counts: Counter  # NEW, CHANGED, UNCHANGED -> Anzahl Aufgaben
    discarded: int  # verworfene Aufgaben zu entfallenen Terminen
    tasks: list[Task]  # alle nicht verworfenen Aufgaben zu Terminen des Zeitraums
    moves: tuple[Move, ...] = ()
    events: tuple[StoredEvent, ...] = ()  # die Termine des Zeitraums, zu denen es Aufgaben gibt


def event_key(event: Event) -> str:
    """Kennung eines Termins in der Datenbank: Kalender-Kennung und urspruenglicher Beginn."""
    return f"{event.uid or event.title}|{(event.occurrence or event.start).isoformat()}"


def match_moves(
    gone: list[StoredEvent], fresh: list[tuple[str, Event]], start: date, end: date
) -> dict[str, str]:
    """Ordnet verschwundene Termine neu aufgetauchten zu: alte Kennung -> neue.

    Ein verschobener Termin taucht im Kalender unter anderer Kennung auf. Drei
    Faelle gelten als derselbe Termin:

    - Ein Vorkommen einer Serie wurde einzeln verschoben: Der neue Eintrag ist
      ein geaendertes Vorkommen mit dem alten Beginn als Ursprung und gleichem Titel.
    - Ein Einzeltermin wurde verschoben: gleiche Kalender-Kennung, je genau einer.
    - Eine ganze Serie wurde verlegt: gleiche Kennung und im Zeitraum gleich
      viele alte wie neue Vorkommen, in zeitlicher Reihenfolge.

    Alles andere bleibt "entfallen" und "neu".
    """
    renames: dict[str, str] = {}
    fresh = list(fresh)

    def pair(old: StoredEvent, new: tuple[str, Event]) -> None:
        renames[old.id] = new[0]
        fresh.remove(new)

    for old in gone:
        _, _, origin = old.id.rpartition("|")
        hits = [
            new
            for new in fresh
            if new[1].detached
            and new[1].occurrence is not None
            and new[1].occurrence.isoformat() == origin
            and new[1].title.strip().casefold() == old.title.casefold()
        ]
        if len(hits) == 1:
            pair(old, hits[0])
    by_uid: dict[str, list[StoredEvent]] = {}
    for old in gone:
        if old.id not in renames:
            by_uid.setdefault(old.id.rpartition("|")[0], []).append(old)
    for uid, olds in by_uid.items():
        same = [new for new in fresh if (new[1].uid or new[1].title) == uid]
        single = [new for new in same if not new[1].recurring]
        inside = sorted(
            (new for new in same if start <= new[1].start.date() <= end),
            key=lambda new: new[1].start,
        )
        if len(olds) == 1 and len(single) == 1 and len(same) == 1:
            pair(olds[0], single[0])
        elif len(olds) == len(inside):
            for old, new in zip(sorted(olds, key=lambda e: e.start), inside):
                pair(old, new)
    return renames


def plan_events(
    events: list[Event],
    profile: Profile,
    store: Store,
    start: date,
    end: date,
    today: date | None = None,
    now: datetime | None = None,
    plannable: Callable[[date], bool] | None = None,
) -> Plan:
    """Schreibt Termine und ihre Aufgaben in die Datenbank.

    ``today`` ist das frueheste Fertig-bis-Datum der Verschiebe-Aufgaben.
    ``events`` darf ueber ``start`` bis ``end`` hinausreichen (Kalenderabgleich):
    Ausserhalb zaehlen nur Termine, die die Datenbank schon kennt, etwa weil
    sie dorthin verschoben wurden. Neue Termine bekommen Aufgaben nur an Tagen,
    fuer die ``plannable`` gilt (Standard: der Zeitraum), und mit ``now`` nur,
    wenn sie noch nicht begonnen haben; Aufgaben begonnener Termine bleiben,
    wie sie sind.
    """

    def context_of(event: Event) -> str:
        return profile.classify(event.title, event.organizer_domain, event.attendee_domains)

    if plannable is None:
        plannable = lambda day: start <= day <= end  # noqa: E731
    # Warum ein Termin weichen sollte, je (Beginn, Ende, Titel).
    move_reasons = {
        (meeting.start, meeting.end, meeting.title): group.reason
        for group in move_groups(events, profile, context_of)
        for meeting in group.meetings
    }
    candidates: list[tuple[str, Event]] = []
    seen: set[tuple] = set()
    for event in sorted(events, key=lambda e: (e.start, e.title)):
        duplicate = (event.start, event.end, event.title)
        if not needs_task(event, profile) or duplicate in seen:
            continue
        seen.add(duplicate)
        candidates.append((event_key(event), event))

    stored = {event.id: event for event in store.events(date.min, date.max)}
    fetched = {event_id for event_id, _ in candidates}
    gone = [event for event in store.events(start, end) if event.id not in fetched]
    fresh = [item for item in candidates if item[0] not in stored]
    for old_id, new_id in match_moves(gone, fresh, start, end).items():
        store.rekey_event(old_id, new_id)
        stored[new_id] = stored.pop(old_id)
    existing = {(task.event_id, task.kind): task for task in store.tasks()}

    counts: Counter = Counter()
    discarded = 0
    kept: set[str] = set()
    moves: list[Move] = []
    for event_id, event in candidates:
        day = event.start.date()
        before = stored.get(event_id)
        if before is None and (not plannable(day) or (now is not None and event.start <= now)):
            continue
        if before is not None and before.start != event.start:
            moves.append(Move(event.title.strip(), before.start, event.start))
        context = context_of(event)
        store.upsert_event(
            StoredEvent(
                event_id,
                event.title.strip(),
                event.start,
                event.end,
                context,
                event.location,
                len(event.attendee_domains),
                event.organizer,
            )
        )
        kept.add(event_id)
        if now is not None and event.start <= now:
            # Der Termin laeuft oder ist vorbei: Seine Aufgaben sind hinfaellig
            # und sollen nicht wieder aufleben.
            continue
        what = f"{event.title.strip()} ({WEEKDAYS[day.weekday()]} {event.start:%d.%m. %H:%M})"
        due = day - timedelta(days=profile.lead_days)
        counts[store.upsert_task(event_id, PREPARATION, f"Vorbereitung: {what}", context, due, AGENT_NAME)] += 1
        reason = move_reasons.get((event.start, event.end, event.title))
        if reason:
            ideal = day - timedelta(days=profile.move_lead_days)
            due = max(ideal, min(today, day)) if today else ideal
            # Eine schon angelegte Aufgabe rueckt nicht mit jedem Tag weiter,
            # sonst waere sie nie ueberfaellig.
            old = existing.get((event_id, MOVE))
            if old is not None and ideal <= old.due_date <= due:
                due = old.due_date
            title = move_title(event, what, reason)
            counts[store.upsert_task(event_id, MOVE, title, context, due, AGENT_NAME)] += 1
        else:
            # Der Termin muss nicht mehr weichen (Profil oder Kalender geaendert).
            discarded += store.discard_task(event_id, MOVE)
    discarded += store.drop_events(start, end, kept)
    tasks = [
        task
        for task in store.tasks()
        if task.event_id in kept and task.status not in (DISCARDED, REJECTED)
    ]
    events = tuple(event for event in store.events(start, end) if event.id in kept)
    return Plan(start, end, counts, discarded, tasks, tuple(moves), events)


def move_title(event: Event, what: str, reason: str) -> str:
    """Titel der Aufgabe, den Termin zu verschieben oder dafuer abzusagen."""
    if event.organizer_is_me:
        return f"Selbst verschieben: {what}, weil {reason}"
    who = event.organizer or "Organisator"
    if is_large_round(event):
        return (
            f"Absage an {who}: {what}, weil {reason} "
            f"(große Runde mit {len(event.attendee_domains)} Eingeladenen)"
        )
    return f"Nachricht an {who}: {what} verschieben, weil {reason}"


# Arten von Verschiebe-Aufgaben, wie ``move_title`` sie formuliert.
ASK, DECLINE, ANNOUNCE = "bitte", "absage", "ankuendigung"
MOVE_TITLES = (
    (ANNOUNCE, re.compile(r"^Selbst verschieben: .+, weil (?P<reason>.+)$")),
    (DECLINE, re.compile(r"^Absage an (?P<who>.+?): .+, weil (?P<reason>.+?) \(große Runde mit \d+ Eingeladenen\)$")),
    (ASK, re.compile(r"^Nachricht an (?P<who>.+?): .+ verschieben, weil (?P<reason>.+)$")),
)


def parse_move_title(title: str) -> tuple[str, str] | None:
    """Art und Grund einer Verschiebe-Aufgabe aus ihrem Titel; None, wenn es keiner ist."""
    for kind, pattern in MOVE_TITLES:
        match = pattern.match(title)
        if match:
            return kind, match.group("reason")
    return None


def needs_task(event: Event, profile: Profile) -> bool:
    """Ganztaegige Eintraege und im Profil ausgenommene Termine bekommen keine Aufgabe."""
    if event.all_day or is_holiday_entry(event):
        return False
    title = event.title.casefold()
    return not any(word in title for word in profile.plan_skip)


def plan_lines(plan: Plan, profile: Profile) -> list[str]:
    """Die Aufgaben des Plans als Liste, nach Fertig-bis-Datum gruppiert."""
    lines = []
    current = None
    for task in plan.tasks:
        if task.due_date != current:
            current = task.due_date
            lines.append(f"- fertig bis {WEEKDAYS[current.weekday()]} {current:%d.%m.%Y}:")
        status = "" if task.status == "offen" else f", {task.status}"
        lines.append(f"  - #{task.id} {task.title} [{profile.label(task.context)}{status}]")
    return lines


def plan_summary(plan: Plan) -> str:
    counts = plan.counts
    return (
        f"{counts[NEW]} neu, {counts[CHANGED]} geändert, {counts[UNCHANGED]} unverändert, "
        f"{plan.discarded} verworfen"
    )


@dataclass
class PlannerDeps:
    """Laufzeitabhaengigkeiten: heutiges Datum, Profil, Terminquelle und Datenbank."""

    today: date
    store: Store
    profile: Profile = field(default_factory=Profile)
    fetch: Callable[[date, date], list[Event]] = fetch_events
    notes: dict[str, list[str]] = field(default_factory=dict)
    plans: list[Plan] = field(default_factory=list)
    # Zeitpunkt des Laufs: Termine, die dann schon begonnen haben, bekommen
    # keine Aufgabe mehr. Ohne Angabe der Beginn von ``today``.
    now: datetime | None = None

    def moment(self) -> datetime:
        return self.now or datetime.combine(self.today, time.min)


planner_agent = Agent(name=AGENT_NAME, deps_type=PlannerDeps, model_settings=MODEL_SETTINGS, retries=2)


@planner_agent.instructions
def instructions(ctx: RunContext[PlannerDeps]) -> str:
    today = ctx.deps.today
    monday, sunday = next_week(today)
    return (
        "Du bist ein Planungs-Assistent. Rufe plan_week fuer den gewuenschten "
        "Zeitraum auf; das legt die Aufgaben in der Datenbank an: je Termin eine "
        "Vorbereitung und fuer interne Termine, die dem Kundenprojekt weichen "
        "sollten, eine Nachricht an den Organisator. "
        f"Heute ist {WEEKDAYS[today.weekday()]}, {today.isoformat()}. "
        f"Die naechste Woche reicht von {monday.isoformat()} bis {sunday.isoformat()}. "
        "Sage danach in zwei, drei Saetzen auf Deutsch, was angelegt wurde und an "
        "welchen Tagen besonders viel faellig ist. Die Aufgabenliste wird "
        "automatisch angehaengt; zaehle die Aufgaben nicht einzeln auf."
    )


@planner_agent.tool
def plan_week(ctx: RunContext[PlannerDeps], start: date, end: date) -> str:
    """Legt fuer alle Termine des Zeitraums Aufgaben in der Datenbank an.

    Args:
        start: Erster Tag im Format JJJJ-MM-TT.
        end: Letzter Tag (einschliesslich) im Format JJJJ-MM-TT.
    """
    if end < start:
        raise ModelRetry("end liegt vor start.")
    if (end - start).days >= MAX_RANGE_DAYS:
        raise ModelRetry(f"Zeitraum zu lang, hoechstens {MAX_RANGE_DAYS} Tage.")
    return _plan(ctx.deps, start, end)


def plan_range(
    store: Store,
    profile: Profile,
    start: date,
    end: date,
    now: datetime,
    fetch: Callable[[date, date], list[Event]] = fetch_events,
) -> Plan:
    """Plant den Zeitraum ohne Modell und protokolliert den Lauf ``planner``.

    Legt fuer die Termine von ``start`` bis einschliesslich ``end`` Aufgaben an
    und merkt die Tage als geplant, auch wenn der Plan noch nicht abgesegnet
    ist (das erledigt ``settle``). Termine, die um ``now`` schon begonnen haben,
    bekommen keine Aufgabe. Ein zweiter Aufruf fuer denselben Zeitraum legt
    nichts doppelt an, er gleicht ab. Die Kurzfassung des Laufs beginnt mit dem
    Zeitraum (``run_ranges``); bis zur Freigabe wartet er (``waiting_ranges``).
    """
    span = span_text([(start, end)])
    run_id = store.start_run(AGENT_NAME)
    try:
        plan = plan_events(fetch(start, end), profile, store, start, end, now.date(), now=now)
        store.mark_planned(start, end)
    except BaseException:
        store.finish_run(run_id, "fehler", span)
        raise
    store.finish_run(run_id, "ok", f"{span}: {plan_summary(plan)}")
    return plan


# Zeitraeume am Anfang der Kurzfassung der Laeufe ``planner`` und ``freigabe``.
SPAN = re.compile(r"(\d{4}-\d\d-\d\d) bis (\d{4}-\d\d-\d\d)")
SPANS = re.compile(rf"{SPAN.pattern}(?:, {SPAN.pattern})*")
# So viele Laeufe ``planner`` und ``freigabe`` reicht der Blick ins Protokoll zurueck.
RUN_LOOKBACK = 200


def span_text(spans: Iterable[tuple[date, date]]) -> str:
    """Zeitraeume fuer die Kurzfassung eines Laufs, etwa "2026-11-30 bis 2026-12-06"."""
    return ", ".join(f"{start.isoformat()} bis {end.isoformat()}" for start, end in spans)


def run_ranges(summary: str | None) -> list[tuple[date, date]]:
    """Die Zeitraeume eines Laufs ``planner`` oder ``freigabe``; leer bei aelteren Laeufen."""
    match = SPANS.match(summary or "")
    if match is None:
        return []
    return [(date.fromisoformat(first), date.fromisoformat(last)) for first, last in SPAN.findall(match[0])]


def waiting_ranges(store: Store, today: date) -> list[tuple[date, date]]:
    """Geplante Zeitraeume, die noch nicht vorbei sind und auf Freigabe warten; die fruehesten zuerst.

    Ein Lauf ``planner`` wartet, bis ein spaeterer Lauf ``freigabe`` einen
    ueberlappenden Zeitraum absegnet. Eine Freigabe ohne Zeitraum (aeltere
    Laeufe) gilt fuer alles davor; Planungslaeufe ohne Zeitraum stammen aus der
    Zeit davor und zaehlen nicht.
    """
    approved: list[tuple[date, date]] = []
    waiting: set[tuple[date, date]] = set()
    for run in store.runs_of((AGENT_NAME, APPROVAL), RUN_LOOKBACK):  # die juengsten zuerst
        if run["status"] != "ok":
            continue
        spans = run_ranges(run["summary"])
        if run["agent"] == APPROVAL:
            if not spans:
                break
            approved += spans
            continue
        waiting.update(
            span
            for span in spans
            if span[1] >= today and not any(_overlap(span, other) for other in approved)
        )
    return sorted(waiting)


def _overlap(one: tuple[date, date], other: tuple[date, date]) -> bool:
    return one[0] <= other[1] and other[0] <= one[1]


def _plan(deps: PlannerDeps, start: date, end: date) -> str:
    plan = plan_range(deps.store, deps.profile, start, end, deps.moment(), deps.fetch)
    deps.plans.append(plan)
    heading = f"Aufgaben für {start:%d.%m.}–{end:%d.%m.%Y} ({plan_summary(plan)})"
    deps.notes[heading] = plan_lines(plan, deps.profile) or ["- keine Aufgaben"]
    per_day = Counter(task.due_date for task in plan.tasks)
    days = ", ".join(
        f"{WEEKDAYS[day.weekday()]} {day:%d.%m.}: {count}" for day, count in sorted(per_day.items())
    )
    moves = sum(task.kind == MOVE for task in plan.tasks)
    text = (
        f"Aufgaben in der Datenbank: {plan_summary(plan)}. "
        f"Faellig je Tag: {days or 'nichts'}."
    )
    if moves:
        text += f" Davon {moves} Nachrichten, um interne Termine zu verschieben."
    return text


def run(question: str, deps: PlannerDeps, model) -> str:
    """Laesst das Modell den Zeitraum waehlen und das Ergebnis kommentieren.

    Geplant und protokolliert wird je Zeitraum in ``plan_range``. Scheitert der
    Aufruf, bevor ein Planungslauf im Protokoll steht (etwa weil das Modell
    nicht erreichbar ist), steht dort ein Lauf ``planner`` mit ``fehler``, ohne
    Zeitraum.
    """
    before = _last_planner_run(deps.store)
    try:
        output = answer_with_notes(planner_agent, question, deps, model)
    except BaseException:
        if _last_planner_run(deps.store) == before:
            deps.store.finish_run(deps.store.start_run(AGENT_NAME), "fehler")
        raise
    if not deps.plans:
        # Das Modell hat das Werkzeug nicht aufgerufen: trotzdem planen.
        _plan(deps, *default_range(deps.today, deps.store))
        output += format_notes(deps.notes)
    return output


def _last_planner_run(store: Store) -> int | None:
    rows = store.runs_of((AGENT_NAME,), 1)
    return rows[0]["id"] if rows else None


def default_range(today: date, store: Store) -> tuple[date, date]:
    """Zeitraum ohne Angabe: was noch ungeplant ist, sonst wie bisher die naechste Woche."""
    return week_to_plan(today, store) or next_week(today)


def plan_ahead(deps: PlannerDeps) -> str:
    """Plant ohne Modell den Zeitraum, den der Code waehlt; die Aufgabenliste als Text."""
    _plan(deps, *default_range(deps.today, deps.store))
    return format_notes(deps.notes).lstrip("\n")


def stored_plan(store: Store, start: date, end: date) -> Plan:
    """Der gespeicherte Plan eines Zeitraums, ohne den Kalender zu lesen."""
    events = store.events(start, end)
    ids = {event.id for event in events}
    tasks = [
        task
        for task in store.tasks()
        if task.event_id in ids and task.status not in (DISCARDED, REJECTED)
    ]
    return Plan(start, end, Counter(), 0, tasks, events=tuple(events))


def show_stored(deps: PlannerDeps) -> str:
    """Der gespeicherte Plan als Text, ohne neu zu planen.

    Das ist der frueheste Plan, der auf Freigabe wartet (``waiting_ranges``),
    auch wenn er der naechsten Woche gilt; sonst der des aktuellen Zeitraums.
    Leer, wenn nichts wartet und der aktuelle Zeitraum nicht geplant ist.
    """
    waiting = waiting_ranges(deps.store, deps.today)
    if waiting:
        start, end = waiting[0]
    elif week_to_plan(deps.today, deps.store):
        return ""
    else:
        start, end = planning_range(deps.today)
    plan = stored_plan(deps.store, start, end)
    deps.plans.append(plan)
    deps.notes[f"Aufgaben für {start:%d.%m.}–{end:%d.%m.%Y}"] = (
        plan_lines(plan, deps.profile) or ["- keine Aufgaben"]
    )
    return format_notes(deps.notes).lstrip("\n")


def briefing(deps: PlannerDeps) -> str:
    """Kurzfassung zum Vorlesen: die offenen Aufgaben zu den geplanten Zeitraeumen."""
    events = [
        event for plan in deps.plans for event in deps.store.events(plan.start, plan.end)
    ]
    ids = {event.id for event in events}
    tasks = [task for task in deps.store.tasks((OPEN, IN_PROGRESS)) if task.event_id in ids]
    return spoken_summary(tasks, events, deps.today)


def settle(
    store: Store,
    profile: Profile,
    today: date,
    model,
    ask: Callable[[str], str] = input,
    out: Callable[[str], None] = print,
    *,
    spans: Sequence[tuple[date, date]],
) -> feedback.Outcome | None:
    """Rueckfrage zum Plan: Antwort auswerten und den Plan als abgesegnet protokollieren.

    Ein Ja laesst den Plan stehen und braucht kein Modell; alles andere wertet
    ``feedback.handle`` mit ``model`` aus (Lauf ``rueckmeldung``). Nach beidem
    gelten die Zeitraeume ``spans`` als abgesegnet, also die, deren Plan der
    Nutzer gesehen hat (Lauf ``freigabe``, die Kurzfassung beginnt mit ihnen);
    andere wartende Plaene warten weiter. Bricht der Nutzer die Eingabe ab oder
    scheitert das Modell, wird nichts abgesegnet; bei Abbruch ist das Ergebnis
    None. Ueber ``ask`` und ``out`` laeuft die Rueckfrage auch ausserhalb des
    Terminals. ``model`` ist das Modell fuer die Rueckmeldung (Agent
    ``rueckmeldung``); ohne ``model`` (None) waehlt ``feedback.answer_model``
    es erst nach der Antwort, eine reine Zustimmung braucht dann keins.
    """
    try:
        answer = ask(PROMPT)
    except (EOFError, KeyboardInterrupt):
        out("")
        return None
    if model is None:
        # Erst die Antwort entscheidet, ob ein Modell (und dessen Freigabe) noetig ist.
        model = feedback.answer_model(answer, profile)
    outcome = feedback.handle(answer, store, profile, today, model)
    # Mit der Antwort gilt der Plan als abgesegnet; darauf baut der Status-Agent auf.
    counts = f"{outcome.removed} herausgenommen, {outcome.added} ergänzt"
    approval = store.start_run(APPROVAL)
    store.finish_run(approval, "ok", f"{span_text(spans)}: {counts}" if spans else counts)
    out("\n".join([*outcome.lines, outcome.spoken]))
    return outcome


def still_waiting(store: Store, today: date) -> str:
    """Hinweis auf Plaene, die noch auf Freigabe warten; leer, wenn keiner wartet."""
    spans = waiting_ranges(store, today)
    if not spans:
        return ""
    names = ", ".join(f"{start:%d.%m.}–{end:%d.%m.%Y}" for start, end in spans)
    which = f"Der Plan für {names} wartet" if len(spans) == 1 else f"Die Pläne für {names} warten"
    return f"{which} noch auf Freigabe. Absegnen mit: python -m local_agents.planner_agent absegnen"


def hear(profile: Profile, listener=listen.listen) -> str:
    """Gesprochene Antwort als Text; leer, wenn stattdessen getippt werden soll."""
    print("\nIch höre zu … (Stille beendet die Aufnahme)", flush=True)
    try:
        answer = listener(profile.listen_model, profile.listen_language)
    except listen.ListenError as exc:
        print(f"(Spracheingabe nicht möglich: {exc})", file=sys.stderr)
        return ""
    except KeyboardInterrupt:
        print()
        return ""
    if answer:
        print(f"Verstanden: {answer}", flush=True)
    else:
        print("Ich habe nichts gehört.", flush=True)
    return answer


def live_deps(refresh: bool) -> PlannerDeps:
    """Profil, Datenbank und Uhrzeit des echten Aufrufs.

    Mit ``refresh`` zieht der Kalenderabgleich einen gespeicherten Plan vorher
    auf den Stand des Kalenders.
    """
    profile = load_profile()
    now = datetime.now()
    deps = PlannerDeps(today=now.date(), store=Store(), profile=profile, now=now)
    if refresh:
        from local_agents import sync  # erst hier: sync baut auf diesem Modul auf

        sync.refresh(deps.store, profile, now)
    return deps


def main(
    argv: list[str], deps: PlannerDeps | None = None, ask: Callable[[str], str] | None = None
) -> int:
    """Kommandozeile; Tests reichen ``deps`` und ``ask`` herein (dann ohne Kalenderabgleich)."""
    args = [arg for arg in argv[1:] if arg != "--stumm"]
    silent = len(args) < len(argv) - 1
    if wants_help(args, __doc__):
        return 0
    if len(args) > 1:
        print(__doc__, file=sys.stderr)
        return 2
    approving = args == [APPROVE_COMMAND]
    try:
        deps = live_deps(refresh=approving) if deps is None else deps
        profile = deps.profile
        if approving:
            output = show_stored(deps)
        elif args:
            # Nur die Frage braucht ein Modell; Planen und Absegnen gehen ohne.
            output = run(args[0], deps, llm.model_for(profile, AGENT_NAME))
        else:
            output = plan_ahead(deps)
    except (CalendarAccessError, ProfileError) as exc:
        print(exc, file=sys.stderr)
        return 1
    if not output:
        start, end = planning_range(deps.today)
        print(
            f"Für {start:%d.%m.}–{end:%d.%m.%Y} gibt es noch keinen Plan. "
            "Planen mit: python -m local_agents.planner_agent",
            file=sys.stderr,
        )
        return 1
    print(output, flush=True)
    aloud = not silent and profile.voice_enabled

    def say(text: str) -> None:
        if not aloud:
            return
        spoke = voice.speak_with_profile(text, profile)
        if not spoke:
            print("(Sprachausgabe nicht verfügbar.)", file=sys.stderr)
        elif spoke == "say" and profile.voice_model:
            print(
                "(Piper-Stimme nicht verfügbar, macOS-Stimme benutzt. "
                "Siehe README, Abschnitt Stimme anpassen.)",
                file=sys.stderr,
            )

    # Erst der ganze Plan zum Lesen, dann die Uebersicht mit der Rueckfrage.
    summary = briefing(deps)
    print(f"\n**Kurzfassung{' (wird vorgelesen)' if aloud else ''}**\n{summary}", flush=True)
    say(summary)
    # Ohne Terminal keine Rueckfrage: Der Plan wartet auf Freigabe.
    if ask is not None or sys.stdin.isatty():
        blocked = feedback.unavailable(profile)  # vor der Frage: Zustimmung geht auch ohne Freigabe
        if blocked:
            print(f"\n{blocked}", file=sys.stderr)
        ask = ask or spoken_or_typed(profile, aloud)
        # Abgesegnet ist nur, was oben stand.
        spans = [(plan.start, plan.end) for plan in deps.plans]
        outcome = settle(deps.store, profile, deps.today, None, ask, shown, spans=spans)
        if outcome is not None:
            say(outcome.spoken)
    hint = still_waiting(deps.store, deps.today)
    if hint:
        print(f"\n{hint}", flush=True)
    return 0


def spoken_or_typed(profile: Profile, aloud: bool) -> Callable[[str], str]:
    """Antwort auf die Rueckfrage: gesprochen, wenn vorgelesen wird; sonst oder ersatzweise getippt."""

    def ask(prompt: str) -> str:
        answer = hear(profile) if aloud and profile.listen_enabled else ""
        return answer or input(prompt)

    return ask


def shown(text: str) -> None:
    """Ausgabe im Terminal, sofort sichtbar (vor dem Vorlesen)."""
    print(text, flush=True)


if __name__ == "__main__":
    sys.exit(guarded(main, sys.argv))
