"""Tests fuer den Planungs-Agenten und den Aufgaben-Befehl."""

import contextlib
import io
import unittest
from datetime import date, datetime, timedelta

from pydantic_ai import models
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart, ToolCallPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

from local_agents import tasks as tasks_cli
from local_agents.calendar_events import Event
from local_agents.planner_agent import (
    PlannerDeps,
    briefing,
    main,
    plan_events,
    plan_range,
    run,
    run_ranges,
    settle,
    waiting_ranges,
)
from local_agents.profile import Context, Profile
from local_agents.status_agent import plan_state
from local_agents.store import CHANGED, DISCARDED, DONE, NEW, OPEN, UNCHANGED, Store

models.ALLOW_MODEL_REQUESTS = False

PROFILE = Profile(
    contexts=(
        Context("intern", "intern", "Intern", domains=frozenset({"beispiel.de"})),
        Context("kunde-acme", "kunde", "Kunde ACME", domains=frozenset({"acme.example"})),
    ),
    plan_skip=("firmenrunde",),
)
START, END = date(2026, 11, 16), date(2026, 11, 22)


def meeting(day: int, clock: str, title: str, who: str = "beispiel.de", uid: str = "") -> Event:
    hour, minute = map(int, clock.split(":"))
    start = datetime(2026, 11, day, hour, minute)
    return Event(
        start,
        start + timedelta(minutes=30),
        title,
        organizer_domain=who,
        attendee_domains=(who, who),
        uid=uid or title,
    )


DAILY = meeting(16, "09:00", "Daily", who="acme.example")
WEEK = [
    DAILY,
    meeting(18, "10:00", "Jour fixe"),
    meeting(18, "12:00", "Firmenrunde"),
    Event(datetime(2026, 11, 19), datetime(2026, 11, 19, 23), "Urlaub", all_day=True),
]


class TestPlanEvents(unittest.TestCase):
    def setUp(self) -> None:
        self.store = Store(":memory:")
        self.addCleanup(self.store.close)

    def plan(self, events: list[Event], profile: Profile = PROFILE):
        return plan_events(events, profile, self.store, START, END)

    def test_task_is_due_the_day_before_the_meeting(self) -> None:
        plan = self.plan(WEEK)
        daily = plan.tasks[0]
        self.assertEqual(daily.title, "Vorbereitung: Daily (Mo 16.11. 09:00)")
        self.assertEqual((daily.due_date, daily.context, daily.status), (date(2026, 11, 15), "kunde-acme", OPEN))

    def test_skips_all_day_and_excluded_meetings(self) -> None:
        plan = self.plan(WEEK)
        self.assertEqual([task.title.split(" (")[0] for task in plan.tasks], ["Vorbereitung: Daily", "Vorbereitung: Jour fixe"])
        self.assertEqual(plan.counts[NEW], 2)

    def test_lead_days_from_profile(self) -> None:
        import dataclasses

        plan = self.plan([DAILY], dataclasses.replace(PROFILE, lead_days=3))
        self.assertEqual(plan.tasks[0].due_date, date(2026, 11, 13))

    def test_second_run_creates_no_duplicates(self) -> None:
        self.plan(WEEK)
        plan = self.plan(WEEK)
        self.assertEqual((plan.counts[NEW], plan.counts[UNCHANGED], plan.discarded), (0, 2, 0))
        self.assertEqual(len(self.store.tasks()), 2)

    def test_series_instances_get_separate_tasks(self) -> None:
        series = [meeting(day, "09:00", "Daily", uid="serie") for day in (16, 18, 20)]
        self.assertEqual(len(self.plan(series).tasks), 3)

    def test_duplicate_calendar_entries_get_one_task(self) -> None:
        twice = [meeting(17, "16:30", "Sync", uid="a"), meeting(17, "16:30", "Sync", uid="b")]
        self.assertEqual(len(self.plan(twice).tasks), 1)

    def test_cancelled_meeting_discards_its_open_task(self) -> None:
        self.plan(WEEK)
        plan = self.plan([DAILY])
        self.assertEqual(plan.discarded, 1)
        statuses = {task.title.split(" (")[0]: task.status for task in self.store.tasks()}
        self.assertEqual(statuses, {"Vorbereitung: Daily": OPEN, "Vorbereitung: Jour fixe": DISCARDED})
        self.assertEqual(len(plan.tasks), 1)

    def test_task_removed_by_the_user_stays_out(self) -> None:
        self.plan(WEEK)
        self.store.set_status(2, "abgelehnt")
        plan = self.plan(WEEK)
        self.assertEqual([task.id for task in plan.tasks], [1])
        self.assertEqual(self.store.tasks()[1].status, "abgelehnt")

    def test_renamed_meeting_updates_task_and_keeps_status(self) -> None:
        self.plan([meeting(16, "09:00", "Daily", uid="x")])
        self.store.set_status(self.store.tasks()[0].id, DONE)
        plan = self.plan([meeting(16, "09:00", "Daily neu", uid="x")])
        self.assertEqual(plan.counts[CHANGED], 1)
        self.assertEqual((plan.tasks[0].title, plan.tasks[0].status), ("Vorbereitung: Daily neu (Mo 16.11. 09:00)", DONE))


ONSITE = Profile(
    contexts=(
        PROFILE.contexts[0],
        Context(
            "kunde-acme",
            "kunde",
            "Kunde ACME",
            domains=frozenset({"acme.example"}),
            onsite_days=frozenset({2}),
        ),
    )
)


def internal(day: int, clock: str, title: str, **extra) -> Event:
    import dataclasses

    return dataclasses.replace(meeting(day, clock, title), **extra)


class TestMoveTasks(unittest.TestCase):
    """Interne Termine am Kundentag (Mittwoch) bekommen eine Nachricht-Aufgabe."""

    def setUp(self) -> None:
        self.store = Store(":memory:")
        self.addCleanup(self.store.close)

    def plan(self, events: list[Event], profile: Profile = ONSITE, today: date | None = None):
        return plan_events(events, profile, self.store, START, END, today)

    def moves(self, plan) -> list:
        return [task for task in plan.tasks if task.kind == "verschieben"]

    def test_message_to_organizer_is_due_days_ahead(self) -> None:
        plan = self.plan([internal(18, "10:00", "Jour fixe", organizer="Erika Muster"), DAILY])
        (move,) = self.moves(plan)
        self.assertEqual(
            move.title,
            "Nachricht an Erika Muster: Jour fixe (Mi 18.11. 10:00) verschieben, "
            "weil Kundentag Kunde ACME",
        )
        self.assertEqual((move.due_date, move.context), (date(2026, 11, 15), "intern"))
        # Die Vorbereitung bleibt daneben bestehen, der Kundentermin bekommt nur sie.
        self.assertEqual(len(plan.tasks), 3)

    def test_buffer_from_profile_and_not_before_today(self) -> None:
        import dataclasses

        event = internal(18, "10:00", "Jour fixe")
        plan = self.plan([event], dataclasses.replace(ONSITE, move_lead_days=5))
        self.assertEqual(self.moves(plan)[0].due_date, date(2026, 11, 13))
        late = internal(18, "14:00", "Abstimmung")
        plan = self.plan([late], dataclasses.replace(ONSITE, move_lead_days=5), today=date(2026, 11, 15))
        self.assertEqual(self.moves(plan)[0].due_date, date(2026, 11, 15))

    def test_existing_move_task_does_not_follow_today(self) -> None:
        event = internal(18, "10:00", "Jour fixe")
        self.plan([event], today=date(2026, 11, 15))
        plan = self.plan([event], today=date(2026, 11, 17))
        self.assertEqual(self.moves(plan)[0].due_date, date(2026, 11, 15))
        self.assertEqual(plan.counts[CHANGED], 0)

    def test_own_meeting_unknown_organizer_and_large_round(self) -> None:
        many = tuple(["beispiel.de"] * 12)
        plan = self.plan(
            [
                internal(18, "09:00", "Eigener", organizer="Ich", organizer_is_me=True),
                internal(18, "10:00", "Ohne Namen"),
                internal(18, "11:00", "Alle", organizer="Erika Muster", attendee_domains=many),
            ]
        )
        self.assertEqual(
            [task.title for task in self.moves(plan)],
            [
                "Selbst verschieben: Eigener (Mi 18.11. 09:00), weil Kundentag Kunde ACME",
                "Nachricht an Organisator: Ohne Namen (Mi 18.11. 10:00) verschieben, "
                "weil Kundentag Kunde ACME",
                "Absage an Erika Muster: Alle (Mi 18.11. 11:00), weil Kundentag Kunde ACME "
                "(große Runde mit 12 Eingeladenen)",
            ],
        )

    def test_block_under_stress_gets_move_tasks(self) -> None:
        import dataclasses

        stressed = dataclasses.replace(
            ONSITE, contexts=(ONSITE.contexts[0], dataclasses.replace(ONSITE.contexts[1], stress="hoch", onsite_days=frozenset()))
        )
        long = internal(17, "10:00", "Workshop", end=datetime(2026, 11, 17, 11, 30))
        (move,) = self.moves(self.plan([long], stressed))
        self.assertEqual(
            move.title,
            "Nachricht an Organisator: Workshop (Di 17.11. 10:00) verschieben, "
            "weil interner Block 10:00-11:30, Stresslevel hoch bei Kunde ACME",
        )
        self.assertEqual(move.due_date, date(2026, 11, 14))

    def test_task_is_discarded_and_reopened_with_the_rule(self) -> None:
        event = internal(18, "10:00", "Jour fixe")
        self.plan([event])
        plan = self.plan([event], PROFILE)  # ohne Kundentag
        self.assertEqual((plan.discarded, self.moves(plan)), (1, []))
        plan = self.plan([event])
        self.assertEqual((plan.counts[CHANGED], len(self.moves(plan))), (1, 1))
        self.assertEqual(self.moves(plan)[0].status, OPEN)

    def test_second_run_changes_nothing(self) -> None:
        events = [internal(18, "10:00", "Jour fixe", organizer="Erika Muster")]
        self.plan(events, today=date(2026, 11, 14))
        plan = self.plan(events, today=date(2026, 11, 14))
        self.assertEqual((plan.counts[UNCHANGED], plan.counts[NEW], plan.discarded), (2, 0, 0))
        self.assertEqual(self.store.events(START, END)[0].organizer, "Erika Muster")


def scripted_model(call_tool: bool = True) -> FunctionModel:
    def respond(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        for part in messages[-1].parts:
            if part.part_kind == "tool-return":
                return ModelResponse(parts=[TextPart(f"GEPLANT: {part.content}")])
        if not call_tool:
            return ModelResponse(parts=[TextPart("Ich plane nichts.")])
        return ModelResponse(parts=[ToolCallPart("plan_week", {"start": "2026-11-16", "end": "2026-11-22"})])

    return FunctionModel(respond)


class TestPlannerAgent(unittest.TestCase):
    def setUp(self) -> None:
        self.store = Store(":memory:")
        self.addCleanup(self.store.close)
        self.deps = PlannerDeps(
            today=date(2026, 11, 14), store=self.store, profile=PROFILE, fetch=lambda start, end: WEEK
        )

    def test_writes_tasks_and_appends_list(self) -> None:
        output = run("Frage", self.deps, scripted_model())
        self.assertTrue(
            output.startswith(
                "GEPLANT: Aufgaben in der Datenbank: 2 neu, 0 geändert, 0 unverändert, 0 verworfen. "
                "Faellig je Tag: So 15.11.: 1, Di 17.11.: 1."
            ),
            output,
        )
        self.assertIn("\n\n**Aufgaben für 16.11.–22.11.2026 (2 neu, 0 geändert, 0 unverändert, 0 verworfen)**\n", output)
        self.assertIn("- fertig bis So 15.11.2026:\n  - #1 Vorbereitung: Daily (Mo 16.11. 09:00) [Kunde ACME]", output)
        self.assertEqual(len(self.store.tasks()), 2)

    def test_plans_next_week_even_if_model_skips_the_tool(self) -> None:
        output = run("Frage", self.deps, scripted_model(call_tool=False))
        self.assertTrue(output.startswith("Ich plane nichts.\n\n**Aufgaben für 16.11.–22.11.2026"), output)
        self.assertEqual(len(self.store.tasks()), 2)

    def test_reports_move_tasks_to_the_model(self) -> None:
        self.deps.profile = ONSITE
        output = run("Frage", self.deps, scripted_model())
        self.assertIn("Davon 2 Nachrichten, um interne Termine zu verschieben.", output)
        self.assertIn("  - #3 Nachricht an Organisator: Jour fixe (Mi 18.11. 10:00) verschieben", output)

    def test_briefing_covers_open_tasks_of_the_planned_week(self) -> None:
        self.deps.profile = ONSITE
        run("Frage", self.deps, scripted_model())
        self.store.set_status(1, "erledigt")
        self.deps.today = date(2026, 11, 15)
        text = briefing(self.deps)
        self.assertTrue(
            text.startswith(
                "Für heute sind zwei Nachrichten eingeplant, an den Organisator, damit die "
                "internen Termine am Mittwoch verschoben werden."
            ),
            text,
        )
        self.assertNotIn("Montag und", text)  # die erledigte Vorbereitung fuers Daily fehlt

    def test_logs_the_run(self) -> None:
        run("Frage", self.deps, scripted_model())
        (logged,) = self.store.runs()
        self.assertEqual((logged["agent"], logged["status"]), ("planner", "ok"))
        self.assertIn("2 neu", logged["summary"])

    def test_logs_failed_run(self) -> None:
        def broken(start: date, end: date) -> list[Event]:
            raise RuntimeError("kaputt")

        self.deps.fetch = broken
        with self.assertRaises(RuntimeError):
            run("Frage", self.deps, scripted_model())
        # Genau ein Eintrag, den plan_range mit dem Zeitraum geschrieben hat.
        self.assertEqual(
            [(logged["agent"], logged["status"], logged["summary"]) for logged in self.store.runs()],
            [("planner", "fehler", "2026-11-16 bis 2026-11-22")],
        )

    def test_logs_failed_model_before_planning(self) -> None:
        def unreachable(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
            raise ConnectionError("Ollama nicht erreichbar")

        with self.assertRaises(ConnectionError):
            run("Frage", self.deps, FunctionModel(unreachable))
        self.assertEqual(
            [(logged["agent"], logged["status"], logged["summary"]) for logged in self.store.runs()],
            [("planner", "fehler", "")],
        )
        self.assertEqual(self.store.tasks(), [])

    def test_failed_model_after_planning_keeps_the_planning_run(self) -> None:
        def broken_after_tool(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
            if any(part.part_kind == "tool-return" for part in messages[-1].parts):
                raise ConnectionError("Ollama weg")
            return ModelResponse(parts=[ToolCallPart("plan_week", {"start": "2026-11-16", "end": "2026-11-22"})])

        with self.assertRaises(ConnectionError):
            run("Frage", self.deps, FunctionModel(broken_after_tool))
        self.assertEqual([(logged["agent"], logged["status"]) for logged in self.store.runs()], [("planner", "ok")])


class TestPlanRange(unittest.TestCase):
    """Planen ohne Modell: Den Zeitraum gibt der Aufrufer vor, nicht das Modell."""

    def setUp(self) -> None:
        self.store = Store(":memory:")
        self.addCleanup(self.store.close)
        self.fetched: list[tuple[date, date]] = []

    def fetch(self, start: date, end: date) -> list[Event]:
        self.fetched.append((start, end))
        return WEEK

    def plan(self, now: datetime = datetime(2026, 11, 14, 10)):
        return plan_range(self.store, PROFILE, START, END, now, fetch=self.fetch)

    def test_creates_tasks_marks_days_and_logs_the_run(self) -> None:
        plan = self.plan()
        self.assertEqual(self.fetched, [(START, END)])
        self.assertEqual((plan.counts[NEW], len(self.store.tasks())), (2, 2))
        self.assertEqual([event.title for event in plan.events], ["Daily", "Jour fixe"])
        self.assertEqual(self.store.planned_days(START), {START + timedelta(days=n) for n in range(7)})
        (logged,) = self.store.runs()
        self.assertEqual(
            (logged["agent"], logged["status"], logged["summary"]),
            ("planner", "ok", "2026-11-16 bis 2026-11-22: 2 neu, 0 geändert, 0 unverändert, 0 verworfen"),
        )
        self.assertEqual(run_ranges(logged["summary"]), [(START, END)])

    def test_planning_twice_creates_nothing_twice(self) -> None:
        self.plan()
        plan = self.plan()
        self.assertEqual((plan.counts[NEW], plan.counts[UNCHANGED]), (0, 2))
        self.assertEqual(len(self.store.tasks()), 2)
        self.assertEqual([logged["agent"] for logged in self.store.runs()], ["planner", "planner"])

    def test_meeting_that_has_started_gets_no_task(self) -> None:
        # Montag 11 Uhr: Das Daily um 9 Uhr ist vorbei, der Jour fixe am Mittwoch nicht.
        plan = self.plan(now=datetime(2026, 11, 16, 11))
        self.assertEqual([task.title for task in plan.tasks], ["Vorbereitung: Jour fixe (Mi 18.11. 10:00)"])
        self.assertEqual([event.title for event in self.store.events(START, END)], ["Jour fixe"])

    def test_failed_calendar_logs_the_range(self) -> None:
        def broken(start: date, end: date) -> list[Event]:
            raise RuntimeError("kaputt")

        with self.assertRaises(RuntimeError):
            plan_range(self.store, PROFILE, START, END, datetime(2026, 11, 14), fetch=broken)
        self.assertEqual((self.store.runs()[0]["status"], self.store.runs()[0]["summary"]), ("fehler", "2026-11-16 bis 2026-11-22"))
        self.assertEqual(self.store.planned_days(START), set())

    def test_older_runs_have_no_range(self) -> None:
        for summary in ("2 neu, 0 geändert, 0 unverändert, 0 verworfen", "", None):
            self.assertEqual(run_ranges(summary), [], summary)

    def test_an_approval_can_name_several_ranges(self) -> None:
        self.assertEqual(
            run_ranges("2026-11-16 bis 2026-11-22, 2026-11-23 bis 2026-11-29: 0 herausgenommen, 0 ergänzt"),
            [(START, END), (date(2026, 11, 23), date(2026, 11, 29))],
        )


class TestWaitingRanges(unittest.TestCase):
    """Welche Plaene auf Freigabe warten: je Zeitraum, nicht je Woche oder Antwort."""

    def setUp(self) -> None:
        self.store = Store(":memory:")
        self.addCleanup(self.store.close)

    def log(self, agent: str, summary: str) -> None:
        self.store.finish_run(self.store.start_run(agent), "ok", summary)

    def waiting(self, today: date = date(2026, 11, 14)) -> list[tuple[date, date]]:
        return waiting_ranges(self.store, today)

    def test_a_plan_waits_until_an_overlapping_approval(self) -> None:
        plan_range(self.store, PROFILE, START, END, datetime(2026, 11, 13, 13), fetch=lambda start, end: WEEK)
        self.assertEqual(self.waiting(), [(START, END)])
        self.log("freigabe", "2026-11-23 bis 2026-11-29: 0 herausgenommen, 0 ergänzt")
        self.assertEqual(self.waiting(), [(START, END)])
        self.log("freigabe", "2026-11-18 bis 2026-11-22: 0 herausgenommen, 0 ergänzt")
        self.assertEqual(self.waiting(), [])
        # Neu geplant heisst wieder: absegnen.
        self.log("planner", "2026-11-16 bis 2026-11-22: 0 neu, 0 geändert, 2 unverändert, 0 verworfen")
        self.assertEqual(self.waiting(), [(START, END)])

    def test_earliest_first_and_past_plans_no_longer_wait(self) -> None:
        self.log("planner", "2026-11-23 bis 2026-11-29: 1 neu, 0 geändert, 0 unverändert, 0 verworfen")
        self.log("planner", "2026-11-16 bis 2026-11-22: 2 neu, 0 geändert, 0 unverändert, 0 verworfen")
        self.assertEqual(self.waiting(), [(START, END), (date(2026, 11, 23), date(2026, 11, 29))])
        self.assertEqual(self.waiting(date(2026, 11, 23)), [(date(2026, 11, 23), date(2026, 11, 29))])

    def test_older_runs_without_range(self) -> None:
        # Ein Planungslauf ohne Zeitraum stammt aus der Zeit davor und wartet nicht.
        self.log("planner", "2 neu, 0 geändert, 0 unverändert, 0 verworfen")
        self.assertEqual(self.waiting(), [])
        # Eine Freigabe ohne Zeitraum gilt fuer alles davor.
        self.log("planner", "2026-11-16 bis 2026-11-22: 2 neu, 0 geändert, 0 unverändert, 0 verworfen")
        self.log("freigabe", "0 herausgenommen, 0 ergänzt")
        self.assertEqual(self.waiting(), [])


class TestSettle(unittest.TestCase):
    """Absegnen: ein Ja kostet keinen Modellaufruf und protokolliert die Freigabe."""

    def setUp(self) -> None:
        self.store = Store(":memory:")
        self.addCleanup(self.store.close)
        plan_range(self.store, PROFILE, START, END, datetime(2026, 11, 14, 10), fetch=lambda start, end: WEEK)
        self.shown: list[str] = []
        self.asked: list[str] = []

    def settle(self, answer: str | BaseException):
        def ask(prompt: str) -> str:
            self.asked.append(prompt)
            if isinstance(answer, BaseException):
                raise answer
            return answer

        # Ohne Modell: Ein Ja darf es nicht brauchen (ALLOW_MODEL_REQUESTS ist aus).
        return settle(self.store, PROFILE, date(2026, 11, 14), None, ask, self.shown.append, spans=[(START, END)])

    def test_yes_keeps_the_plan_and_logs_the_approval(self) -> None:
        outcome = self.settle("passt")
        self.assertEqual((outcome.removed, outcome.added), (0, 0))
        self.assertEqual(self.asked, ["\nDeine Antwort (Enter = passt so): "])
        self.assertEqual(self.shown, ["Alles klar, der Plan bleibt so."])
        self.assertEqual({task.status for task in self.store.tasks()}, {OPEN})
        approval = self.store.runs()[0]
        self.assertEqual(
            (approval["agent"], approval["status"], approval["summary"]),
            ("freigabe", "ok", "2026-11-16 bis 2026-11-22: 0 herausgenommen, 0 ergänzt"),
        )
        self.assertEqual(waiting_ranges(self.store, date(2026, 11, 14)), [])

    def test_only_the_ranges_shown_are_approved(self) -> None:
        next_week = (date(2026, 11, 23), date(2026, 11, 29))
        plan_range(self.store, PROFILE, *next_week, datetime(2026, 11, 14, 10), fetch=lambda start, end: [])
        self.settle("passt")
        self.assertEqual(waiting_ranges(self.store, date(2026, 11, 14)), [next_week])

    def test_enter_counts_as_yes(self) -> None:
        self.settle("")
        self.assertEqual(self.store.runs()[0]["agent"], "freigabe")

    def test_aborted_answer_approves_nothing(self) -> None:
        for interruption in (EOFError(), KeyboardInterrupt()):
            self.assertIsNone(self.settle(interruption))
        self.assertEqual([logged["agent"] for logged in self.store.runs()], ["planner"])
        self.assertEqual(waiting_ranges(self.store, date(2026, 11, 14)), [(START, END)])


class TestPlannerCommand(unittest.TestCase):
    """python -m local_agents.planner_agent, mit geskripteter Antwort statt Terminal."""

    def setUp(self) -> None:
        self.store = Store(":memory:")
        self.addCleanup(self.store.close)
        self.fetched: list[tuple[date, date]] = []
        self.answers: list[str] = []
        self.calendar = list(WEEK)

    def fetch(self, start: date, end: date) -> list[Event]:
        self.fetched.append((start, end))
        return [event for event in self.calendar if start <= event.start.date() <= end]

    def call(
        self, *args: str, now: datetime = datetime(2026, 11, 14, 10), answer: str | BaseException = "passt"
    ) -> tuple[int, str]:
        deps = PlannerDeps(today=now.date(), store=self.store, profile=PROFILE, fetch=self.fetch, now=now)

        def ask(prompt: str) -> str:
            if isinstance(answer, BaseException):
                raise answer
            self.answers.append(answer)
            return answer

        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = main(["planner_agent", "--stumm", *args], deps=deps, ask=ask)
        return code, out.getvalue()

    def agents(self) -> list[str]:
        return [logged["agent"] for logged in reversed(self.store.runs())]

    def test_without_question_the_code_plans_and_no_model_runs(self) -> None:
        code, text = self.call()
        self.assertEqual(code, 0)
        self.assertEqual(self.fetched, [(START, END)])  # Samstag: die naechste Woche
        self.assertTrue(
            text.startswith(
                "**Aufgaben für 16.11.–22.11.2026 (2 neu, 0 geändert, 0 unverändert, 0 verworfen)**\n"
                "- fertig bis So 15.11.2026:\n  - #1 Vorbereitung: Daily (Mo 16.11. 09:00) [Kunde ACME]\n"
            ),
            text,
        )
        self.assertIn("\n\n**Kurzfassung**\n", text)
        self.assertTrue(text.endswith("Alles klar, der Plan bleibt so.\n"), text)
        self.assertEqual(self.agents(), ["planner", "freigabe"])

    def test_monday_catches_up_on_the_unplanned_week(self) -> None:
        code, text = self.call(now=datetime(2026, 11, 16, 11))
        self.assertEqual(self.fetched, [(START, END)])
        # Das Daily um 9 Uhr hat schon begonnen und bekommt keine Aufgabe mehr.
        self.assertIn("**Aufgaben für 16.11.–22.11.2026 (1 neu,", text)
        self.assertNotIn("Daily", text.split("**Kurzfassung**")[0])

    def test_planned_week_falls_back_to_next_week(self) -> None:
        self.store.mark_planned(START, END)
        code, text = self.call(now=datetime(2026, 11, 17, 8))
        self.assertEqual((code, self.fetched), (0, [(date(2026, 11, 23), date(2026, 11, 29))]))
        self.assertIn("**Aufgaben für 23.11.–29.11.2026 (0 neu,", text)

    def test_approving_shows_the_stored_plan_without_planning_again(self) -> None:
        # Vorgeplant, etwa im Hintergrund: Der Plan wartet auf Freigabe.
        plan_range(self.store, PROFILE, START, END, datetime(2026, 11, 13, 13), fetch=lambda start, end: WEEK)

        def untouched(start: date, end: date) -> list[Event]:
            raise AssertionError("absegnen liest den Kalender nicht")

        self.fetch = untouched
        code, text = self.call("absegnen")
        self.assertEqual(code, 0)
        self.assertTrue(
            text.startswith(
                "**Aufgaben für 16.11.–22.11.2026**\n- fertig bis So 15.11.2026:\n"
                "  - #1 Vorbereitung: Daily (Mo 16.11. 09:00) [Kunde ACME]\n"
            ),
            text,
        )
        self.assertIn("**Kurzfassung**\nFür heute", text)
        self.assertEqual((self.answers, self.agents()), (["passt"], ["planner", "freigabe"]))

    def test_answer_on_monday_leaves_the_preplanned_week_waiting(self) -> None:
        # Freitag 13 Uhr im Hintergrund vorgeplant, am Wochenende nicht abgesegnet.
        plan_range(self.store, PROFILE, START, END, datetime(2026, 11, 13, 13), fetch=self.fetch)
        monday = datetime(2026, 11, 16, 8)
        self.assertEqual(plan_state(self.store, monday.date()).state, "wartet")
        # Ein Planungsaufruf am Montag plant die naechste Woche; ihr Ja gilt nur ihr.
        code, text = self.call(now=monday)
        self.assertIn("**Aufgaben für 23.11.–29.11.2026 (0 neu,", text)
        self.assertTrue(
            text.endswith(
                "\nDer Plan für 16.11.–22.11.2026 wartet noch auf Freigabe. "
                "Absegnen mit: python -m local_agents.planner_agent absegnen\n"
            ),
            text,
        )
        state = plan_state(self.store, monday.date())
        self.assertEqual((state.state, state.start, state.end), ("wartet", START, END))
        # absegnen zeigt genau diesen Plan; danach wartet nichts mehr.
        code, text = self.call("absegnen", now=monday)
        self.assertTrue(text.startswith("**Aufgaben für 16.11.–22.11.2026**\n"), text)
        self.assertEqual(plan_state(self.store, monday.date()).state, "ok")
        self.assertNotIn("wartet noch", text)

    def test_waiting_plan_for_next_week_is_shown_on_thursday(self) -> None:
        self.calendar.append(meeting(24, "10:00", "Review"))
        self.call(now=datetime(2026, 11, 16, 7))  # Montag: die laufende Woche, abgesegnet
        thursday = datetime(2026, 11, 19, 8)
        # Donnerstag: Die naechste Woche wird geplant, die Rueckfrage bricht ab.
        code, text = self.call(now=thursday, answer=EOFError())
        self.assertEqual(self.fetched[-1], (date(2026, 11, 23), date(2026, 11, 29)))
        self.assertIn("Der Plan für 23.11.–29.11.2026 wartet noch auf Freigabe.", text)
        state = plan_state(self.store, thursday.date())
        self.assertEqual((state.state, state.start, state.end, state.count), ("wartet", date(2026, 11, 23), date(2026, 11, 29), 1))
        code, text = self.call("absegnen", now=thursday)
        self.assertTrue(
            text.startswith(
                "**Aufgaben für 23.11.–29.11.2026**\n- fertig bis Mo 23.11.2026:\n"
                "  - #3 Vorbereitung: Review (Di 24.11. 10:00) [Intern]\n"
            ),
            text,
        )
        self.assertEqual(plan_state(self.store, thursday.date()).state, "ok")

    def test_nothing_waiting_shows_the_current_period_even_when_approved(self) -> None:
        self.call(now=datetime(2026, 11, 16, 7))  # Montag: die laufende Woche, abgesegnet
        wednesday = datetime(2026, 11, 18, 8)
        code, text = self.call("absegnen", now=wednesday)
        # Die naechste Woche ist noch ungeplant; gezeigt wird trotzdem der Rest dieser Woche.
        self.assertEqual(code, 0)
        self.assertTrue(text.startswith("**Aufgaben für 18.11.–22.11.2026**\n"), text)

    def test_approving_without_a_plan_says_how_to_plan(self) -> None:
        code, text = self.call("absegnen")
        self.assertEqual(code, 1)
        self.assertEqual(
            text,
            "Für 16.11.–22.11.2026 gibt es noch keinen Plan. Planen mit: python -m local_agents.planner_agent\n",
        )
        self.assertEqual((self.answers, self.store.runs()), ([], []))

    def test_too_many_arguments(self) -> None:
        self.assertEqual(self.call("absegnen", "jetzt")[0], 2)


class TestTasksCommand(unittest.TestCase):
    def setUp(self) -> None:
        self.store = Store(":memory:")
        self.addCleanup(self.store.close)
        plan_events(WEEK, PROFILE, self.store, START, END)

    def call(self, *args: str) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = tasks_cli.main(["tasks", *args], store=self.store, profile=PROFILE)
        return code, out.getvalue()

    def test_lists_open_tasks_by_due_date(self) -> None:
        code, text = self.call()
        self.assertEqual(code, 0)
        self.assertEqual(
            text,
            "fertig bis So 15.11.2026\n"
            "  #1 Vorbereitung: Daily (Mo 16.11. 09:00) [Kunde ACME]\n"
            "fertig bis Di 17.11.2026\n"
            "  #2 Vorbereitung: Jour fixe (Mi 18.11. 10:00) [Intern]\n",
        )

    def test_done_task_leaves_the_open_list_but_stays_in_all(self) -> None:
        self.assertEqual(self.call("erledigt", "#1"), (0, "Aufgabe #1: erledigt.\n"))
        self.assertNotIn("#1", self.call()[1])
        self.assertIn("#1 Vorbereitung: Daily (Mo 16.11. 09:00) [Kunde ACME, erledigt]", self.call("alle")[1])
        self.call("offen", "1")
        self.assertIn("#1", self.call()[1])

    def test_unknown_task_and_bad_arguments(self) -> None:
        self.assertEqual(self.call("erledigt", "99")[0], 1)
        self.assertEqual(self.call("loeschen", "1")[0], 2)


if __name__ == "__main__":
    unittest.main()
