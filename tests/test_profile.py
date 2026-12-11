"""Tests fuer das Profil: Laden und Zuordnung zu Arbeitskontexten."""

import tempfile
import unittest
from pathlib import Path

from local_agents.profile import (
    EXTERNAL_UNKNOWN,
    OTHER,
    Context,
    Profile,
    ProfileError,
    load_profile,
)

PROFILE = Profile(
    name="Erika",
    employer="Beispiel GmbH",
    role="Teamleitung",
    contexts=(
        Context("intern", "intern", "Intern", domains=frozenset({"beispiel.de"})),
        Context(
            "kunde-acme",
            "kunde",
            "Kunde ACME",
            description="Projekt Datenplattform",
            domains=frozenset({"acme.example"}),
            keywords=("acme", "datenplattform"),
        ),
    ),
)

TOML = """
[person]
name = "Erika"
employer = "Beispiel GmbH"
role = "Teamleitung"

[[contexts]]
id = "intern"
kind = "intern"
label = "Intern"
domains = ["Beispiel.de"]

[[contexts]]
id = "kunde-acme"
kind = "kunde"
label = "Kunde ACME"
description = "Projekt Datenplattform"
domains = ["acme.example"]
keywords = ["ACME", "Datenplattform"]
"""


class TestClassify(unittest.TestCase):
    def test_all_internal_is_internal(self) -> None:
        self.assertEqual(PROFILE.classify("Team Meeting", "beispiel.de", ["beispiel.de"] * 3), "intern")

    def test_customer_organizer_is_customer(self) -> None:
        attendees = ["beispiel.de"] * 5 + ["acme.example"]
        self.assertEqual(PROFILE.classify("Abstimmung", "acme.example", attendees), "kunde-acme")

    def test_customer_keyword_wins_without_customer_domain(self) -> None:
        self.assertEqual(
            PROFILE.classify("Datenplattform Daily", "beispiel.de", ["beispiel.de"]), "kunde-acme"
        )

    def test_keyword_ignores_case(self) -> None:
        self.assertEqual(PROFILE.classify("WG: acme Status"), "kunde-acme")

    def test_few_customer_addresses_in_internal_round_stay_internal(self) -> None:
        attendees = ["beispiel.de"] * 15 + ["acme.example"] * 2 + ["fremd.example"]
        self.assertEqual(PROFILE.classify("Team Meeting", "beispiel.de", attendees), "intern")

    def test_internal_invite_to_mostly_customer_people_is_customer(self) -> None:
        attendees = ["beispiel.de"] * 2 + ["acme.example"] * 3
        self.assertEqual(PROFILE.classify("Abstimmung", "beispiel.de", attendees), "kunde-acme")

    def test_unknown_foreign_organizer_is_external(self) -> None:
        self.assertEqual(PROFILE.classify("Buchung", "fremd.example", ["beispiel.de"]), EXTERNAL_UNKNOWN)

    def test_mostly_unknown_foreign_attendees_is_external(self) -> None:
        attendees = ["beispiel.de"] + ["fremd.example"] * 3
        self.assertEqual(PROFILE.classify("Termin", "beispiel.de", attendees), EXTERNAL_UNKNOWN)

    def test_ignored_domains_do_not_count(self) -> None:
        profile = Profile(contexts=PROFILE.contexts, ignored_domains=frozenset({"teams.example"}))
        attendees = ["beispiel.de"] + ["Teams.example"] * 3
        self.assertEqual(profile.classify("Termin", "beispiel.de", attendees), "intern")

    def test_no_participants_is_other(self) -> None:
        self.assertEqual(PROFILE.classify("Feiertag"), OTHER)

    def test_empty_profile(self) -> None:
        self.assertEqual(Profile().classify("Termin", "beispiel.de"), EXTERNAL_UNKNOWN)
        self.assertEqual(Profile().describe(), "")


class TestDescribe(unittest.TestCase):
    def test_names_person_and_context_ids(self) -> None:
        text = PROFILE.describe()
        self.assertIn("Erika, Teamleitung, Beispiel GmbH", text)
        self.assertIn("- kunde-acme: Kunde ACME - Projekt Datenplattform", text)
        self.assertIn("- extern:", text)


class TestLoadProfile(unittest.TestCase):
    def write(self, text: str) -> Path:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "profile.toml"
        path.write_text(text, encoding="utf-8")
        return path

    def test_loads_and_normalises_case(self) -> None:
        self.assertEqual(load_profile(self.write(TOML)), PROFILE)

    def test_missing_file_gives_empty_profile(self) -> None:
        self.assertEqual(load_profile(Path("/nicht/vorhanden.toml")), Profile())

    def test_voice_settings(self) -> None:
        profile = load_profile(
            self.write('[voice]\nenabled = false\nmodel = "de_DE-kerstin-medium"\nspeed = 1.2\nspeaker = 3\n')
        )
        self.assertEqual(
            (profile.voice_enabled, profile.voice_model, profile.voice_speed, profile.voice_speaker),
            (False, "de_DE-kerstin-medium", 1.2, 3),
        )
        self.assertEqual((Profile().voice_model, Profile().voice_speed), ("de_DE-thorsten-high", 1.0))
        for bad in ("speed = 5", 'speed = "schnell"', "speaker = -1"):
            with self.assertRaises(ProfileError):
                load_profile(self.write(f"[voice]\n{bad}\n"))

    def test_loads_state(self) -> None:
        profile = load_profile(self.write('[person]\nstate = "he"\n'))
        self.assertEqual(profile.state, "HE")
        self.assertIn("Arbeitsort: Hessen", profile.describe())

    def test_rejects_unknown_state(self) -> None:
        with self.assertRaises(ProfileError):
            load_profile(self.write('[person]\nstate = "Hessen"\n'))

    def test_loads_stress_and_customer_days(self) -> None:
        text = '[[contexts]]\nid = "k"\nkind = "kunde"\nstress = "Hoch"\nonsite_days = ["Mi", "freitag"]\n'
        context = load_profile(self.write(text)).contexts[0]
        self.assertEqual((context.stress, context.onsite_days), ("hoch", frozenset({2, 4})))
        self.assertIn("Stresslevel hoch; Kundentag Mi, Fr", load_profile(self.write(text)).describe())

    def test_rejects_unknown_stress_and_weekday(self) -> None:
        for field in ('stress = "extrem"', 'onsite_days = ["Xy"]'):
            with self.assertRaises(ProfileError):
                load_profile(self.write(f'[[contexts]]\nid = "k"\nkind = "kunde"\n{field}\n'))

    def test_pre_planning_day_and_time(self) -> None:
        self.assertEqual((Profile().plan_auto, Profile().plan_auto_at), (True, (4, 13, 0)))
        profile = load_profile(self.write('[planning]\nauto = false\nauto_at = "Do 9:30"\n'))
        self.assertEqual((profile.plan_auto, profile.plan_auto_at), (False, (3, 9, 30)))
        self.assertEqual(load_profile(self.write('[planning]\nauto_at = "freitag 13:00"\n')).plan_auto_at, (4, 13, 0))
        for bad in ('"13:00"', '"fr"', '"fr 25:00"', '"fr 13:5"', '"xy 13:00"', '"mo 8:00"', '"Montag 11:00"'):
            with self.subTest(auto_at=bad), self.assertRaises(ProfileError):
                load_profile(self.write(f"[planning]\nauto_at = {bad}\n"))

    def test_rejects_unknown_kind(self) -> None:
        with self.assertRaises(ProfileError):
            load_profile(self.write('[[contexts]]\nid = "x"\nkind = "privat"\n'))

    def test_rejects_reserved_id(self) -> None:
        with self.assertRaises(ProfileError):
            load_profile(self.write('[[contexts]]\nid = "extern"\nkind = "kunde"\n'))

    def test_rejects_missing_field(self) -> None:
        with self.assertRaises(ProfileError):
            load_profile(self.write('[[contexts]]\nid = "x"\n'))

    def test_rejects_broken_toml(self) -> None:
        with self.assertRaises(ProfileError):
            load_profile(self.write("[person"))

    def test_klarheit_settings(self) -> None:
        self.assertEqual(
            (Profile().klarheit_katalog, Profile().klarheit_audio_tage, Profile().klarheit_transkript_tage), ("", 14, 90)
        )
        profile = load_profile(self.write('[klarheit]\nkatalog = " ~/katalog.toml "\naudio_tage = 7\ntranskript_tage = 30\n'))
        self.assertEqual(
            (profile.klarheit_katalog, profile.klarheit_audio_tage, profile.klarheit_transkript_tage),
            ("~/katalog.toml", 7, 30),
        )
        self.assertEqual(load_profile(self.write("[klarheit]\naudio_tage = 1\n")).klarheit_transkript_tage, 90)
        longest = load_profile(self.write("[klarheit]\ntranskript_tage = 3650\n"))
        self.assertEqual(longest.klarheit_transkript_tage, 3650)

    def test_rejects_nonsense_in_klarheit(self) -> None:
        for bad in ("audio_tage = 0", "transkript_tage = -5", 'audio_tage = "14"', "audio_tage = true",
                    "transkript_tage = 1.5", "katalog = 3", "katalog = []", "transkript_tage = 3651",
                    "audio_tage = 99999999", "audio_days = 7"):  # fmt: skip
            with self.subTest(line=bad), self.assertRaises(ProfileError):
                load_profile(self.write(f"[klarheit]\n{bad}\n"))
        with self.assertRaises(ProfileError):
            load_profile(self.write('klarheit = "an"\n'))

    def test_example_profile_loads(self) -> None:
        example = Path(__file__).resolve().parent.parent / "profile.example.toml"
        profile = load_profile(example)
        self.assertEqual((profile.klarheit_katalog, profile.klarheit_audio_tage), ("", 14))
        commented = example.read_text(encoding="utf-8").replace("# [klarheit]", "[klarheit]")
        for key in ("katalog", "audio_tage", "transkript_tage"):
            commented = commented.replace(f"# {key} = ", f"{key} = ")
        profile = load_profile(self.write(commented))
        self.assertEqual(
            (profile.klarheit_katalog, profile.klarheit_audio_tage, profile.klarheit_transkript_tage),
            ("~/.config/local-agents/klarheit-katalog.toml", 14, 90),
        )


class TestModels(unittest.TestCase):
    def test_agent_entry_wins_over_default_and_default_over_nothing(self) -> None:
        profile = Profile(models={"default": "gross", "status": "klein"})
        self.assertEqual(profile.model_for("status"), "klein")
        self.assertEqual(profile.model_for("termin"), "gross")
        self.assertEqual(Profile().model_for("termin"), "")

    def test_feedback_follows_the_planner_unless_it_has_its_own(self) -> None:
        self.assertEqual(Profile(models={"default": "gross", "planner": "plan"}).model_for("rueckmeldung"), "plan")
        self.assertEqual(Profile(models={"default": "gross"}).model_for("rueckmeldung"), "gross")
        self.assertEqual(
            Profile(models={"planner": "plan", "rueckmeldung": "eigen"}).model_for("rueckmeldung"), "eigen"
        )
        self.assertEqual(Profile(models={"planner": "plan"}).model_for("status"), "")


if __name__ == "__main__":
    unittest.main()
