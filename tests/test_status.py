"""Tests fuer den Status-Agenten."""

import unittest
from datetime import date, datetime

from pydantic_ai import models
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

from local_agents.calendar_events import Event
from local_agents.planner_agent import plan_range, settle
from local_agents.profile import Context, Profile
from local_agents.status_agent import (
    StatusDeps,
    answer,
    approved_at,
    item_line,
    next_task,
    next_tasks,
    plan_state,
    remaining,
    status_heading,
)
from local_agents.store import DONE, Store, StoredEvent

models.ALLOW_MODEL_REQUESTS = False

PROFILE = Profile(contexts=(Context("intern", "intern", "Intern"), Context("kunde-acme", "kunde", "Kunde ACME")))
NOW = datetime(2026, 11, 16, 8, 30)  # Montag


class StatusCase(unittest.TestCase):
    def setUp(self) -> None:
        self.store = Store(":memory:")
        self.addCleanup(self.store.close)
        for event_id, title, day, hour in (("d", "Daily", 16, 9), ("j", "Jour fixe", 18, 10), ("a", "Alt", 16, 8)):
            start = datetime(2026, 11, day, hour)
            self.store.upsert_event(StoredEvent(event_id, title, start, start.replace(minute=30), "intern"))
        add = self.store.upsert_task
        add("j", "vorbereitung", "Vorbereitung: Jour fixe", "intern", date(2026, 11, 17), "planner")  # 1
        add("d", "vorbereitung", "Vorbereitung: Daily", "kunde-acme", date(2026, 11, 15), "planner")  # 2
        add("j", "verschieben", "Nachricht an Erika Muster: Jour fixe verschieben", "intern", date(2026, 11, 16), "planner")  # 3
        add("a", "vorbereitung", "Vorbereitung: Alt", "intern", date(2026, 11, 15), "planner")  # 4
        self.store.add_task("manuell", "Folien bauen", "sonstig", date(2026, 11, 20), "rueckmeldung")  # 5
        add("d", "verschieben", "Erledigt", "intern", date(2026, 11, 15), "planner")  # 6
        self.store.set_status(6, DONE)
        self.store.mark_planned(date(2026, 11, 16), date(2026, 11, 22))


class TestNextTasks(StatusCase):
    def test_orders_by_urgency_and_marks_past_meetings(self) -> None:
        items = next_tasks(self.store, NOW)
        self.assertEqual(
            [(item.task.id, item.level, item.note()) for item in items],
            [
                (2, "überfällig", "Termin in 30 Min"),
                (3, "heute", "Termin in 2 Tagen 1 Std"),
                (1, "morgen", "Termin in 2 Tagen 1 Std"),
                (5, "später", ""),
                (4, "hinfällig", "Termin hat begonnen"),
            ],
        )

    def test_next_task_is_the_most_urgent_one(self) -> None:
        item = next_task(self.store, NOW)
        self.assertEqual(
            item_line(item, PROFILE),
            "#2 Vorbereitung: Daily [Kunde ACME; überfällig; fertig bis So 15.11.; Termin in 30 Min]",
        )
        self.assertEqual(
            remaining(next_tasks(self.store, NOW)),
            "Danach noch 3 weitere Aufgaben: 1 heute fällig, 1 morgen fällig, 1 später fällig.",
        )

    def test_next_task_moves_on_with_the_clock(self) -> None:
        later = datetime(2026, 11, 16, 9, 5)  # das Daily laeuft schon
        self.assertEqual(next_task(self.store, later).task.id, 3)
        self.assertEqual(next_task(self.store, datetime(2026, 11, 19, 8, 0)).task.id, 5)
        self.assertEqual(remaining(next_tasks(self.store, datetime(2026, 11, 19, 8, 0))), "Danach ist nichts mehr offen.")

    def test_nothing_to_do(self) -> None:
        empty = Store(":memory:")
        self.addCleanup(empty.close)
        self.assertEqual(next_tasks(empty, NOW), [])
        self.assertIsNone(next_task(empty, NOW))


class TestApproval(StatusCase):
    def test_latest_feedback_or_approval_run_counts(self) -> None:
        self.assertIsNone(approved_at(self.store))
        self.assertEqual(status_heading(NOW, None), "Stand Mo 16.11.2026, 08:30 Uhr (Plan noch nicht abgesegnet)")
        self.store.finish_run(self.store.start_run("planner"), "ok")
        self.assertIsNone(approved_at(self.store))
        self.store.finish_run(self.store.start_run("freigabe"), "ok")
        approved = approved_at(self.store)
        self.assertIsNotNone(approved)
        self.assertIn(f"(Plan abgesegnet am {approved:%d.%m. %H:%M})", status_heading(NOW, approved))


class TestPlanState(StatusCase):
    def log(self, agent: str, summary: str = "", status: str = "ok") -> None:
        self.store.finish_run(self.store.start_run(agent), status, summary)

    def state(self, today: date = NOW.date()) -> tuple[str, date, date, int]:
        state = plan_state(self.store, today)
        return state.state, state.start, state.end, state.count

    def test_unplanned_week(self) -> None:
        empty = Store(":memory:")
        self.addCleanup(empty.close)
        state = plan_state(empty, NOW.date())
        self.assertEqual((state.state, state.start, state.end, state.count), ("ungeplant", date(2026, 11, 16), date(2026, 11, 22), 0))
        self.assertEqual(state.banner(), "Woche 16.11.–22.11. nicht geplant")
        # Die Ueberschrift des Status-Agenten bleibt dabei, wie sie war.
        self.assertEqual(status_heading(NOW, None, state), "Stand Mo 16.11.2026, 08:30 Uhr (Plan noch nicht abgesegnet)")

    def test_friday_looks_at_next_week(self) -> None:
        self.assertEqual(self.state(date(2026, 11, 20))[:3], ("ungeplant", date(2026, 11, 23), date(2026, 11, 29)))

    def test_planned_without_planning_run_is_ok(self) -> None:
        # Geplant vor diesem Protokoll (Tage aus gespeicherten Terminen): nichts wartet.
        self.assertEqual(self.state(), ("ok", date(2026, 11, 16), date(2026, 11, 22), 4))
        self.assertEqual(plan_state(self.store, NOW.date()).banner(), "")

    def test_waits_until_this_range_is_approved(self) -> None:
        self.log("freigabe")
        self.log("planner", "2026-11-16 bis 2026-11-22: 4 neu, 0 geändert, 0 unverändert, 0 verworfen")
        state = plan_state(self.store, NOW.date())
        self.assertEqual(state.state, "wartet")
        self.assertEqual(state.banner(), "Plan 16.11.–22.11. wartet auf Freigabe, 4 Aufgaben")
        self.assertEqual(
            status_heading(NOW, approved_at(self.store), state),
            "Stand Mo 16.11.2026, 08:30 Uhr (Plan 16.11.–22.11. wartet auf Freigabe, 4 Aufgaben)",
        )
        # Ein Ja zum Plan einer anderen Woche segnet diesen nicht ab.
        self.log("freigabe", "2026-11-23 bis 2026-11-29: 0 herausgenommen, 0 ergänzt")
        self.assertEqual(self.state()[0], "wartet")
        self.log("rueckmeldung", "1 herausgenommen, 0 ergänzt")
        self.log("freigabe", "2026-11-16 bis 2026-11-22: 1 herausgenommen, 0 ergänzt")
        self.assertEqual(self.state()[0], "ok")

    def test_waiting_plan_for_next_week_shows_too(self) -> None:
        self.log("freigabe")
        self.log("planner", "2026-11-23 bis 2026-11-29: 3 neu, 0 geändert, 0 unverändert, 0 verworfen")
        self.log("planner", "2026-11-16 bis 2026-11-22", status="fehler")
        self.assertEqual(self.state(), ("wartet", date(2026, 11, 23), date(2026, 11, 29), 0))

    def test_runs_without_range_and_past_plans_do_not_wait(self) -> None:
        self.log("planner", "2 neu, 0 geändert, 0 unverändert, 0 verworfen")  # aus der Zeit davor
        self.log("planner", "2026-11-09 bis 2026-11-15: 2 neu, 0 geändert, 0 unverändert, 0 verworfen")
        self.assertEqual(self.state()[0], "ok")

    def test_many_other_runs_do_not_hide_a_waiting_plan(self) -> None:
        self.log("freigabe", "2026-11-09 bis 2026-11-15: 0 herausgenommen, 0 ergänzt")
        approved = approved_at(self.store)
        self.log("planner", "2026-11-16 bis 2026-11-22: 4 neu, 0 geändert, 0 unverändert, 0 verworfen")
        for _ in range(250):
            self.log("fragen")
        self.assertEqual(self.state()[0], "wartet")
        self.assertEqual(approved_at(self.store), approved)

    def test_preplanned_week_waits_until_settled(self) -> None:
        store = Store(":memory:")
        self.addCleanup(store.close)
        daily = Event(datetime(2026, 11, 24, 9), datetime(2026, 11, 24, 9, 30), "Daily", uid="d")
        # Freitag 13 Uhr, ohne Terminal und ohne Modell vorgeplant.
        plan_range(store, PROFILE, date(2026, 11, 23), date(2026, 11, 29), datetime(2026, 11, 20, 13), lambda start, end: [daily])
        friday = date(2026, 11, 20)
        self.assertEqual(plan_state(store, friday).banner(), "Plan 23.11.–29.11. wartet auf Freigabe, 1 Aufgabe")
        settle(store, PROFILE, friday, None, lambda prompt: "ja", lambda text: None, spans=[(date(2026, 11, 23), date(2026, 11, 29))])
        self.assertEqual(plan_state(store, friday).state, "ok")
        # Am Montag geht es um dieselbe Woche, sie bleibt abgesegnet.
        self.assertEqual(plan_state(store, date(2026, 11, 23)).state, "ok")

    def test_next_week_waits_while_this_week_is_approved(self) -> None:
        store = Store(":memory:")
        self.addCleanup(store.close)
        calendar = [
            Event(datetime(2026, 11, 18, 10), datetime(2026, 11, 18, 11), "Jour fixe", uid="j"),
            Event(datetime(2026, 11, 24, 9), datetime(2026, 11, 24, 9, 30), "Daily", uid="d"),
        ]

        def fetch(start: date, end: date) -> list[Event]:
            return [event for event in calendar if start <= event.start.date() <= end]

        this_week = (date(2026, 11, 16), date(2026, 11, 22))
        plan_range(store, PROFILE, *this_week, datetime(2026, 11, 16, 7), fetch)
        settle(store, PROFILE, date(2026, 11, 16), None, lambda prompt: "ja", lambda text: None, spans=[this_week])
        # Donnerstag: die naechste Woche geplant, ohne Antwort.
        plan_range(store, PROFILE, date(2026, 11, 23), date(2026, 11, 29), datetime(2026, 11, 19, 8), fetch)
        state = plan_state(store, date(2026, 11, 19))
        self.assertEqual((state.state, state.start, state.end, state.count), ("wartet", date(2026, 11, 23), date(2026, 11, 29), 1))
        self.assertEqual(state.banner(), "Plan 23.11.–29.11. wartet auf Freigabe, 1 Aufgabe")


class TestStatusAgent(StatusCase):
    def test_model_gets_time_and_tasks_and_list_is_appended(self) -> None:
        seen: list[str] = []

        def respond(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
            seen.append(info.instructions)
            return ModelResponse(parts=[TextPart("Zuerst das Daily.")])

        deps = StatusDeps(now=NOW, store=self.store, profile=PROFILE)
        output = answer("Was steht an?", deps, FunctionModel(respond))
        self.assertEqual(
            output,
            "Zuerst das Daily.\n\n**Stand Mo 16.11.2026, 08:30 Uhr (Plan noch nicht abgesegnet)**\n"
            "Als Nächstes: #2 Vorbereitung: Daily [Kunde ACME; überfällig; fertig bis So 15.11.; Termin in 30 Min]\n"
            "Danach noch 3 weitere Aufgaben: 1 heute fällig, 1 morgen fällig, 1 später fällig.",
        )
        self.assertIn("Stand Mo 16.11.2026, 08:30 Uhr\n", seen[0])
        self.assertNotIn("abgesegnet", seen[0])  # die Freigabe geht nur an den Nutzer
        self.assertIn("rechne sie nicht in Stunden oder Minuten um", seen[0])
        self.assertIn("Naechste Aufgabe: #2 Vorbereitung: Daily", seen[0])
        self.assertNotIn("Jour fixe", seen[0])

    def test_heading_says_when_the_plan_waits_for_approval(self) -> None:
        self.store.finish_run(self.store.start_run("planner"), "ok", "2026-11-16 bis 2026-11-22: 4 neu")
        seen: list[str] = []

        def respond(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
            seen.append(info.instructions)
            return ModelResponse(parts=[TextPart("Zuerst das Daily.")])

        output = answer("Was steht an?", StatusDeps(now=NOW, store=self.store, profile=PROFILE), FunctionModel(respond))
        self.assertIn("**Stand Mo 16.11.2026, 08:30 Uhr (Plan 16.11.–22.11. wartet auf Freigabe, 4 Aufgaben)**", output)
        self.assertNotIn("Freigabe", seen[0])  # nur fuer den Nutzer


if __name__ == "__main__":
    unittest.main()
