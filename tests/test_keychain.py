"""Tests fuer den Zugriff auf den Schluesselbund (ohne echten Schluesselbund: security ist nachgestellt)."""

import os
import subprocess
import unittest
from unittest import mock

from local_agents import keychain


class FakeSecurity:
    """Stellt ``security`` nach: merkt sich die Aufrufe, liefert einen festen Ausgang."""

    def __init__(self, stdout: str = "", code: int = 0, missing: bool = False) -> None:
        self.stdout, self.code, self.missing = stdout, code, missing
        self.calls: list[list[str]] = []

    def __call__(self, args: list[str], **kwargs) -> subprocess.CompletedProcess:
        self.calls.append(list(args))
        if self.missing:
            raise FileNotFoundError("security")
        return subprocess.CompletedProcess(args, self.code, self.stdout, "")


class TestSecret(unittest.TestCase):
    def test_environment_comes_first(self) -> None:
        security = FakeSecurity("aus-dem-schluesselbund\n")
        with mock.patch.dict(os.environ, {"BEISPIEL_KEY": " aus-der-umgebung "}):
            self.assertEqual(keychain.secret("BEISPIEL_KEY", "local-agents-beispiel", security), "aus-der-umgebung")
        self.assertEqual(security.calls, [])

    def test_keychain_is_read_without_the_value_in_the_arguments(self) -> None:
        security = FakeSecurity("geheim\n")
        with mock.patch.dict(os.environ, {"BEISPIEL_KEY": ""}):
            self.assertEqual(keychain.secret("BEISPIEL_KEY", "local-agents-beispiel", security), "geheim")
        self.assertEqual(security.calls, [["security", "find-generic-password", "-s", "local-agents-beispiel", "-w"]])

    def test_nothing_found_is_empty(self) -> None:
        with mock.patch.dict(os.environ, {"BEISPIEL_KEY": ""}):
            self.assertEqual(keychain.secret("BEISPIEL_KEY", "x", FakeSecurity(code=44)), "")
            self.assertEqual(keychain.secret("BEISPIEL_KEY", "x", FakeSecurity(missing=True)), "")
            self.assertEqual(keychain.secret("BEISPIEL_KEY", "x", FakeSecurity("  \n")), "")

    def test_subprocess_is_looked_up_at_call_time(self) -> None:
        # Tests anderer Module ersetzen subprocess.run; der echte Schluesselbund bleibt unberuehrt.
        with mock.patch.dict(os.environ, {"BEISPIEL_KEY": ""}), mock.patch(
            "subprocess.run", side_effect=FileNotFoundError
        ) as run:
            self.assertEqual(keychain.secret("BEISPIEL_KEY", "x"), "")
        run.assert_called_once()


class TestSetSecret(unittest.TestCase):
    def test_security_asks_for_the_value_itself(self) -> None:
        security = FakeSecurity()
        self.assertTrue(keychain.set_secret("local-agents-beispiel", "erika", security))
        (call,) = security.calls
        self.assertEqual(
            call, ["security", "add-generic-password", "-U", "-s", "local-agents-beispiel", "-a", "erika", "-w"]
        )
        self.assertEqual(call[-1], "-w")  # ohne Wert dahinter: security fragt verdeckt

    def test_failure_and_missing_tool(self) -> None:
        self.assertFalse(keychain.set_secret("x", "erika", FakeSecurity(code=1)))
        self.assertFalse(keychain.set_secret("x", "erika", FakeSecurity(missing=True)))

    def test_setup_command_names_the_service(self) -> None:
        self.assertEqual(
            keychain.setup_command("local-agents-openai"),
            'security add-generic-password -s local-agents-openai -a "$USER" -w',
        )


if __name__ == "__main__":
    unittest.main()
