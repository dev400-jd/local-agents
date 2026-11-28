"""Geheimnisse im macOS-Schluesselbund: lesen und ablegen.

Gelesen wird zuerst die Umgebungsvariable, dann der Eintrag im Schluesselbund
(``security find-generic-password``). Abgelegt wird ueber
``security add-generic-password ... -w``, mit ``-w`` als letztem Argument: Dann
fragt ``security`` selbst nach dem Wert und zeigt ihn beim Tippen nicht an. So
steht ein Schluessel weder in der Prozessliste noch in der Umgebung, in einem
Protokoll oder in einer plist.

Einschraenkung: Einen Eintrag, den ``security`` angelegt hat, kann jeder Prozess
unter deinem Konto ueber dasselbe Werkzeug ohne Rueckfrage lesen.

Eintraege, die das Programm selbst schreibt und liest (``read_item``,
``write_item``, etwa die Anmeldung beim ChatGPT-Abo als JSON), gehen nicht ueber
``security``: Beim Nachfragen liest es hoechstens 128 Zeichen (getpass), ueber
stdin (``security -i``) hoechstens eine Zeile von rund 4 KB, und ein Wert in den
Argumenten stuende in der Prozessliste. Anmeldedaten mit drei Tokens sind
laenger. Deshalb spricht ``MacKeychain`` den Schluesselbund ueber das
Security-Framework direkt an (ctypes); der Wert verlaesst den Prozess nur in den
Schluesselbund.

Einschraenkung: Vertraut ist ein so angelegter Eintrag dem Programm, das ihn
angelegt hat. Das ist nicht das venv, sondern das Python, auf das es zeigt
(etwa Homebrew python3.14, das als dessen Python.app laeuft). Ohne Rueckfrage
lesen kann ihn also jedes Skript, das mit diesem Python laeuft, auch aus anderen
venvs; andere Programme (auch ``security``) fragt macOS erst. Nach einem Update
von Python fragt macOS beim naechsten Lesen und Schreiben wahrscheinlich erneut.
"""

import ctypes
import getpass
import os
import subprocess
from collections.abc import Callable
from typing import Protocol

# Wie subprocess.run: Argumente rein, CompletedProcess raus.
Run = Callable[..., subprocess.CompletedProcess]


def secret(env: str, service: str, run: Run | None = None) -> str:
    """Der Wert aus der Umgebungsvariable ``env``, sonst aus dem Schluesselbund-Eintrag ``service``.

    Leer, wenn es keinen gibt; die Aufrufer melden das mit ihrem eigenen Text.
    """
    value = os.environ.get(env, "").strip() if env else ""
    if value:
        return value
    run = run or subprocess.run  # erst hier nachschlagen, damit Tests es ersetzen koennen
    try:
        result = run(
            ["security", "find-generic-password", "-s", service, "-w"],
            capture_output=True,
            text=True,
            check=False,
        )
    except FileNotFoundError:  # kein macOS
        return ""
    if result.returncode == 0 and result.stdout.strip():
        return result.stdout.strip()
    return ""


def set_secret(service: str, account: str = "", run: Run | None = None) -> bool:
    """Legt einen Wert unter ``service`` ab oder ersetzt ihn; ``security`` fragt selbst verdeckt danach.

    ``-w`` steht am Ende ohne Wert, damit der Schluessel nie in den Argumenten
    steht. True, wenn ``security`` ohne Fehler endet.
    """
    run = run or subprocess.run
    command = ["security", "add-generic-password", "-U", "-s", service, "-a", account or getpass.getuser(), "-w"]
    try:
        result = run(command, check=False)
    except FileNotFoundError:
        return False
    return result.returncode == 0


def setup_command(service: str) -> str:
    """Der Befehl, mit dem man den Wert von Hand ablegt (fuer Fehlertexte)."""
    return f'security add-generic-password -s {service} -a "$USER" -w'


# --- Eintraege, die das Programm selbst schreibt (Security-Framework statt security)

SECURITY = "/System/Library/Frameworks/Security.framework/Security"
CORE_FOUNDATION = "/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation"
ITEM_NOT_FOUND = -25300  # errSecItemNotFound
# Haeufige Codes (SecBase.h) mit dem, was sie fuer dich heissen.
STATUS_TEXTS = {
    -128: "Zugriff abgelehnt",  # errSecUserCanceled: bei der Nachfrage von macOS abgelehnt
    -25293: "Kennwort des Schlüsselbunds abgelehnt",  # errSecAuthFailed
    -25308: "keine Nachfrage möglich, etwa im Hintergrund",  # errSecInteractionNotAllowed
}


class KeychainError(Exception):
    """Der Schluesselbund hat einen Eintrag nicht gelesen oder nicht gespeichert.

    ``reason`` sagt kurz, warum (etwa "Zugriff abgelehnt, Code -128"), fuer Texte, die den Eintrag selbst nennen.
    """

    def __init__(self, message: str, reason: str = "") -> None:
        super().__init__(message)
        self.reason = reason or message


def _status_text(status: int) -> str:
    known = STATUS_TEXTS.get(status)
    return f"{known}, Code {status}" if known else f"Code {status}"


class Vault(Protocol):
    """Wo ``read_item`` und ``write_item`` ablegen; in Tests ein dict-artiger Ersatz."""

    def find(self, service: str) -> bytes | None: ...

    def store(self, service: str, account: str, data: bytes) -> None: ...


class MacKeychain:
    """Der Standard-Schluesselbund ueber das Security-Framework (ctypes), ohne Unterprozess.

    ``lib`` und ``cf`` ersetzen in Tests die Frameworks.
    """

    def __init__(self, lib=None, cf=None) -> None:
        try:
            self.lib = lib or ctypes.cdll.LoadLibrary(SECURITY)
            self.cf = cf or ctypes.cdll.LoadLibrary(CORE_FOUNDATION)
        except OSError as exc:  # kein macOS
            raise KeychainError(f"Der Schlüsselbund von macOS ist nicht erreichbar ({exc}).", "kein macOS") from exc
        u32, ptr = ctypes.c_uint32, ctypes.c_void_p
        self.lib.SecKeychainFindGenericPassword.argtypes = [
            ptr, u32, ctypes.c_char_p, u32, ctypes.c_char_p,
            ctypes.POINTER(u32), ctypes.POINTER(ptr), ctypes.POINTER(ptr),
        ]  # fmt: skip
        self.lib.SecKeychainAddGenericPassword.argtypes = [
            ptr, u32, ctypes.c_char_p, u32, ctypes.c_char_p, u32, ctypes.c_char_p, ctypes.POINTER(ptr),
        ]
        self.lib.SecKeychainItemModifyAttributesAndData.argtypes = [ptr, ptr, u32, ctypes.c_char_p]
        self.lib.SecKeychainItemFreeContent.argtypes = [ptr, ptr]
        for name in ("SecKeychainFindGenericPassword", "SecKeychainAddGenericPassword",
                     "SecKeychainItemModifyAttributesAndData", "SecKeychainItemFreeContent"):
            getattr(self.lib, name).restype = ctypes.c_int32
        self.cf.CFRelease.argtypes = [ptr]
        self.cf.CFRelease.restype = None

    def _search(self, service: str, with_data: bool) -> tuple[bytes | None, ctypes.c_void_p | None]:
        """Daten (wenn ``with_data``) und Verweis des Eintrags; (None, None), wenn es keinen gibt."""
        name = service.encode()
        length, data, item = ctypes.c_uint32(0), ctypes.c_void_p(), ctypes.c_void_p()
        status = self.lib.SecKeychainFindGenericPassword(
            None, len(name), name, 0, None,
            ctypes.byref(length) if with_data else None, ctypes.byref(data) if with_data else None, ctypes.byref(item),
        )  # fmt: skip
        if status == ITEM_NOT_FOUND:
            return None, None
        if status != 0:
            reason = _status_text(status)
            raise KeychainError(f"Der Schlüsselbund hat {service} nicht gelesen ({reason}).", reason)
        if not with_data:
            return None, item
        try:
            return ctypes.string_at(data, length.value), item
        finally:
            self.lib.SecKeychainItemFreeContent(None, data)

    def find(self, service: str) -> bytes | None:
        value, item = self._search(service, with_data=True)
        if item is not None and item.value:
            self.cf.CFRelease(item)
        return value

    def store(self, service: str, account: str, data: bytes) -> None:
        _, item = self._search(service, with_data=False)
        if item is not None and item.value:
            try:
                status = self.lib.SecKeychainItemModifyAttributesAndData(item, None, len(data), data)
            finally:
                self.cf.CFRelease(item)
        else:
            name, owner = service.encode(), account.encode()
            status = self.lib.SecKeychainAddGenericPassword(
                None, len(name), name, len(owner), owner, len(data), data, None
            )
        if status != 0:
            reason = _status_text(status)
            raise KeychainError(f"Der Schlüsselbund hat {service} nicht gespeichert ({reason}).", reason)


def read_item(service: str, vault: Vault | None = None) -> str | None:
    """Der Text des Eintrags ``service``; None, wenn es keinen gibt."""
    data = (vault or MacKeychain()).find(service)
    return None if data is None else data.decode("utf-8")


def write_item(service: str, value: str, vault: Vault | None = None, account: str = "") -> None:
    """Legt ``value`` unter ``service`` ab oder ersetzt den Eintrag; der Wert steht nie in Argumenten."""
    (vault or MacKeychain()).store(service, account or getpass.getuser(), value.encode("utf-8"))
