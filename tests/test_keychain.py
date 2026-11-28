"""Tests fuer den Zugriff auf den Schluesselbund (ohne echten Schluesselbund: security und das
Security-Framework sind nachgestellt)."""

import ctypes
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


class Symbol:
    """Eine Funktion der Bibliothek: aufrufbar, mit argtypes und restype wie bei ctypes."""

    def __init__(self, function) -> None:
        self.function = function

    def __call__(self, *args):
        return self.function(*args)


class FakeSecurityFramework:
    """Stellt die Funktionen des Security-Frameworks nach, die MacKeychain aufruft (ctypes-Verweise wie echt)."""

    def __init__(self, items: dict[bytes, bytes] | None = None, status: int = 0) -> None:
        self.items = dict(items or {})
        self.status = status  # Fehlercode fuer jeden Aufruf
        self.buffers: list = []
        self.calls: list[tuple] = []
        self.current = b""
        self.SecKeychainFindGenericPassword = Symbol(self.find)
        self.SecKeychainAddGenericPassword = Symbol(self.add)
        self.SecKeychainItemModifyAttributesAndData = Symbol(self.modify)
        self.SecKeychainItemFreeContent = Symbol(self.free)
        self.CFRelease = Symbol(self.release)

    def find(self, chain, service_length, service, account_length, account, length, data, item):
        self.calls.append(("find", service[:service_length], length is not None))
        if self.status:
            return self.status
        if service not in self.items:
            return keychain.ITEM_NOT_FOUND
        if data is not None:
            buffer = ctypes.create_string_buffer(self.items[service])
            self.buffers.append(buffer)
            length._obj.value = len(self.items[service])
            data._obj.value = ctypes.addressof(buffer)
        item._obj.value = 4711
        self.current = service
        return 0

    def add(self, chain, service_length, service, account_length, account, length, data, item):
        self.calls.append(("add", service, account, data[:length]))
        self.items[service] = data[:length]
        return 0

    def modify(self, item, attributes, length, data):
        self.calls.append(("modify", item.value, data[:length]))
        self.items[self.current] = data[:length]
        return 0

    def free(self, attributes, data):
        self.calls.append(("free",))
        return 0

    def release(self, item):
        self.calls.append(("release", item.value))


class TestItems(unittest.TestCase):
    """Eintraege, die das Programm selbst schreibt: ueber das Security-Framework, nie ueber Argumente."""

    def vault(self, framework: FakeSecurityFramework) -> keychain.MacKeychain:
        return keychain.MacKeychain(framework, framework)

    def test_read_existing_and_missing(self) -> None:
        framework = FakeSecurityFramework({b"local-agents-chatgpt": b'{"a": 1}'})
        self.assertEqual(keychain.read_item("local-agents-chatgpt", self.vault(framework)), '{"a": 1}')
        self.assertEqual([call[0] for call in framework.calls], ["find", "free", "release"])
        self.assertIsNone(keychain.read_item("gibt-es-nicht", self.vault(framework)))

    def test_write_adds_or_replaces(self) -> None:
        framework = FakeSecurityFramework()
        long_value = "x" * 6000  # laenger, als security ueber stdin oder beim Nachfragen nimmt
        keychain.write_item("local-agents-chatgpt", long_value, self.vault(framework), account="erika")
        self.assertEqual(framework.calls[-1], ("add", b"local-agents-chatgpt", b"erika", long_value.encode()))
        keychain.write_item("local-agents-chatgpt", "neu", self.vault(framework), account="erika")
        self.assertEqual(framework.calls[-2:], [("modify", 4711, b"neu"), ("release", 4711)])
        self.assertEqual(framework.items[b"local-agents-chatgpt"], b"neu")
        # Beim Ersetzen liest es die alten Daten gar nicht erst.
        self.assertIn(("find", b"local-agents-chatgpt", False), framework.calls)
        self.assertNotIn(("free",), framework.calls)

    def test_errors_name_the_code_but_not_the_value(self) -> None:
        with self.assertRaises(keychain.KeychainError) as caught:
            keychain.read_item("x", self.vault(FakeSecurityFramework(status=-128)))
        self.assertIn("nicht gelesen (Zugriff abgelehnt, Code -128)", str(caught.exception))
        self.assertEqual(caught.exception.reason, "Zugriff abgelehnt, Code -128")
        framework = FakeSecurityFramework()
        framework.SecKeychainAddGenericPassword = Symbol(lambda *args: -25299)
        with self.assertRaises(keychain.KeychainError) as caught:
            keychain.write_item("x", "GEHEIM", self.vault(framework), account="erika")
        self.assertIn("nicht gespeichert (Code -25299)", str(caught.exception))
        self.assertEqual(caught.exception.reason, "Code -25299")
        self.assertNotIn("GEHEIM", str(caught.exception))

    def test_no_subprocess_involved(self) -> None:
        framework = FakeSecurityFramework()
        with mock.patch("subprocess.run", side_effect=AssertionError("kein security")):
            keychain.write_item("x", "geheim", self.vault(framework), account="erika")
            self.assertEqual(keychain.read_item("x", self.vault(framework)), "geheim")


if __name__ == "__main__":
    unittest.main()
