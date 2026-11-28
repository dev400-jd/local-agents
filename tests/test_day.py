"""Tests fuer die Tagesansicht: nur Code, ohne Modell, mit nachgebautem Kalender und eigener Datenbank."""

import json
import os
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock

os.environ["LOCAL_AGENTS_ASANA_DB"] = "/gibt/es/nicht/asana.db"  # nie den echten Spiegel lesen

from pydantic_ai import models  # noqa: E402

from local_agents import agent as defaults  # noqa: E402
from local_agents import chatgpt_abo, claude_abo, day, llm  # noqa: E402
from local_agents.asana_mirror import Mirror  # noqa: E402
from local_agents.calendar_events import CalendarAccessError, Event  # noqa: E402
from local_agents.planner_agent import MOVE, PREPARATION, plan_range, span_text  # noqa: E402
from local_agents.profile import Context, Profile  # noqa: E402
from local_agents.store import IN_PROGRESS, Store  # noqa: E402

models.ALLOW_MODEL_REQUESTS = False

MONDAY, SUNDAY = date(2026, 11, 30), date(2026, 12, 6)
NOW = datetime(2026, 11, 30, 8, 0)
PROFILE = Profile(
    name="Alex Beispiel",
    contexts=(
        Context("intern", "intern", "Intern", domains=frozenset({"beispiel.de"})),
        Context("kunde-acme", "kunde", "Kunde ACME", domains=frozenset({"acme.example"}), onsite_days=frozenset({2})),
    ),
    plan_skip=("firmenrunde",),
)


def meeting(day_: int, clock: str, title: str, who: str = "beispiel.de", minutes: int = 30, month: int = 11) -> Event:
    hour, minute = map(int, clock.split(":"))
    start = datetime(2026, month, day_, hour, minute)
    return Event(
        start,
        start + timedelta(minutes=minutes),
        title,
        organizer_domain=who,
        attendee_domains=(who, who),
        organizer="Muster, Erika",
        uid=title,
    )


DAILY = meeting(30, "09:00", "Daily", who="acme.example", minutes=15)
JOUR_FIXE = meeting(30, "10:00", "Jour fixe")
COMPANY = meeting(30, "12:00", "Firmenrunde")
DAY_OFF = Event(datetime(2026, 11, 30), datetime(2026, 11, 30, 23, 59), "Urlaub Kim", all_day=True)
# Mittwoch ist Kundentag: Der interne Termin bekommt eine Verschiebe-Aufgabe, faellig heute.
STEERING = meeting(2, "14:00", "Steuerkreis intern", month=12)
WEEK = [DAILY, JOUR_FIXE, COMPANY, DAY_OFF, STEERING]


class DayCase(unittest.TestCase):
    def setUp(self) -> None:
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        # Freigabe-Datei fuer die Modellzeile: nie die echte lesen.
        self.enterContext(mock.patch.dict(os.environ, {"LOCAL_AGENTS_DB": str(folder / "agents.db")}))
        self.enterContext(mock.patch.object(defaults, "OLLAMA_BASE_URL", "http://127.0.0.1:11434/v1"))
        self.folder = folder
        self.store = Store(":memory:")
        self.addCleanup(self.store.close)
        self.calendar = list(WEEK)
        self.fetched: list[tuple[date, date]] = []

    def fetch(self, start: date, end: date) -> list[Event]:
        self.fetched.append((start, end))
        return [event for event in self.calendar if start <= event.start.date() <= end]

    def plan(self, approve: bool = True) -> None:
        plan_range(self.store, PROFILE, MONDAY, SUNDAY, NOW - timedelta(hours=1), fetch=self.fetch)
        if approve:
            self.store.finish_run(self.store.start_run("freigabe"), "ok", f"{span_text([(MONDAY, SUNDAY)])}: 0 herausgenommen")
        self.fetched.clear()

    def build(self, now: datetime = NOW, **options) -> day.DayView:
        options.setdefault("mirror", None)
        return day.build(now, self.store, PROFILE, fetch=self.fetch, **options)

    def text(self, view: day.DayView, commands: bool = True) -> str:
        return "\n".join(day.lines(view, commands))


class TestAgenda(DayCase):
    def test_todays_meetings_come_live_with_context(self) -> None:
        self.plan()
        view = self.build()
        self.assertEqual(
            [(m.title, m.label, m.all_day) for m in view.agenda],
            [("Urlaub Kim", "Sonstiges", True), ("Daily", "Kunde ACME", False), ("Jour fixe", "Intern", False),
             ("Firmenrunde", "Intern", False)],
        )
        self.assertEqual(view.agenda_problem, "")
        text = self.text(view)
        self.assertIn("  09:00–09:15 Daily [Kunde ACME]", text)
        self.assertIn("  ganztägig Urlaub Kim [Sonstiges]", text)
        # Abgleich und Termine von heute kommen aus einem einzigen Abruf.
        self.assertEqual(len(self.fetched), 1)
        self.assertLessEqual(self.fetched[0][0], NOW.date())

    def test_duplicate_entries_show_once(self) -> None:
        self.calendar.append(JOUR_FIXE)
        self.assertEqual([m.title for m in self.build().agenda].count("Jour fixe"), 1)

    def test_calendar_is_synced_before_tasks_are_read(self) -> None:
        self.plan()
        self.calendar.remove(JOUR_FIXE)  # abgesagt
        view = self.build()
        titles = [item.task.title for item in view.due]
        self.assertFalse(any("Jour fixe" in title for title in titles))
        self.assertTrue(any("verworfen" in line for line in view.synced), view.synced)

    def test_unreadable_calendar_falls_back_to_the_stored_state(self) -> None:
        self.plan()

        def refuse(start: date, end: date) -> list[Event]:
            self.fetched.append((start, end))
            raise CalendarAccessError("Kein Zugriff auf den Kalender.")

        view = day.build(NOW, self.store, PROFILE, fetch=refuse, mirror=None)
        # Gespeichert sind nur Termine mit Aufgabe: kein ganztaegiger, keiner aus plan_skip.
        self.assertEqual([m.title for m in view.agenda], ["Daily", "Jour fixe"])
        self.assertEqual(view.agenda_problem, "Kein Zugriff auf den Kalender.")
        self.assertEqual(len(self.fetched), 1)  # nicht noch einmal gefragt
        text = self.text(view)
        self.assertIn(f"Termine heute ({day.STORED_HINT})", text)
        self.assertEqual(text.count("Kein Zugriff auf den Kalender."), 1)
        self.assertIn("Kalender nie (zugang)", view.status)  # Fusszeile aus der Frische je Quelle
        # Die Aufgaben gelten trotzdem, auf dem gespeicherten Stand.
        self.assertTrue(view.due)

    def test_unreadable_calendar_without_sync_still_says_why(self) -> None:
        def refuse(start: date, end: date) -> list[Event]:
            self.fetched.append((start, end))
            raise CalendarAccessError("Kein Zugriff auf den Kalender.")

        # Noch nichts geplant: Der Abgleich liest nicht, die Ansicht prueft trotzdem.
        view = day.build(NOW, self.store, PROFILE, fetch=refuse, mirror=None)
        self.assertEqual(view.agenda, ())
        self.assertEqual(len(self.fetched), 1)  # nicht noch einmal gefragt
        self.assertEqual(self.text(view).count("Kein Zugriff auf den Kalender."), 1)
        self.assertIn("Kalender nie (zugang)", view.status)  # die Fusszeile sagt es auch

    def test_nothing_planned_reads_today_only_once(self) -> None:
        view = self.build()
        self.assertEqual([m.title for m in view.agenda if not m.all_day], ["Daily", "Jour fixe", "Firmenrunde"])
        self.assertEqual(self.fetched, [(NOW.date(), NOW.date())])
        self.assertIn("Kalender <1 Min", view.status)

    def test_empty_calendar_with_known_meetings_shows_the_stored_state(self) -> None:
        self.plan()
        self.calendar.clear()  # Konto nicht geladen
        view = self.build()
        self.assertEqual([m.title for m in view.agenda], ["Daily", "Jour fixe"])
        self.assertEqual(view.agenda_problem, "Der Kalender liefert keine Termine.")


class TestTasks(DayCase):
    def test_due_tasks_in_status_order_without_obsolete_ones(self) -> None:
        self.plan()
        view = self.build(now=datetime(2026, 11, 30, 9, 30))  # Daily hat begonnen
        kinds = [(item.task.kind, item.level) for item in view.due]
        self.assertNotIn("hinfällig", [level for _, level in kinds])
        # Die Vorbereitung zum Jour fixe war gestern faellig, die Nachricht zum Steuerkreis ist es heute.
        self.assertEqual(kinds[:2], [(PREPARATION, "überfällig"), (MOVE, "heute")])
        self.assertTrue(view.due_lines[0].startswith(f"#{view.due[0].task.id} Vorbereitung: Jour fixe"))
        self.assertIn(f"  {view.due_lines[1]}", self.text(view).split("Jetzt dran\n")[1])

    def test_long_lists_are_cut(self) -> None:
        self.plan()
        for number in range(day.MAX_DUE + 2):
            self.store.add_task("manuell", f"Aufgabe {number}", "intern", MONDAY, "test")
        view = self.build()
        self.assertEqual(len(view.due_lines), day.MAX_DUE)
        self.assertIn(f"  … und {len(view.due) - day.MAX_DUE} weitere (/aufgaben)", day.lines(view))

    def test_waiting_drafts_only_while_the_meeting_lies_ahead(self) -> None:
        self.plan()
        move = next(task for task in self.store.tasks() if task.kind == MOVE)
        self.store.set_status(move.id, IN_PROGRESS, "Hallo Erika, ...")
        self.assertEqual([task.id for task in self.build().inbox], [move.id])
        self.assertIn("Entwürfe warten auf Freigabe", self.text(self.build()))
        later = datetime(2026, 12, 2, 14, 5)
        self.assertEqual(day.inbox(self.store, later), [])

    def test_preparation_tasks_are_no_drafts(self) -> None:
        self.plan()
        prep = next(task for task in self.store.tasks() if task.kind == PREPARATION)
        self.store.set_status(prep.id, IN_PROGRESS, "irgendwas")
        self.assertEqual(day.inbox(self.store, NOW), [])


class TestBanners(DayCase):
    def test_unplanned_week(self) -> None:
        view = self.build()
        self.assertEqual(view.banners, ("Woche 30.11.–06.12. nicht geplant",))
        self.assertIn("! Woche 30.11.–06.12. nicht geplant (/plan)", day.lines(view))
        self.assertIn("! Woche 30.11.–06.12. nicht geplant (python -m local_agents, dann /plan)", day.lines(view, commands=False))

    def test_waiting_and_approved_plan(self) -> None:
        self.plan(approve=False)
        self.assertRegex(self.build().banners[0], r"^Plan 30\.11\.–06\.12\. wartet auf Freigabe, \d+ Aufgaben$")
        self.store.finish_run(self.store.start_run("freigabe"), "ok", f"{span_text([(MONDAY, SUNDAY)])}: 0 herausgenommen")
        self.assertEqual(self.build().banners, ())


class TestAsana(DayCase):
    def mirror(self) -> Mirror:
        mirror = Mirror(self.folder / "asana.db")
        self.addCleanup(mirror.close)
        seen = "2026-11-30T07:00:00Z"
        rows = (
            ("a1", "Angebot prüfen", "2026-11-27", True, False),
            ("a2", "Folien bauen", "2026-11-30", True, False),
            ("a3", "Fremde Aufgabe", "2026-11-30", False, False),
            ("a4", "Morgen fällig", "2026-12-01", True, False),
            ("a5", "Längst erledigt", "2026-11-20", True, True),
            ("a6", "Ohne Termin", "", True, False),
        )
        for gid, name, due, mine, completed in rows:
            task = {
                "gid": gid, "name": name, "due_on": due or None, "completed": completed,
                "assignee": {"name": "Alex" if mine else "Kim"},
                "memberships": [{"project": {"name": "Vertrieb"}, "section": {"name": "Offen"}}],
            }
            mirror.upsert(task, mine=mine, followed=not mine, seen_at=seen)
        mirror.set("last_sync", (NOW - timedelta(minutes=30)).astimezone().isoformat())
        return mirror

    def test_own_tasks_overdue_and_due_today(self) -> None:
        view = self.build(mirror=self.mirror())
        self.assertEqual([task.name for task in view.asana.overdue], ["Angebot prüfen"])
        self.assertEqual([task.name for task in view.asana.today], ["Folien bauen"])
        text = self.text(view)
        self.assertIn("Asana, dir zugewiesen (Spiegel vor 30 Min abgeglichen)", text)
        self.assertIn("überfällig:\n    - Angebot prüfen · fällig Fr 27.11., überfällig seit 3 Tagen · Vertrieb / Offen", text)
        self.assertIn("heute fällig:\n    - Folien bauen · fällig Mo 30.11. · Vertrieb / Offen", text)
        self.assertNotIn("Fremde Aufgabe", text)
        self.assertNotIn("Morgen fällig", text)

    def test_a_mirror_never_synced_gives_no_all_clear(self) -> None:
        mirror = Mirror(self.folder / "asana.db")  # etwa nach einem ersten Abgleich ohne Token
        self.addCleanup(mirror.close)
        text = self.text(self.build(mirror=mirror))
        self.assertIn("Asana, dir zugewiesen (Spiegel noch nie abgeglichen)", text)
        self.assertIn(f"  noch nichts gelesen; abgleichen mit: {day.MIRROR_HINT}", text)
        self.assertNotIn("nichts überfällig", text)

    def test_without_mirror_there_is_no_section(self) -> None:
        view = self.build(mirror=None)
        self.assertIsNone(view.asana)
        self.assertNotIn("Asana", self.text(view))
        # Ohne Angabe gilt die Datei des Spiegels; hier gibt es sie nicht.
        view = day.build(NOW, self.store, PROFILE, fetch=self.fetch)
        self.assertIsNone(view.asana)


class TestDailyNotes(DayCase):
    def test_notes_for_today_only_with_a_daily_on_the_agenda(self) -> None:
        self.store.add_story_note("QG-3 Login", "Anmeldung", "Abnahme klären", MONDAY)
        self.store.add_story_note("QG-4", "Anmeldung", "fürs nächste Daily", MONDAY + timedelta(days=1))
        view = self.build()
        self.assertEqual([note.text for note in view.daily_notes], ["Abnahme klären"])
        self.assertIn("Für das Daily heute\n  #1 QG-3 Login: Abnahme klären", self.text(view))
        self.calendar.remove(DAILY)
        self.assertEqual(self.build().daily_notes, ())


class TestLinesAndClean(DayCase):
    def test_foreign_text_loses_escape_sequences_and_control_characters(self) -> None:
        self.calendar.append(meeting(30, "15:00", "Rück\x1b[2J\x1b[31mfrage\x1b]0;Titel\x07‮\x9b5m\nzweite Zeile"))
        text = self.text(self.build())
        self.assertIn("  15:00–15:30 Rückfrage zweite Zeile [Intern]", text)
        self.assertFalse(any(ord(char) < 32 and char != "\n" or 0x7F <= ord(char) < 0xA0 for char in text))

    def test_clean(self) -> None:
        self.assertEqual(day.clean("a\x1b[1mb\x1b[0m\tc\x00d"), "ab cd")
        self.assertEqual(day.clean("Viele Grüße\r\nAlex", keep_newlines=True), "Viele Grüße\nAlex")
        self.assertEqual(day.clean("Viele Grüße\nAlex"), "Viele Grüße Alex")
        self.assertEqual(day.clean("x‮y\x1bcz"), "xyz")

    def test_status_line_comes_from_the_provider(self) -> None:
        seen = []
        view = self.build(status_line=lambda store, now: seen.append((store, now)) or "Kalender 2 Min · Asana 14 Min")
        self.assertEqual(view.status, "Kalender 2 Min · Asana 14 Min")
        self.assertEqual(seen, [(self.store, NOW)])

    def test_status_line_defaults_to_freshness(self) -> None:
        # Ohne Herzschlag des Dienstes sagt die Zeile das; den Kalender hat eben das Terminal abgeglichen.
        status = self.build().status
        self.assertIn("Dienst aus", status)
        self.assertIn("Kalender", status)

    def test_model_line_names_the_model_per_agent(self) -> None:
        self.assertEqual(self.build().models, f"Modell: {defaults.MODEL_NAME} lokal")
        profile = Profile(models={"nachricht": "gpt-oss:120b-cloud", "termin": "qwen3:14b"})
        self.assertEqual(
            day.model_line(profile),
            f"Modell: {defaults.MODEL_NAME} lokal; termin: qwen3:14b lokal; "
            "nachricht: gpt-oss:120b-cloud über Ollama Cloud (nicht freigegeben)",
        )

    def test_model_line_asks_no_cli_and_no_keychain(self) -> None:
        def forbidden(*args, **kwargs):
            raise AssertionError("Die Tagesansicht darf weder CLI noch Schlüsselbund fragen.")

        for target, name in (
            (llm, "login_problem"), (llm.keychain, "secret"), (llm.keychain, "read_item"),
            (claude_abo, "login_problem"), (chatgpt_abo, "login_problem"), (chatgpt_abo, "stored"),
        ):
            self.enterContext(mock.patch.object(target, name, forbidden))
        profile = Profile(models={"default": "claude-abo:sonnet", "status": "chatgpt-abo:gpt-5", "nachricht": "openai:gpt-5-mini"})
        self.assertEqual(
            day.model_line(profile),
            "Modell: sonnet über Claude-Abo (nicht freigegeben); status: gpt-5 über ChatGPT-Abo (nicht freigegeben); "
            "nachricht: gpt-5-mini über OpenAI (nicht freigegeben)",
        )
        consent = llm.grant({}, "openai", ["nachricht"], NOW, "test")
        llm.consent_path().write_text(json.dumps(consent), encoding="utf-8")
        self.assertEqual(
            day.model_line(profile),
            "Modell: sonnet über Claude-Abo (nicht freigegeben); status: gpt-5 über ChatGPT-Abo (nicht freigegeben); "
            "nachricht: gpt-5-mini über OpenAI",
        )

    def test_unapproved_default_is_named_once(self) -> None:
        profile = Profile(models={"default": "gpt-oss:120b-cloud"})
        self.assertEqual(day.model_line(profile), "Modell: gpt-oss:120b-cloud über Ollama Cloud (nicht freigegeben)")
        # Sind die meisten freigegeben, stehen die anderen einzeln da.
        agents = [agent for agent in llm.AGENT_CLASSES if agent != "datei"]
        consent = llm.grant({}, "ollama-cloud", agents, NOW, "test")
        llm.consent_path().write_text(json.dumps(consent), encoding="utf-8")
        self.assertEqual(
            day.model_line(profile),
            "Modell: gpt-oss:120b-cloud über Ollama Cloud; datei: gpt-oss:120b-cloud über Ollama Cloud (nicht freigegeben)",
        )
        # Ein fremder Ollama ebenso.
        with mock.patch.object(defaults, "OLLAMA_BASE_URL", "http://192.0.2.1:11434/v1"):
            self.assertEqual(
                day.model_line(Profile()),
                f"Modell: {defaults.MODEL_NAME} über Ollama auf einem anderen Rechner (nicht freigegeben)",
            )

    def test_counts_hold_no_titles(self) -> None:
        self.plan()
        counts = day.counts(self.build())
        self.assertEqual(counts["termine"], 3)
        self.assertGreaterEqual(counts["faellig"], 1)
        self.assertTrue(all(isinstance(value, int) for value in counts.values()))


if __name__ == "__main__":
    unittest.main()
