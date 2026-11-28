"""Geheimnisse im macOS-Schluesselbund: lesen und ablegen.

Gelesen wird zuerst die Umgebungsvariable, dann der Eintrag im Schluesselbund
(``security find-generic-password``). Abgelegt wird ueber
``security add-generic-password ... -w``, mit ``-w`` als letztem Argument: Dann
fragt ``security`` selbst nach dem Wert und zeigt ihn beim Tippen nicht an. So
steht ein Schluessel weder in der Prozessliste noch in der Umgebung, in einem
Protokoll oder in einer plist.

Einschraenkung: Einen Eintrag, den ``security`` angelegt hat, kann jeder Prozess
unter deinem Konto ueber dasselbe Werkzeug ohne Rueckfrage lesen.
"""

import getpass
import os
import subprocess
from collections.abc import Callable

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
