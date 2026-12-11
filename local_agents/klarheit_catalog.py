"""Methodik-Katalog des Klarheitstools: Bloecke, Hilfsfragen, Luecken, Marken.

Der Katalog ist eine TOML-Datei ausserhalb des Repos. Den Wortlaut (Leitfragen,
Hilfsfragen, Nicht-tun-Listen, Marken) pflegen die Methodik-Verantwortlichen
dort; der Code kennt nur das Schema und prueft es. Im Repo liegt mit
``klarheit.example.toml`` ein gueltiges Beispiel mit Platzhaltern.

Spaetere Stufen lesen hier nach, welche Bloecke es gibt, welche Zettelfarbe zu
welchem Block gehoert (das Board legt der Consultant als leere Kopie der
Vorlage an; die Farbe eines Zettels bestimmt dort den Block), welche Facetten
und Bezuege erlaubt sind und welche Luecken mit welcher Folgefrage zaehlen.

Aufruf:
  python -m local_agents.klarheit_catalog               den Katalog am Fundort pruefen und zusammenfassen
  python -m local_agents.klarheit_catalog pfad.toml     eine bestimmte Datei pruefen
  python -m local_agents.klarheit_catalog --voll        dazu alle Texte zeigen (auch Quelle und Leitfragen)

Fundort, das erste gewinnt: der Pfad als Argument, die Umgebungsvariable
LOCAL_AGENTS_KLARHEIT_KATALOG, ``katalog`` unter ``[klarheit]`` im Profil,
sonst ~/.config/local-agents/klarheit-katalog.toml.

Rueckgabe: 0 = gueltig, 1 = Maengel (Liste auf stderr), 2 = falscher Aufruf.

Der Ablauf:

1. Lesen (Code): Die Datei wird einmal als Bytes gelesen. Daraus entstehen der
   Inhalt (TOML) und die Katalogversion: ``version`` aus der Datei plus die
   ersten 12 Zeichen der SHA-256-Pruefsumme, damit jede Aenderung die Version
   aendert.
2. Form pruefen (Code): Felder, Typen, Pflichtfelder, keine unbekannten Felder
   (Tippfehler).
3. Inhalt pruefen (Code): feste Mengen (Block-ids, Farben, Seiten, Regeln,
   Gespraechsarten), eindeutige ids, aufloesbare Verweise, eindeutige Farben,
   alle sechs Bloecke, vollstaendig beschriebene Luecken. Alle Maengel kommen
   gesammelt in einer ``CatalogError``.
4. Zeigen (Code): eine Uebersicht fuer die Methodik-Verantwortlichen.

Ein Sprachmodell ist nicht beteiligt.
"""

import hashlib
import json
import os
import re
import sys
import tomllib
from collections import Counter
from collections.abc import Iterator
from pathlib import Path
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, Strict, StringConstraints, ValidationError

from local_agents.profile import Profile, ProfileError, load_profile

ENV = "LOCAL_AGENTS_KLARHEIT_KATALOG"
DEFAULT_CATALOG_PATH = Path.home() / ".config" / "local-agents" / "klarheit-katalog.toml"
EXAMPLE = "klarheit.example.toml"

# Die sechs Bloecke der Vorlage; jeder steht genau einmal im Katalog.
BLOCK_IDS = ("status_quo", "probleme", "ziele", "echte_ziele", "huerden", "weg")
# Diese Bloecke duerfen dieselbe Nummer tragen (auf dem Board beide "2").
SHARED_NUMBER = frozenset({"ziele", "echte_ziele"})
# Farben der Miro-Haftnotizen. Die Farbe eines Zettels bestimmt den Block, also je Block eine eigene.
STICKY_COLORS = (
    "gray", "light_yellow", "yellow", "orange", "light_green", "green", "dark_green", "cyan",
    "light_pink", "pink", "violet", "red", "light_blue", "blue", "dark_blue", "black",
)  # fmt: skip
SIDES = ("aktuell", "zukunft", "weg")  # Bereich auf dem Board: aktuelle Situation, zukuenftige, der Weg dazwischen
CONVERSATION_TYPES = ("vorqualifizierung", "beratungsgespraech")
DONT_KINDS = ("verbot", "empfehlung")
TREATMENTS = ("keine_karte", "normal")  # was aus Antworten auf eine Fragengruppe wird
# Lueckenregeln und die Felder, die jede braucht (Pflicht) bzw. nicht haben darf.
BLOCK_EMPTY, FACET_MISSING, NO_RELATION = "block_leer", "facette_fehlt", "karte_ohne_bezug"
RULE_FIELDS = {
    BLOCK_EMPTY: (),
    FACET_MISSING: ("facetten",),
    NO_RELATION: ("von_facetten", "fehlt_facette"),
}
ID_PATTERN = re.compile(r"[a-z][a-z0-9_]*")

Text = Annotated[str, Strict(), StringConstraints(strip_whitespace=True, min_length=1)]
Name = Annotated[str, Strict()]  # Kennung oder fester Wert; geprueft im zweiten Durchgang
Count = Annotated[int, Strict()]


class CatalogError(ValueError):
    """Der Methodik-Katalog fehlt oder ist fehlerhaft; der Text nennt alle Maengel."""


class _Fest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Hilfsfrage(_Fest):
    id: Name
    text: Text


class NichtTun(_Fest):
    id: Name
    text: Text
    art: Name  # DONT_KINDS


class Facette(_Fest):
    id: Name
    name: Text
    fragen: tuple[Name, ...] = ()  # ids von Hilfsfragen desselben Blocks


class Luecke(_Fest):
    """Wann ein Block als unvollstaendig gilt und was der Consultant fragen kann."""

    id: Name
    regel: Name  # RULE_FIELDS
    # facette_fehlt: Luecke, wenn keine Karte des Blocks eine dieser Facetten hat.
    facetten: tuple[Name, ...] = ()
    # karte_ohne_bezug: je Karte mit einer der von_facetten (eigener Block) fehlt eine
    # Karte mit fehlt_facette (beliebiger Block), die sich auf sie bezieht.
    von_facetten: tuple[Name, ...] = ()
    fehlt_facette: Name = ""
    folgefragen: tuple[Name, ...] = Field(min_length=1)  # ids von Hilfsfragen, beliebiger Block
    gilt_fuer: tuple[Name, ...] | None = None  # Gespraechsarten; fehlt das Feld, gelten alle
    hinweis: str = ""  # Text an den Consultant


class Block(_Fest):
    id: Name  # BLOCK_IDS
    nr: Count
    label: Text
    farbe: Name  # STICKY_COLORS
    seite: Name  # SIDES
    leitfrage: Text
    hilfsfragen: tuple[Hilfsfrage, ...] = Field(default=(), alias="hilfsfrage")
    nicht_tun: tuple[NichtTun, ...] = ()
    facetten: tuple[Facette, ...] = Field(default=(), alias="facette")
    luecken: tuple[Luecke, ...] = Field(default=(), alias="luecke")


class Bezug(_Fest):
    """Erlaubter Bezug einer Karte auf eine andere: "block" oder "block.facette"."""

    von: Name
    nach: Name


class Marken(_Fest):
    """Wendungen, an denen der Code Beraterteile und Abschnitte im Transkript erkennt."""

    recap: tuple[Text, ...] = ()
    ideenangebot: tuple[Text, ...] = ()
    framing: tuple[Text, ...] = ()
    kritische_hinterfragung: tuple[Text, ...] = ()
    abgleich: tuple[Text, ...] = ()
    zustimmung: tuple[Text, ...] = ()


class Fragengruppe(_Fest):
    """Fragen zur Gespraechsfuehrung quer durch alle Bloecke."""

    id: Name
    name: Text
    behandlung: Name  # TREATMENTS
    fragen: tuple[Text, ...] = ()


class Woerter(_Fest):
    bewertung: tuple[Text, ...] = ()
    relativierung: tuple[Text, ...] = ()
    vage: tuple[Text, ...] = ()
    loesung_technik: tuple[Text, ...] = ()


class Kartengrenzen(_Fest):
    max_zeichen: Count
    min_woerter: Count
    max_woerter: Count


class Katalog(_Fest):
    """Der gepruefte Katalog; nur ueber ``load_catalog`` oder ``build_catalog`` anlegen."""

    version: Text
    quelle: str = ""
    gespraechsarten: tuple[Name, ...] = Field(min_length=1)
    karte: Kartengrenzen
    bloecke: tuple[Block, ...] = Field(alias="block")
    bezuege: tuple[Bezug, ...] = Field(default=(), alias="bezug")
    marken: Marken = Marken()
    fragengruppen: tuple[Fragengruppe, ...] = Field(default=(), alias="fragengruppe")
    woerter: Woerter = Woerter()

    _datei: str = PrivateAttr(default="")
    _katalog_version: str = PrivateAttr(default="")

    @property
    def datei(self) -> str:
        """Woher der Katalog stammt (Pfad oder Bezeichnung)."""
        return self._datei

    @property
    def katalog_version(self) -> str:
        """``version`` plus Pruefsumme der Datei; aendert sich mit jeder Aenderung."""
        return self._katalog_version

    def block(self, block_id: str) -> Block:
        for block in self.bloecke:
            if block.id == block_id:
                return block
        raise KeyError(block_id)

    def block_for_color(self, farbe: str) -> Block | None:
        """Der Block zu einer Zettelfarbe; None, wenn kein Block diese Farbe hat."""
        return next((block for block in self.bloecke if block.farbe == farbe), None)

    def hilfsfrage(self, frage_id: str) -> Hilfsfrage:
        for block in self.bloecke:
            for frage in block.hilfsfragen:
                if frage.id == frage_id:
                    return frage
        raise KeyError(frage_id)

    def facetten(self, block_id: str) -> tuple[Facette, ...]:
        return self.block(block_id).facetten

    def block_of_facette(self, facette_id: str) -> Block:
        """Der Block, zu dem eine Facette gehoert (Facetten-ids sind im ganzen Katalog eindeutig)."""
        for block in self.bloecke:
            if any(facette.id == facette_id for facette in block.facetten):
                return block
        raise KeyError(facette_id)

    def luecken(self, gespraechsart: str) -> Iterator[tuple[Block, Luecke]]:
        """Alle Lueckenregeln, die fuer diese Gespraechsart gelten, mit ihrem Block."""
        if gespraechsart not in self.gespraechsarten:
            raise KeyError(gespraechsart)
        for block in self.bloecke:
            for luecke in block.luecken:
                if luecke.gilt_fuer is None or gespraechsart in luecke.gilt_fuer:
                    yield block, luecke

    def bezug_erlaubt(self, von: str, nach: str) -> bool:
        """Ob eine Karte ``von`` ("block.facette") sich auf eine Karte ``nach`` beziehen darf.

        Ein Eintrag mit nur "block" deckt jede Facette dieses Blocks ab.
        """
        von_block, nach_block = von.partition(".")[0], nach.partition(".")[0]
        return any(
            bezug.von in (von, von_block) and bezug.nach in (nach, nach_block) for bezug in self.bezuege
        )


def catalog_path(path: Path | str | None = None, profile: Profile | None = None) -> Path:
    """Wo der Katalog liegt: Argument, Umgebung, Profil, Standard.

    Das Profil wird nur gelesen, wenn weder Argument noch Umgebung greifen.
    """
    if path:
        return Path(path).expanduser()
    if os.environ.get(ENV):
        return Path(os.environ[ENV]).expanduser()
    profile = profile if profile is not None else load_profile()
    if profile.klarheit_katalog:
        return Path(profile.klarheit_katalog).expanduser()
    return DEFAULT_CATALOG_PATH


def load_catalog(path: Path | str | None = None, profile: Profile | None = None) -> Katalog:
    """Laedt und prueft den Katalog; ``CatalogError`` mit allen Maengeln, wenn etwas nicht stimmt."""
    found = catalog_path(path, profile)
    if not found.is_file():
        raise CatalogError(
            f"Kein Methodik-Katalog unter {found}.\n"
            f"Die Vorlage {EXAMPLE} im Repo zeigt den Aufbau, mit Platzhaltern. Den echten Katalog mit "
            "dem Wortlaut des Leitfadens pflegen die Methodik-Verantwortlichen; er gehört nicht ins Repo.\n"
            f"Fundort festlegen: Pfad als Argument, {ENV} oder katalog unter [klarheit] im Profil."
        )
    raw = found.read_bytes()
    return build_catalog(_parse(raw, str(found)), str(found), raw)


def _parse(raw: bytes, source: str) -> dict[str, Any]:
    try:
        return tomllib.loads(raw.decode("utf-8"))
    except UnicodeDecodeError as exc:
        raise CatalogError(f"{source}: Die Datei ist kein UTF-8 (Byte {exc.start}).") from exc
    except tomllib.TOMLDecodeError as exc:
        raise CatalogError(f"{source}: TOML-Fehler: {exc}") from exc


def build_catalog(data: dict[str, Any], source: str = "", raw: bytes = b"") -> Katalog:
    """Prueft einen gelesenen Katalog (Form, dann Inhalt) und gibt ihn zurueck.

    ``raw`` sind die Bytes der Datei fuer die Katalogversion; ohne sie zaehlt der Inhalt.
    """
    try:
        catalog = Katalog.model_validate(data)
    except ValidationError as exc:
        raise CatalogError(_report(source, [_form_problem(error, data) for error in exc.errors()])) from exc
    problems = _content_problems(catalog)
    if problems:
        raise CatalogError(_report(source, problems))
    digest = hashlib.sha256(raw or json.dumps(data, sort_keys=True, default=str).encode("utf-8")).hexdigest()[:12]
    catalog._datei = source
    catalog._katalog_version = f"{catalog.version}+{digest}"
    return catalog


def _report(source: str, problems: list[str]) -> str:
    head = f"{source}: " if source else ""
    count = "1 Mangel" if len(problems) == 1 else f"{len(problems)} Mängel"
    return f"{head}Der Methodik-Katalog hat {count}:\n" + "\n".join(f"- {problem}" for problem in problems)


# Deutsche Texte zu den Fehlerarten von pydantic, die bei einem Katalog vorkommen.
_FORM_TEXTS = {
    "missing": "Pflichtfeld fehlt",
    "extra_forbidden": "unbekanntes Feld (Tippfehler?)",
    "string_type": "braucht einen Text in Anführungszeichen",
    "int_type": "braucht eine ganze Zahl",
    "list_type": "braucht eine Liste",
    "tuple_type": "braucht eine Liste",
    "model_type": "braucht eine Tabelle",
    "dict_type": "braucht eine Tabelle",
    "string_too_short": "darf nicht leer sein",
    "too_short": "braucht mindestens einen Eintrag",
}


def _form_problem(error: Any, data: dict[str, Any]) -> str:
    text = _FORM_TEXTS.get(error["type"], error["msg"])
    return f"{_where(error['loc'], data)}: {text}"


def _where(loc: tuple, data: Any) -> str:
    """Die Stelle eines Fehlers lesbar, mit der id statt der Position, wo es eine gibt."""
    parts: list[str] = []
    node = data
    for step in loc:
        if isinstance(step, int):
            item = node[step] if isinstance(node, list) and step < len(node) else None
            ident = item.get("id") if isinstance(item, dict) else None
            parts[-1] += f"[{ident}]" if isinstance(ident, str) and ident else f"[Nr. {step + 1}]"
            node = item
        else:
            parts.append(str(step))
            node = node.get(step) if isinstance(node, dict) else None
    return ".".join(parts) or "Datei"


def _duplicates(values: list) -> list:
    return [value for value, count in Counter(values).items() if count > 1]


def _content_problems(catalog: Katalog) -> list[str]:
    """Alle inhaltlichen Maengel, die die Form nicht abfaengt."""
    problems: list[str] = []
    add = problems.append

    def one_of(value: str, allowed: tuple[str, ...], where: str) -> None:
        if value not in allowed:
            add(f"{where}: unbekannter Wert „{value}“, erlaubt: {', '.join(allowed)}")

    def ident(value: str, where: str) -> None:
        if not ID_PATTERN.fullmatch(value):
            add(f"{where}: id „{value}“ nur aus Kleinbuchstaben, Ziffern und _, am Anfang ein Buchstabe")

    for kind in catalog.gespraechsarten:
        one_of(kind, CONVERSATION_TYPES, "gespraechsarten")
    for kind in _duplicates(list(catalog.gespraechsarten)):
        add(f"gespraechsarten: „{kind}“ steht doppelt")

    limits = catalog.karte
    if limits.max_zeichen <= 0:
        add("karte.max_zeichen: muss größer als 0 sein")
    if limits.min_woerter < 1:
        add("karte.min_woerter: muss mindestens 1 sein")
    if limits.min_woerter > limits.max_woerter:
        add(f"karte: min_woerter ({limits.min_woerter}) ist größer als max_woerter ({limits.max_woerter})")

    blocks = catalog.bloecke
    ids = [block.id for block in blocks]
    for block in blocks:
        one_of(block.id, BLOCK_IDS, f"block[{block.id}].id")
        one_of(block.farbe, STICKY_COLORS, f"block[{block.id}].farbe")
        one_of(block.seite, SIDES, f"block[{block.id}].seite")
        if block.nr < 0:
            add(f"block[{block.id}].nr: muss eine ganze Zahl ab 0 sein")
    for block_id in BLOCK_IDS:
        if block_id not in ids:
            add(f"block[{block_id}] fehlt; der Katalog braucht alle sechs Blöcke: {', '.join(BLOCK_IDS)}")
    for block_id in _duplicates(ids):
        add(f"block[{block_id}] steht doppelt")
    for color in _duplicates([block.farbe for block in blocks]):
        shared = ", ".join(block.id for block in blocks if block.farbe == color)
        add(f"Farbe „{color}“ gehört zu mehreren Blöcken ({shared}); die Farbe eines Zettels bestimmt den Block")
    for number in _duplicates([block.nr for block in blocks]):
        same = {block.id for block in blocks if block.nr == number}
        if same != SHARED_NUMBER:
            add(f"Nummer {number} tragen mehrere Blöcke ({', '.join(sorted(same))}); erlaubt nur für ziele und echte_ziele")

    questions = {frage.id: block.id for block in blocks for frage in block.hilfsfragen}
    facets = {facette.id: block.id for block in blocks for facette in block.facetten}
    for kind, values in (
        ("hilfsfrage", [frage.id for block in blocks for frage in block.hilfsfragen]),
        ("nicht_tun", [item.id for block in blocks for item in block.nicht_tun]),
        ("facette", [facette.id for block in blocks for facette in block.facetten]),
        ("luecke", [luecke.id for block in blocks for luecke in block.luecken]),
        ("fragengruppe", [gruppe.id for gruppe in catalog.fragengruppen]),
    ):
        for value in _duplicates(values):
            add(f"{kind}-id „{value}“ steht mehrfach im Katalog; ids müssen eindeutig sein")

    for block in blocks:
        here = f"block[{block.id}]"
        for frage in block.hilfsfragen:
            ident(frage.id, f"{here}.hilfsfrage[{frage.id}]")
        for item in block.nicht_tun:
            ident(item.id, f"{here}.nicht_tun[{item.id}]")
            one_of(item.art, DONT_KINDS, f"{here}.nicht_tun[{item.id}].art")
        for facette in block.facetten:
            where = f"{here}.facette[{facette.id}]"
            ident(facette.id, where)
            for frage in facette.fragen:
                if questions.get(frage) != block.id:
                    add(f"{where}.fragen: „{frage}“ ist keine Hilfsfrage dieses Blocks")
        for luecke in block.luecken:
            problems.extend(_gap_problems(catalog, block, luecke, questions, facets))

    for bezug in catalog.bezuege:
        for side, value in (("von", bezug.von), ("nach", bezug.nach)):
            reference_problem = _reference_problem(value, facets)
            if reference_problem:
                add(f"bezug {bezug.von} → {bezug.nach}: {side} {reference_problem}")
    for von, nach in _duplicates([(bezug.von, bezug.nach) for bezug in catalog.bezuege]):
        add(f"bezug {von} → {nach} steht doppelt")

    for gruppe in catalog.fragengruppen:
        ident(gruppe.id, f"fragengruppe[{gruppe.id}]")
        one_of(gruppe.behandlung, TREATMENTS, f"fragengruppe[{gruppe.id}].behandlung")
    return problems


def _reference_problem(value: str, facets: dict[str, str]) -> str:
    """Leer, wenn "block" oder "block.facette" aufloesbar ist; sonst der Mangel."""
    block_id, dot, facette = value.partition(".")
    if block_id not in BLOCK_IDS:
        return f"„{value}“: unbekannter Block, erlaubt: {', '.join(BLOCK_IDS)}"
    if dot and not facette:
        return f"„{value}“: nach dem Punkt fehlt die Facette; nur den Block schreiben oder block.facette"
    if facette and facets.get(facette) != block_id:
        return f"„{value}“: {block_id} hat keine Facette {facette}"
    return ""


def _gap_problems(
    catalog: Katalog, block: Block, luecke: Luecke, questions: dict[str, str], facets: dict[str, str]
) -> list[str]:
    where = f"block[{block.id}].luecke[{luecke.id}]"
    problems: list[str] = []
    add = problems.append
    if not ID_PATTERN.fullmatch(luecke.id):
        add(f"{where}: id „{luecke.id}“ nur aus Kleinbuchstaben, Ziffern und _, am Anfang ein Buchstabe")
    for frage in luecke.folgefragen:
        if frage not in questions:
            add(f"{where}.folgefragen: „{frage}“ ist keine Hilfsfrage im Katalog")
    for kind in luecke.gilt_fuer or ():
        if kind not in catalog.gespraechsarten:
            add(f"{where}.gilt_fuer: „{kind}“ steht nicht unter gespraechsarten ({', '.join(catalog.gespraechsarten)})")
    if luecke.gilt_fuer is not None and not luecke.gilt_fuer:
        add(f"{where}.gilt_fuer: leer; das Feld weglassen, wenn die Regel für alle Gesprächsarten gilt")

    if luecke.regel not in RULE_FIELDS:
        add(f"{where}.regel: unbekannte Regel „{luecke.regel}“, erlaubt: {', '.join(RULE_FIELDS)}")
        return problems
    given = {"facetten": luecke.facetten, "von_facetten": luecke.von_facetten, "fehlt_facette": luecke.fehlt_facette}
    needed = RULE_FIELDS[luecke.regel]
    for field_name, value in given.items():
        if field_name in needed and not value:
            add(f"{where}: Regel {luecke.regel} braucht {field_name}")
        elif field_name not in needed and value:
            add(f"{where}: {field_name} passt nicht zur Regel {luecke.regel}")
    for facette in (*luecke.facetten, *luecke.von_facetten):
        if facets.get(facette) != block.id:
            add(f"{where}: „{facette}“ ist keine Facette des Blocks {block.id}")
    if luecke.fehlt_facette and luecke.fehlt_facette not in facets:
        add(f"{where}.fehlt_facette: „{luecke.fehlt_facette}“ ist keine Facette im Katalog")
    elif luecke.regel == NO_RELATION and luecke.fehlt_facette:
        von_dort = f"{facets[luecke.fehlt_facette]}.{luecke.fehlt_facette}"
        for facette in luecke.von_facetten:
            if facets.get(facette) == block.id and not catalog.bezug_erlaubt(von_dort, f"{block.id}.{facette}"):
                add(f"{where}: kein [[bezug]] von {von_dort} nach {block.id}.{facette}; so wäre die Lücke nie zu schließen")
    return problems


def overview_lines(catalog: Katalog, full: bool = False) -> list[str]:
    """Die Uebersicht fuer die Methodik-Verantwortlichen; mit ``full`` alle Texte.

    Ohne ``full`` stehen nur Zahlen, ids, Farben und Blocknamen da, keine Texte
    aus dem Katalog (auch nicht Quelle und Leitfragen): So laesst sich die
    Uebersicht weitergeben, ohne Wortlaut des Leitfadens mitzuschicken.
    """
    limits = catalog.karte
    lines = [
        f"Methodik-Katalog: {catalog.datei}",
        f"Version: {catalog.katalog_version}",
    ]
    if catalog.quelle and full:
        lines.append(f"Quelle: {catalog.quelle}")
    lines += [
        f"Gesprächsarten: {', '.join(catalog.gespraechsarten)}",
        f"Karte: höchstens {limits.max_zeichen} Zeichen, {limits.min_woerter} bis {limits.max_woerter} Wörter",
        "",
    ]
    for block in sorted(catalog.bloecke, key=lambda block: block.nr):
        prohibitions = sum(item.art == "verbot" for item in block.nicht_tun)
        recommendations = len(block.nicht_tun) - prohibitions
        lines.append(f"{block.nr}  {block.label} ({block.id}) · Farbe {block.farbe} · Seite {block.seite}")
        if full:
            lines.append(f"   Leitfrage: {block.leitfrage}")
        lines += [
            f"   Hilfsfragen {len(block.hilfsfragen)} · Nicht tun {len(block.nicht_tun)} "
            f"(Verbote {prohibitions}, Empfehlungen {recommendations}) · Facetten {len(block.facetten)} "
            f"· Lücken {len(block.luecken)}",
        ]
        if full:
            lines += _block_details(catalog, block)
        lines.append("")
    marks = catalog.marken
    lines += [
        f"Bezüge: {len(catalog.bezuege)}",
        "Marken: " + ", ".join(f"{name} {len(values)}" for name, values in marks),
        "Fragengruppen: "
        + (", ".join(f"{gruppe.id} ({gruppe.behandlung}, Fragen {len(gruppe.fragen)})" for gruppe in catalog.fragengruppen)
           or "keine"),
        "Wörter: " + ", ".join(f"{name} {len(values)}" for name, values in catalog.woerter),
    ]
    if full:
        lines += ["", "Bezüge:"] + [f"   {bezug.von} → {bezug.nach}" for bezug in catalog.bezuege]
        lines += ["", "Marken:"] + [f"   {name}: {' | '.join(values)}" for name, values in marks]
        lines.append("")
        for gruppe in catalog.fragengruppen:
            lines.append(f"Fragengruppe {gruppe.id} ({gruppe.behandlung}): {gruppe.name}")
            lines += [f"   - {frage}" for frage in gruppe.fragen]
        lines += ["", "Wörter:"] + [f"   {name}: {', '.join(values)}" for name, values in catalog.woerter]
    return [_indent_continuation(line) for line in lines]


def _indent_continuation(line: str) -> str:
    """Ein mehrzeiliger Text bleibt in seiner Spalte: Folgezeilen so weit eingerueckt wie die erste plus zwei."""
    indent = " " * (len(line) - len(line.lstrip()) + 2)
    return line.replace("\n", "\n" + indent)


def _block_details(catalog: Katalog, block: Block) -> list[str]:
    lines = ["   Hilfsfragen:"]
    lines += [f"     {frage.id}: {frage.text}" for frage in block.hilfsfragen]
    lines.append("   Nicht tun:")
    lines += [f"     {item.id} ({item.art}): {item.text}" for item in block.nicht_tun]
    lines.append("   Facetten:")
    lines += [
        f"     {facette.id}: {facette.name}" + (f" (Fragen {', '.join(facette.fragen)})" if facette.fragen else "")
        for facette in block.facetten
    ]
    lines.append("   Lücken:")
    for luecke in block.luecken:
        detail = {
            BLOCK_EMPTY: "Block leer",
            FACET_MISSING: f"keine Karte mit {' oder '.join(luecke.facetten)}",
            NO_RELATION: f"Karte mit {' oder '.join(luecke.von_facetten)} ohne {luecke.fehlt_facette} mit Bezug darauf",
        }[luecke.regel]
        scope = ", ".join(luecke.gilt_fuer) if luecke.gilt_fuer is not None else "alle Gesprächsarten"
        lines.append(f"     {luecke.id}: {detail} ({scope})")
        lines += [f"       Folgefrage: {catalog.hilfsfrage(frage).text}" for frage in luecke.folgefragen]
        if luecke.hinweis:
            lines.append(f"       Hinweis: {luecke.hinweis}")
    return lines


def main(argv: list[str]) -> int:
    from local_agents.errors import wants_help  # erst hier: errors laedt pydantic_ai

    if wants_help(argv[1:], __doc__):
        return 0
    args = argv[1:]
    full = "--voll" in args
    paths = [arg for arg in args if arg != "--voll"]
    if len(paths) > 1 or any(arg.startswith("-") for arg in paths) or args.count("--voll") > 1:
        print(__doc__, file=sys.stderr)
        return 2
    try:
        catalog = load_catalog(paths[0] if paths else None)
    except (CatalogError, ProfileError) as exc:
        print(exc, file=sys.stderr)
        return 1
    print("\n".join(overview_lines(catalog, full)))
    return 0


if __name__ == "__main__":
    from local_agents.errors import guarded  # erst hier: errors laedt pydantic_ai

    sys.exit(guarded(main, sys.argv))
