"""Tests fuer die Ausloeser des Dienstes: Tabelle triggers und Vorplanung der Woche ohne Modell."""

import dataclasses
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

from local_agents import freshness, triggers
from local_agents.calendar_events import CalendarAccessError, Event
from local_agents.planner_agent import AGENT_NAME as PLANNER
from local_agents.profile import Context, Profile
from local_agents.status_agent import WAITING, plan_state
from local_agents.store import Store

PROFILE = Profile(contexts=(Context("intern", "intern", "Intern", domains=frozenset({"beispiel.de"})),))
FRIDAY = datetime(2026, 11, 27, 13, 5)
NEXT_WEEK = (date(2026, 11, 30), date(2026, 12, 6))
SECRET = "Geheimprojekt Kunde ACME"  # darf in keiner Mitteilung stehen


def meeting(day: date, clock: str, title: str) -> Event:
    hour, minute = map(int, clock.split(":"))
    start = datetime.combine(day, datetime.min.time()).replace(hour=hour, minute=minute)
    return Event(start, start + timedelta(minutes=30), title, organizer_domain="beispiel.de",
                 attendee_domains=("beispiel.de", "beispiel.de"), uid=title)


class TestTable(unittest.TestCase):
    def test_fires_once_per_key(self) -> None:
        store = Store(":memory:")
        self.addCleanup(store.close)
        self.assertTrue(triggers.fire(store, triggers.WEEK, "2026-W49", FRIDAY, "2 Aufgaben"))
        self.assertFalse(triggers.fire(store, triggers.WEEK, "2026-W49", FRIDAY + timedelta(hours=1)))
        self.assertTrue(triggers.has_fired(store, triggers.WEEK, "2026-W49"))
        self.assertFalse(triggers.has_fired(store, triggers.WEEK, "2026-W50"))
        (entry,) = triggers.fired(store, triggers.WEEK)
        self.assertEqual((entry.key, entry.fired_at, entry.outcome), ("2026-W49", FRIDAY.astimezone(), "2 Aufgaben"))

    def test_week_key(self) -> None:
        self.assertEqual(triggers.week_key(date(2026, 11, 30)), "2026-W49")
        self.assertEqual(triggers.week_key(date(2027, 1, 3)), "2026-W53")


class TestWindow(unittest.TestCase):
    def test_from_the_trigger_until_monday_ten(self) -> None:
        at = (4, 13, 0)
        cases = {
            datetime(2026, 11, 27, 12, 59): None,  # Freitag vor 13:00
            datetime(2026, 11, 27, 13, 0): NEXT_WEEK,
            datetime(2026, 11, 28, 9, 0): NEXT_WEEK,  # Samstag
            datetime(2026, 11, 30, 9, 59): NEXT_WEEK,  # Montag: Nachholen fuer die laufende Woche
            datetime(2026, 11, 30, 10, 0): None,
            datetime(2026, 12, 2, 13, 0): None,  # Mittwoch
        }
        for now, span in cases.items():
            with self.subTest(now=now):
                self.assertEqual(triggers.window_week(now, at), span)

    def test_other_trigger_days(self) -> None:
        # Sonntagabend: die Woche ab morgen; Donnerstag frueh: schon die naechste Woche.
        self.assertEqual(triggers.window_week(datetime(2026, 11, 29, 19, 0), (6, 18, 0)), NEXT_WEEK)
        self.assertEqual(triggers.window_week(datetime(2026, 11, 26, 9, 30), (3, 9, 30)), NEXT_WEEK)
        self.assertIsNone(triggers.window_week(datetime(2026, 11, 26, 9, 29), (3, 9, 30)))


class PlannerCase(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.now = FRIDAY
        self.wall = 0.0
        self.events = [meeting(date(2026, 12, 1), "10:00", SECRET), meeting(date(2026, 12, 2), "14:00", "Review")]
        self.fetched: list[tuple[date, date]] = []
        self.failure: Exception | None = None
        self.ready = True
        self.notes: list[tuple[str, str]] = []
        self.logged: list[str] = []

    def open_store(self) -> Store:
        return Store(self.folder / "agents.db")

    def fetch(self, start: date, end: date) -> list[Event]:
        self.fetched.append((start, end))
        if self.failure is not None:
            raise self.failure
        return [event for event in self.events if start <= event.start.date() <= end]

    def planner(self, profile: Profile = PROFILE) -> triggers.WeekPlanner:
        return triggers.WeekPlanner(
            profile,
            self.logged.append,
            self.open_store,
            self.fetch,
            lambda text, title: self.notes.append((title, text)),
            now=lambda: self.now,
            wall=lambda: self.wall,
            ready=lambda: self.ready,
        )

    def stored(self, read):
        store = self.open_store()
        try:
            return read(store)
        finally:
            store.close()

    def plan_row(self) -> freshness.State | None:
        return self.stored(lambda store: freshness.find(freshness.read_all(store), freshness.PLAN, freshness.SERVICE))


class TestWeekPlanner(PlannerCase):
    def test_friday_afternoon_plans_next_week_once(self) -> None:
        planner = self.planner()
        self.assertTrue(planner.tick())
        self.assertEqual(self.fetched, [NEXT_WEEK])
        self.assertEqual(
            self.notes,
            [(
                "Wochenplan",
                "Wochenplan liegt bereit: 2 Aufgaben für 30.11.–06.12. · absegnen in Mein Tag "
                "(python -m local_agents) oder mit python -m local_agents.planner_agent absegnen",
            )],
        )
        self.assertEqual(self.logged, ["27.11. 13:05 Woche 30.11.–06.12. vorgeplant: 2 Aufgaben, wartet auf Freigabe."])
        # Lokal in der Datenbank: Tage geplant (vor der Freigabe), Lauf planner, Plan wartet.
        self.assertEqual(self.stored(lambda store: store.planned_days(NEXT_WEEK[0])),
                         {NEXT_WEEK[0] + timedelta(days=offset) for offset in range(7)})
        self.assertEqual(self.stored(lambda store: store.runs_of((PLANNER,))[0]["status"]), "ok")
        self.assertEqual(self.stored(lambda store: plan_state(store, FRIDAY.date()).state), WAITING)
        self.assertEqual(self.stored(lambda store: [e.key for e in triggers.fired(store, triggers.WEEK)]), ["2026-W49"])
        row = self.plan_row()
        self.assertEqual((row.ok, row.detail), (True, "2 Aufgaben für 30.11.–06.12."))
        # Der naechste Tick und ein neuer Dienst tun nichts mehr.
        self.wall, self.now = 60.0, FRIDAY + timedelta(minutes=1)
        self.assertFalse(planner.tick())
        self.wall, self.now = 7200.0, FRIDAY + timedelta(hours=2)
        self.assertFalse(self.planner().tick())
        self.assertEqual((len(self.fetched), len(self.notes)), (1, 1))

    def test_monday_morning_catches_up_on_the_current_week(self) -> None:
        # Am Montag faellt das Nachholen mit der Regel "montags bis donnerstags eine
        # ungeplante laufende Woche" zusammen: dieselbe Woche, derselbe Vermerk.
        self.now = datetime(2026, 11, 30, 9, 0)  # der Rechner schlief seit Freitag
        self.assertEqual(triggers.window_week(self.now, PROFILE.plan_auto_at), NEXT_WEEK)
        self.events.append(meeting(date(2026, 11, 30), "08:30", "Daily"))
        self.assertTrue(self.planner().tick())
        self.assertEqual(self.fetched, [NEXT_WEEK])
        self.assertIn("2 Aufgaben für 30.11.–06.12.", self.notes[0][1])  # das begonnene Daily bekommt keine

    def test_unplanned_current_week_is_planned_from_monday_to_thursday(self) -> None:
        self.now = datetime(2026, 12, 2, 11, 0)  # Mittwoch, nach dem Fenster
        self.assertTrue(self.planner().tick())
        self.assertEqual(self.fetched, [(date(2026, 12, 2), date(2026, 12, 6))])
        self.assertIn("1 Aufgabe für 02.12.–06.12.", self.notes[0][1])
        self.now = datetime(2026, 12, 4, 11, 0)  # Freitag vor 13:00: nichts
        self.wall = 3600.0
        self.assertFalse(self.planner().tick())

    def test_before_the_trigger_and_when_planned_by_hand_nothing_happens(self) -> None:
        self.now = datetime(2026, 11, 27, 12, 59)
        self.assertFalse(self.planner().tick())
        self.now = FRIDAY
        self.stored(lambda store: store.mark_planned(*NEXT_WEEK))
        self.assertFalse(self.planner().tick())
        self.assertEqual((self.fetched, self.notes), ([], []))

    def test_notify_off_plans_without_a_notice(self) -> None:
        self.assertTrue(self.planner(dataclasses.replace(PROFILE, watch_notify=False)).tick())
        self.assertEqual(self.notes, [])
        self.assertEqual(self.plan_row().detail, "2 Aufgaben für 30.11.–06.12.")

    def test_switched_off_does_nothing(self) -> None:
        self.assertFalse(self.planner(dataclasses.replace(PROFILE, plan_auto=False)).tick())
        self.assertEqual((self.fetched, self.notes), ([], []))
        self.assertEqual((self.plan_row().error_kind, self.plan_row().error), ("aus", triggers.OFF_TEXT))

    def health(self) -> tuple[list[str], int]:
        """``watch status`` fuer einen Dienst mit Herzschlag und gutem Kalender."""
        moment = self.now.astimezone()

        def judge(store: Store) -> tuple[list[str], int]:
            freshness.record_ok(store, freshness.HEARTBEAT, freshness.SERVICE, moment, "PID 4711")
            freshness.record_ok(store, freshness.CALENDAR, freshness.SERVICE, moment, "keine Änderungen")
            return freshness.health_lines(freshness.read_all(store), moment, 0)

        return self.stored(judge)

    def test_an_old_failure_is_cleared_once_the_week_is_planned_otherwise(self) -> None:
        self.failure = CalendarAccessError("Kein Zugriff auf den Kalender.")
        planner = self.planner()
        self.assertTrue(planner.tick())
        lines, code = self.health()
        self.assertEqual(code, 1)
        self.assertIn("Zu tun: Vorplanung: Kalenderfreigabe", lines[-1])
        self.stored(lambda store: store.mark_planned(*NEXT_WEEK))  # von Hand im Terminal
        self.wall, self.now = 900.0, FRIDAY + timedelta(minutes=15)
        self.assertFalse(planner.tick())
        row = self.plan_row()
        self.assertEqual((row.ok, row.detail), (True, "Woche 30.11.–06.12. schon geplant"))
        self.assertEqual(self.health()[1], 0)
        self.assertEqual(len(self.fetched), 1)  # nicht noch einmal gelesen
        self.assertEqual(self.notes, [])

    def test_switching_off_after_a_failure_clears_the_need_to_act(self) -> None:
        self.failure = CalendarAccessError("Kein Zugriff auf den Kalender.")
        planner = self.planner()
        planner.tick()
        planner.profile = dataclasses.replace(PROFILE, plan_auto=False)  # Profil neu geladen
        self.wall = 900.0
        self.assertFalse(planner.tick())
        self.assertEqual(self.plan_row().error_kind, "aus")
        self.assertEqual(self.health()[1], 0)
        # Wieder eingeschaltet, aber nichts faellig (Mittwoch, Woche geplant): "aus" verschwindet.
        self.stored(lambda store: store.mark_planned(date(2026, 11, 30), date(2026, 12, 6)))
        planner.profile = PROFILE
        self.now, self.wall = datetime(2026, 12, 2, 11, 0), 1800.0
        self.assertFalse(planner.tick())
        self.assertEqual((self.plan_row().ok, self.plan_row().detail), (True, "nichts vorzuplanen"))

    def test_notice_has_numbers_only(self) -> None:
        self.planner().tick()
        text = " ".join(note for pair in self.notes for note in pair) + " ".join(self.logged)
        self.assertNotIn(SECRET, text)
        self.assertNotIn("Review", text)
        self.assertNotIn("ACME", self.plan_row().detail)

    def test_unreadable_calendar_waits_fifteen_minutes(self) -> None:
        self.failure = CalendarAccessError("Kein Zugriff auf den Kalender.")
        planner = self.planner()
        self.assertTrue(planner.tick())
        self.assertEqual(self.plan_row().error_kind, "zugang")
        self.assertEqual(self.stored(lambda store: store.planned_days(NEXT_WEEK[0])), set())
        self.assertEqual(self.stored(lambda store: triggers.fired(store, triggers.WEEK)), [])
        self.assertEqual(self.notes, [])
        self.wall = 600.0
        self.assertFalse(planner.tick())
        self.wall = 900.0
        self.assertTrue(planner.tick())
        self.assertEqual(len(self.fetched), 2)
        self.assertEqual(len(self.logged), 1)  # dieselbe Stoerung nur einmal im Protokoll
        self.failure = None
        self.wall = 1800.0
        self.assertTrue(planner.tick())
        self.assertTrue(self.plan_row().ok)
        self.assertEqual(len(self.notes), 1)

    def test_empty_week_counts_only_once_the_calendar_has_delivered(self) -> None:
        self.events = []
        self.ready = False  # etwa das Konto nach der Anmeldung noch nicht geladen
        planner = self.planner()
        self.assertTrue(planner.tick())
        self.assertEqual(self.plan_row().error_kind, "wartet")
        self.assertEqual(self.stored(lambda store: store.planned_days(NEXT_WEEK[0])), set())
        self.ready = True
        self.wall = 900.0
        self.assertTrue(planner.tick())
        self.assertIn("keine Aufgaben für 30.11.–06.12.", self.notes[0][1])


if __name__ == "__main__":
    unittest.main()
