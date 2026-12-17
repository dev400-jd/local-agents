# local-agents

Eigene Agenten mit [Pydantic AI](https://ai.pydantic.dev/) und einem lokalen
Ollama-Modell (`gpt-oss:20b`, 16K Kontext). Ollama-Einrichtung, Speichergrenzen
und Modellerfahrungen stehen im Schwesterprojekt `opencode-ollama-agents`
(`docs/setup-macos.md`, `docs/performance.md`). Einzelne Agenten können nach
ausdrücklicher Freigabe auch ein Modell außerhalb des Rechners nutzen, siehe
[Cloud-Modelle](#cloud-modelle-und-abos-freiwillig).

Was die Agenten heute können, wo ihre Grenzen liegen und woran als Nächstes
zu arbeiten ist, steht in [docs/stand-und-fahrplan.md](docs/stand-und-fahrplan.md).
Was die Messung der Agenten ergeben hat, steht in
[docs/messung-erkenntnisse.md](docs/messung-erkenntnisse.md).

| Baustein | Datei | Zweck |
|---|---|---|
| Mein Tag | `local_agents/__main__.py` | der Einstieg: `python -m local_agents` |
| Tagesansicht | `local_agents/day.py` | was heute ansteht, nur aus Code: Termine, Aufgaben, Entwürfe, Asana, Daily, Hinweise |
| Sitzung | `local_agents/session.py` | Mein Tag: Aufgabe für Aufgabe als Karte, Befehle und Fragen über einen schmalen Kanal |
| Oberfläche | `local_agents/tui.py` | Mein Tag im Vollbild (Textual): Verlauf mit Schrittzeilen und Karten, Panel „Heute“, Fußzeile, Befehlspalette |
| Kanal der Oberfläche | `local_agents/tui_channel.py` | lässt die Sitzung in einem eigenen Thread laufen und spricht mit der Oberfläche nur über Nachrichten |
| Datei-Agent | `local_agents/agent.py` | beantwortet Fragen zu Dateien eines Verzeichnisses |
| Kalender-Agent | `local_agents/calendar_agent.py` | fasst Termine aus dem macOS-Kalender zusammen |
| Terminquelle | `local_agents/calendar_events.py` | liest Termine über EventKit |
| Profil | `local_agents/profile.py` | gemeinsames Gedächtnis: Person, Arbeitsort, Arbeitskontexte |
| Feiertage | `local_agents/holidays.py` | gesetzliche Feiertage je Bundesland |
| Planung | `local_agents/planning.py` | Verschiebevorschläge für interne Termine |
| Asana-Agent | `local_agents/asana_agent.py` | zeigt, wo der Nutzer in Asana erwähnt wurde |
| Asana-Quelle | `local_agents/asana_source.py` | liest Erwähnungen über die Asana-API |
| Planungs-Agent | `local_agents/planner_agent.py` | leitet aus Terminen Aufgaben mit Fertig-bis-Datum ab |
| Agenten-Datenbank | `local_agents/store.py` | SQLite-Datei mit Terminen, Aufgaben und Läufen |
| SQLite-Verbindung | `local_agents/db.py` | öffnet alle Datenbanken im WAL-Modus, damit Dienst und Terminal gleichzeitig zugreifen |
| Frische | `local_agents/freshness.py` | wann Kalender, Asana, Index und Vorplanung zuletzt abgeglichen wurden, von wem, mit welchem Ergebnis |
| Aufgaben-Befehl | `local_agents/tasks.py` | Aufgaben ansehen und abhaken |
| Kalenderabgleich | `local_agents/sync.py` | bringt die Datenbank vor jedem Lesen auf den Stand des Kalenders |
| Hintergrunddienst (Kalenderwache) | `local_agents/watch.py` | hält Kalender und Asana-Spiegel ohne Modell aktuell, plant die Woche vor, meldet seinen Stand (`watch status`) |
| Auslöser | `local_agents/triggers.py` | Vorplanung der Woche im Dienst, je Kalenderwoche einmal; Neustarts der Wache |
| Messung | `local_agents/evals.py` | lässt Agenten gegen feste Fälle mit bekannter richtiger Antwort laufen |
| Messung je Agent | `local_agents/eval_suites.py` | Eingaben, Ausführung und Prüfer je Agent |
| Fälle festhalten | `local_agents/eval_capture.py` | legt echte Fälle aus dem Alltag für die Messung ab |
| Datumsangaben | `local_agents/dates.py` | erkennt „morgen", Wochentage und Daten in deutschem Freitext |
| Testhilfen | `local_agents/testing.py` | Antworten des geskripteten Modells für beide Ausgabearten |
| Kurzfassung | `local_agents/briefing.py` | Überblick über die offenen Aufgaben in wenigen Sätzen, zum Vorlesen |
| Sprachausgabe | `local_agents/voice.py` | liest Text mit dem lokalen Sprachmodell Piper vor |
| Spracheingabe | `local_agents/listen.py` | nimmt eine gesprochene Antwort auf und erkennt sie lokal mit Whisper; setzt auch Aufnahmedateien in Segmente mit Zeitmarken um (`transcribe_file`) |
| Klarheitstool | `local_agents/klarheit.py` | Stufe 1: aus der Aufnahme eines Kundengesprächs ein Transkript mit Zeitmarken, je Gespräch ein Lauf mit Einwilligung, Fristen und Löschen |
| Transkript | `local_agents/transcript.py` | Segmente mit Zeitmarken: WebVTT lesen, mögliche Erkennungsfehler markieren, als JSONL und Markdown ablegen |
| Methodik-Katalog | `local_agents/klarheit_catalog.py` | liest und prüft den Katalog des Klarheitstools (Blöcke, Hilfsfragen, Lücken) aus einer Datei außerhalb des Repos |
| Rückmeldung | `local_agents/feedback.py` | setzt die Antwort auf den Plan um: Aufgaben herausnehmen oder ergänzen |
| Status-Agent | `local_agents/status_agent.py` | kennt Datum und Uhrzeit, nennt die eine Aufgabe, die als Nächstes dran ist |
| Termin-Agent | `local_agents/meeting_agent.py` | erkennt die Art des Termins und welche Ergebnisse dir dafür helfen |
| Terminarten | `local_agents/meeting_types.py` | Katalog: Zweck und übliche Beiträge je Terminart, auch Scrum |
| Orchestrierung | `local_agents/orchestrator.py` | reicht die nächste Aufgabe von Agent zu Agent weiter |
| Nachrichten-Agent | `local_agents/message_agent.py` | schreibt den Entwurf der Nachricht zu einer Verschiebe-Aufgabe und legt ihn zur Freigabe vor |
| Textprüfungen | `local_agents/checks.py` | prüft Texte des Modells, etwa auf Zahlen, die nicht in der Eingabe stehen |
| User Stories | `local_agents/stories.py` | liest Features und Stories aus Markdown-Dateien, Wissensbasis für den Daily-Agenten |
| Scrum Master | `local_agents/scrum_master.py` | fragt nach Neuigkeiten zu User Stories und vermerkt sie, auf Wunsch für ein Daily |
| Telegram-Kanal | `local_agents/telegram_bot.py` | Bemerkungen an den Scrum Master vom Handy aus; freiwillig, verlässt den Rechner |
| Modellschicht | `local_agents/llm.py` | löst den Eintrag unter `[models]` auf: lokales Ollama, der eigene llama-server oder ein Modell außerhalb des Rechners |
| Modell je Agent wählen | `local_agents/model_choice.py` | liest die im lokalen Ollama installierten Modelle und das des llama-servers und ändert die betroffenen Zeilen unter `[models]` (für `/model`) |
| llama-server | `local_agents/llamacpp.py` | liest, welches Modell der eigene llama-server (llama.cpp) bietet und mit welchem Kontextfenster; nur auf diesem Rechner |
| Laufzeit der Modellaufrufe | `local_agents/runtime.py` | `run_model` statt `run_sync`: Abbruch je Befehl und Schrittmeldungen ohne Inhalte, für eine Oberfläche |
| Claude-Abo | `local_agents/claude_abo.py` | Claude über die eigene claude-CLI (`claude -p`), nur für den eigenen Gebrauch |
| ChatGPT-Abo | `local_agents/chatgpt_abo.py` | Anmeldung mit Sign in with ChatGPT, Ablage im Schlüsselbund |
| Fehlertexte | `local_agents/errors.py` | Hinweis mit Abhilfe statt Traceback, etwa wenn Ollama nicht läuft |
| Schlüsselbund | `local_agents/keychain.py` | liest Tokens und Schlüssel aus Umgebung oder macOS-Schlüsselbund und legt sie dort ab |

## Ablauf im Überblick

Die Bausteine greifen so ineinander. Ohne eigenes Zutun läuft alles auf dem
Rechner, auch Modell, Stimme und Spracherkennung. Inhalte verlassen ihn nur auf
ausdrücklichen Wunsch: über den [Telegram-Kanal](#telegram-freiwillig) des
Scrum Masters, über [Cloud-Modelle](#cloud-modelle-und-abos-freiwillig), die du je Agent freigibst,
und über [Asana steuern](#asana-steuern) (`/asana`, `asana_actions`), das nach deinem `j`
in Asana schreibt, auch Beschreibungen aus deinen Dokumenten und Links auf
SharePoint-Dateien:

1. **Planen** (`planner_agent`): liest die Termine der anstehenden Woche und
   legt Aufgaben in der Agenten-Datenbank an, je Termin eine Vorbereitung und
   für interne Termine, die dem Kundenprojekt weichen sollten, eine Nachricht
   an den Organisator mit einigen Tagen Vorlauf.
2. **Kurzfassung:** Der ganze Plan steht im Terminal; ein Überblick in wenigen
   Sätzen wird vorgelesen und endet mit „Passt das so für dich?".
3. **Absegnen:** Du antwortest gesprochen (oder getippt mit `--stumm`). Ein Ja
   lässt den Plan stehen, sonst nimmt der Agent Aufgaben heraus oder ergänzt
   welche. Danach gilt der Plan als abgesegnet.
4. **Abarbeiten** (`orchestrator`): Der Status-Agent nennt zu Datum und
   Uhrzeit die eine Aufgabe, die als Nächstes dran ist, und übergibt sie je
   nach Art weiter. Bei einer Vorbereitung erkennt der Termin-Agent die Art
   des Termins und nennt die Ergebnisse, die dir in deiner Rolle dafür helfen;
   Agenten, die diese Ergebnisse erarbeiten, gibt es noch nicht. Bei einer
   Verschiebe-Aufgabe schreibt der Nachrichten-Agent den Entwurf der Nachricht.
5. **Freigeben** (`message_agent`): Du übernimmst den Entwurf, änderst ihn
   oder verwirfst ihn. Das ist der erste Schritt, in dem ein Agent eine
   Aufgabe erledigt.

Zwischen Planen und Abarbeiten ändert sich der Kalender. Deshalb gleicht der
Code die Datenbank vor jedem Lesen der Aufgaben mit dem Kalender ab, siehe
[Kalenderabgleich](#kalenderabgleich).

```bash
.venv/bin/python -m local_agents                 # Mein Tag: alle Schritte in einer Sitzung
.venv/bin/python -m local_agents.planner_agent   # oder einzeln: Schritte 1 bis 3
.venv/bin/python -m local_agents.orchestrator    # Schritt 4
.venv/bin/python -m local_agents.message_agent   # Schritt 5
.venv/bin/python -m local_agents.tasks           # der ganze Plan
```

## Mein Tag: der Einstieg

Vorher einmal: [Einrichtung](#einrichtung) mit den Extras `calendar` und `ui`.

```bash
.venv/bin/python -m local_agents            # Mein Tag im Vollbild: Tagesansicht, dann Aufgabe für Aufgabe
.venv/bin/python -m local_agents --einfach  # dieselbe Sitzung als einfache Eingabe, ohne Vollbild
.venv/bin/python -m local_agents heute      # nur die Tagesansicht, ohne Modell und ohne Rückfrage
```

„Mein Tag“ verbindet die Schritte oben zu einer Sitzung im Terminal
(`local_agents/session.py`). Im Vollbild ([Vollbild-Oberfläche](#vollbild-oberfläche))
und in der einfachen Eingabe ist es dieselbe Sitzung mit denselben Befehlen und
Karten. Sie beginnt mit der Tagesansicht:

```text
Mein Tag · Mo 30.11.2026, 08:00 Uhr
Kalender <1 Min · Asana 14 Min · Index 2 Tage · Plan wartet auf Freigabe
Modell: gpt-oss:20b lokal
! Plan 30.11.–06.12. wartet auf Freigabe, 4 Aufgaben (/plan)

Termine heute
  09:00–09:15 Daily [Kunde ACME]
  10:00–10:30 Jour fixe [Intern]

Jetzt dran
  #1 Vorbereitung: Daily (Mo 30.11. 09:00) [Kunde ACME; überfällig; …]
  #2 Vorbereitung: Jour fixe (Mo 30.11. 10:00) [Intern; überfällig; …]
  #4 Nachricht an Muster, Erika: Steuerkreis intern (Mi 02.12. 14:00) verschieben, weil Kundentag Kunde ACME [Intern; heute fällig; …]
  #3 Vorbereitung: Steuerkreis intern (Mi 02.12. 14:00) [Intern; morgen fällig; …]
Enter: nächste Aufgabe · /plan · /hilfe · Frage eintippen (nur lesend) · /ende
```

Die Tagesansicht (`local_agents/day.py`) stellt der Code zusammen, ohne Modell:

- **Kopf:** Datum und Uhrzeit, eine Zeile zum Stand der Daten und eine zum
  Modell je Agent (lokal oder außerhalb; ein nicht freigegebenes steht als
  solches da, siehe [Cloud-Modelle](#cloud-modelle-und-abos-freiwillig)).
  Die Modellzeile nennt das Standardmodell und dahinter nur die Agenten, die
  davon abweichen; ist das Standardmodell für die meisten Agenten nicht
  freigegeben, steht „(nicht freigegeben)“ einmal dahinter. Sie liest nur
  Profil und Freigabe, keinen Schlüssel und keine Anmeldung: Die Ansicht
  fragt weder die claude-CLI noch den Schlüsselbund (das tut
  `python -m local_agents.llm`).
  Die Zeile zum Stand kommt aus der Frische je Quelle
  (`freshness.status_line`, siehe [Hintergrunddienst](#hintergrunddienst-kalenderwache)):
  Probleme zuerst, etwa „Dienst aus“, wenn der Hintergrunddienst seit drei
  Minuten keinen Herzschlag hat, oder „Kalender 1 Min (Dienst: zugang)“, wenn
  das Terminal den Kalender lesen kann, der Dienst aber nicht. Am Ende steht
  der Stand des Plans („Woche nicht geplant“, „Plan wartet auf Freigabe“), den
  der Hinweis darunter mit Zeitraum und Zahl der Aufgaben wiederholt.
- **Hinweise:** „Woche … nicht geplant“ oder „Plan … wartet auf Freigabe“
  (wie beim [Status-Agenten](#status-agent)).
- **Termine heute**, live aus dem Kalender und mit Kontext. Ist der Kalender
  nicht lesbar, steht dort der gespeicherte Stand mit dem Hinweis „gespeicherter
  Stand, nur Termine mit Aufgabe“: Die Datenbank kennt keine ganztägigen
  Einträge und keine Termine aus `plan_skip`.
- **Jetzt dran:** die offenen Aufgaben in der Reihenfolge des Status-Agenten,
  ohne dessen Satz; Aufgaben zu Terminen, die schon begonnen haben, fehlen.
- **Entwürfe warten auf Freigabe:** Nachrichten, die der Nachrichten-Agent
  geschrieben hat und deren Termin noch bevorsteht.
- **Asana, dir zugewiesen:** überfällig und heute fällig, aus dem
  [Asana-Spiegel](#asana-spiegel); ohne Spiegel entfällt der Abschnitt. Ist
  der Spiegel noch nie gelungen abgeglichen (etwa nach einem ersten Versuch
  ohne gültiges Token), steht dort statt einer Entwarnung der Aufruf zum
  Abgleich.
- **Für das Daily heute:** offene Bemerkungen des Scrum Masters für heute,
  wenn heute ein Daily im Kalender steht.

Vorher gleicht die Ansicht den Kalender selbst ab, wie Status-Agent und
Orchestrierung ([Kalenderabgleich](#kalenderabgleich)); sie verlässt sich also
nicht darauf, dass die Kalenderwache gerade Zugriff hat. Der Kalender wird dabei
einmal gelesen.

Danach:

- **Enter** auf leerer Zeile (oder `/weiter`) zeigt die nächste offene Aufgabe
  als Karte, in der Reihenfolge des Status-Agenten:
  - **Nachricht zum Verschieben:** Der [Nachrichten-Agent](#nachrichten-agent)
    schreibt den Entwurf (oder nimmt den gespeicherten), dann dieselbe Freigabe
    wie dort: Enter übernimmt (Zwischenablage, Aufgabe erledigt), `s` später
    (der Entwurf bleibt gespeichert), `n` verwirft, `a` lehnt die Aufgabe ab,
    anderer Text ist ein Änderungswunsch.
  - **Vorbereitung:** die Einordnung des [Termin-Agenten](#termin-agent-und-orchestrierung),
    dann `e` erledigt, `s` später, `a` ablehnen.
  - **Andere Aufgaben** (etwa selbst ergänzte): gleich `e`, `s` oder `a`.

  `s` heißt an jeder Karte „später“, auch beim Wochenplan; Enter überspringt
  nirgends. „Später“ gilt nur für diese Sitzung; in der Datenbank ändert sich
  nichts, nach einem neuen Start ist die Aufgabe wieder dabei. Ein Befehl wie
  `/ende` an einer Karte oder ein einzelner Buchstabe, der dort nichts
  bedeutet (etwa `e` an einem Entwurf), ist nie ein Änderungswunsch: Die Karte
  fragt noch einmal. Strg+C bricht sie ab (im Vollbild legt Esc sie beiseite).
- **Freier Text** ist eine Frage an den [Gesprächs-Agenten](#gesprächs-agent),
  auch eine Listenfrage zu Asana. Er liest nur; das Gespräch behält seinen
  Verlauf, solange die Sitzung läuft. Den Suchindex gleicht es beim ersten
  Mal ab. Ändern geht nur über `/asana`, das sagt eine Zeile über jeder Antwort.
- **Befehle:**

| Befehl | Was er tut | Modell |
|---|---|---|
| `/weiter` | nächste Aufgabe als Karte (wie Enter) | Entwurf oder Einordnung |
| `/heute` | Tagesansicht, gleicht vorher den Kalender ab | nie |
| `/plan` | Ist der Zeitraum, um den es gerade geht, ungeplant, plant ihn der Code (wie `planner_agent` ohne Frage); sonst zeigt er den Plan, der auf Freigabe wartet. Dann Kurzfassung und Rückfrage: Enter, `j` oder „passt“ segnet ab, `s` lässt den Plan warten | nur bei einer Änderung |
| `/aufgaben [alle]` | offene Aufgaben, mit `alle` auch erledigte; gleicht vorher den Kalender ab (höchstens alle 10 Minuten) | nie |
| `/erledigt N` | Aufgabe #N abhaken | nie |
| `/notizen [Text]` | offene Bemerkungen; mit Text eine neue, wie beim [Scrum Master](#scrum-master-agent). Der Text wird immer vermerkt, auch mit „entfernen“ darin; `/notizen entfernen N` nimmt nur Bemerkung #N zurück | nur mit Text |
| `/asana <Satz>` | eine Aktion in Asana wie [Asana steuern](#asana-steuern); auch `/asana rueckgaengig` und `/asana protokoll` (liest nur das lokale Protokoll, ohne Token) | Satz übersetzen |
| `/model [Agent Modell]` | ohne Angabe: welches Modell je Agent gilt, lokal oder außerhalb, und was hinausging (in der Vollbild-Oberfläche: die Auswahl, siehe unten; dort die Übersicht mit `/model übersicht`). `/model AGENT MODELL` wählt eines der lokalen Modelle (Ollama oder das des laufenden [llama-servers](#llama-server-llamacpp)), `/model AGENT standard` nimmt den eigenen Eintrag zurück, `/model liste` zeigt, was installiert ist. Ein Modell für `default` (auch `standard`) gilt danach für alle Agenten. Das frühere `/modell` geht weiter; siehe [Modell je Agent](#modell-je-agent) | nie |
| `/hilfe`, `/ende` | Übersicht; Sitzung beenden (auch Strg+D) | nie |

Was der Code dabei festhält:

- **Ein Modell fragt die Sitzung nur auf einen Tastendruck** (Enter auf einer
  Karte, `/plan` mit Änderung, `/notizen` mit Text, `/asana`, eine Frage). Die
  Tagesansicht und alle anderen Befehle laufen ohne Modell. Den Hinweis auf
  ein Modell außerhalb des Rechners zeigt die Sitzung selbst an, auch für
  Beschreibungen über `/asana`. Hinweise der Agenten nennen die Befehle der
  Sitzung (etwa „Zurücknehmen: /asana rueckgaengig“) statt der Einzelaufrufe.
- **Was andere sehen, nur nach `j`:** `/asana` führt nur nach einem getippten
  `j` aus, Enter und `n` brechen ab. Bei Anhängen gilt als Auswahl nur „alle“
  oder Nummern wie `1,3`, danach noch einmal `j`: Ein eingeübtes `a` (bei
  Nachrichten „ablehnen“) hängt so nie alle Dateien an.
- **Keine Freigabe ohne Terminal:** `python -m local_agents` ohne Terminal
  zeigt nur die Tagesansicht. Wird die Sitzung direkt mit umgeleiteter Ein-
  oder Ausgabe gestartet (etwa `… | python -m local_agents.session`), lehnt sie
  jede Freigabe ab („Nicht ausgeführt: Ohne Terminal gibt es keine
  Freigabe.“): Ein `j` aus der Pipe führt in Asana nichts aus, ein Enter
  übernimmt keinen Entwurf.
- **Vorgetippte Tasten zählen nicht:** Vor jeder Freigabe verwirft die Sitzung,
  was getippt wurde, während etwa das Modell noch schrieb; ein zweites Enter
  übernimmt also keinen Entwurf, den du noch nicht gesehen hast. Im Vollbild
  sorgen Tastenschutz und Fokus dafür (siehe unten).
- **Fremder Text ohne Steuerzeichen:** Was auf den Schirm kommt (Termintitel,
  Asana, Antworten des Modells), erscheint ohne Escape-Folgen.
- **Fehler beenden die Sitzung nicht:** Läuft Ollama nicht, fehlt eine
  Freigabe oder ist der Kalender nicht lesbar, steht ein Hinweis samt Abhilfe
  da, und der nächste Befehl geht. Scheitert das Modell an einer Karte, legt
  die Sitzung sie zurück wie „später“; das nächste Enter zeigt die nächste
  Aufgabe. Einen gespeicherten Entwurf oder eine gespeicherte Einordnung zeigt
  sie ohne Modell. Strg+C bricht den laufenden Befehl ab.
- Je Sitzung steht ein Lauf `einstieg` im Protokoll der Agenten-Datenbank.

### Vollbild-Oberfläche

`python -m local_agents` öffnet „Mein Tag“ im Vollbild (`local_agents/tui.py`,
gebaut mit [Textual](https://textual.textualize.io/)), wenn das Extra `ui`
installiert ist und Ein- und Ausgabe an einem Terminal hängen. Fehlt das Extra,
läuft dieselbe Sitzung als einfache Eingabe, mit dem Hinweis
`pip install -e '.[ui]'`; `--einfach` wählt sie ausdrücklich.

```text
 Mein Tag · Mo 30.11.2026, 08:00 Uhr                 ▕ Heute · Mo 30.11.
 Dienst aus · Kalender 2 Min · Asana 3 Min           ▕
 Modell: gpt-oss:20b lokal                           ▕ Termine
 …                                                   ▕ 09:00 Daily · Intern
 › Enter: nächste Aufgabe                            ▕ 14:00 Steuerkreis intern
                                                     ▕
 #2 Nachricht an Muster, Erika: Steuerkreis intern … ▕ Jetzt dran
 ● Nachricht · gpt-oss:20b lokal · 6,2 s             ▕ heute fällig
 ▌ Hallo Erika, …                                    ▕  #2 Nachricht an Muster, …
 ╭─ Freigabe ──────────────────────────────────────╮ ▕
 │ Entwurf freigeben? Ein Änderungswunsch: einfach │ ▕ Entwürfe warten (1)
 │ lostippen oder Tab.                             │ ▕  #2 Steuerkreis intern
 │  Übernehmen Enter/j   Später s   Verwerfen n  … │ ▕
 │ Taste, dann Enter · Tab: eigener Text · Esc: …  │ ▕ Asana
 ╰─────────────────────────────────────────────────╯ ▕ kein Spiegel
 ▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔
  An der Karte: Taste, dann Enter · Esc: beiseitelegen · ? Hilfe
 ▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁
 ● gpt-oss:20b lokal   Dienst aus · Kalender 2 Min         1 Entwurf wartet · Karte offen   ? Hilfe
```

- **Links der Verlauf:** was die Sitzung sagt, deine Eingaben (`›`), eine
  Zeile je Modelllauf und die Karten. Die Schrittzeile nennt nur Agent (kurz
  und deutsch, etwa „Nachricht“ oder „Asana-Aktion“; `/model` nennt dazu den
  Schlüssel), Modell, wo es läuft, Dauer, Zahl der Anfragen und Namen der
  Werkzeuge, nie Inhalte: `◐` läuft, `●` fertig, `✕` abgebrochen oder Fehler. Ein Fehler
  steht als Kasten „Problem“ mit Abhilfe da; die Sitzung geht weiter.
- **Rechts das Panel „Heute“:** Termine (vorbei: blass, gerade: `▸`), was
  jetzt dran ist nach Dringlichkeit, wartende Entwürfe, Asana und „N später“.
  Es steht ab 100 Spalten von selbst da; Strg+T schaltet es ein oder aus.
- **Unten die Eingabe und die Fußzeile:** links das Modell (grün lokal; in
  Warnfarbe mit ☁, wenn ein Agent außerhalb des Rechners läuft, und während
  eines Laufs dessen Agent und Modell), in der Mitte der Stand der Daten (alle
  30 Sekunden und nach jedem Befehl, über eine eigene, nur lesende Verbindung
  zur Datenbank), rechts was offen ist, ganz rechts `? Hilfe`. Wird es eng
  (etwa 80 Spalten), steht das Modell kurz da (ohne „Inhalte verlassen den
  Rechner“; ☁ und Warnfarbe bleiben), Offenes endet mit „…“, und der Stand der
  Daten weicht zuerst; `? Hilfe` wird nie gekürzt.
- **Modell je Agent wählen:** `/model` (oder Strg+P, „/model“) öffnet die
  Seite „Modell je Agent“ im ganzen Fenster. Oben steht je Agent, welches
  Modell gilt und woher (eigener Eintrag, Standard, „wie planner“; ☁ für ein
  Modell außerhalb). ↑ ↓ und Enter wählen den Agenten, danach eines der
  Modelle, die im lokalen Ollama installiert sind, und das des laufenden llama-servers, mit Größe, Quantisierung,
  Platz und festem Kontextfenster; ● markiert das, das jetzt gilt, und es ist
  vorgewählt: Enter allein ändert nichts. Oben steht „Standard, kein eigener
  Eintrag“; ist der eigene Eintrag nicht lokal installiert oder läuft er
  außerhalb, steht darüber „bleibt: …“. Enter übernimmt: Die Wahl erscheint im
  Verlauf wie getippt (`› /model status gemma4:26b`), die Sitzung schreibt sie
  ins Profil, und die Seite bleibt offen. Unten steht, was gespeichert wurde
  (passt es nicht ganz, sein Anfang und „… mehr im Verlauf“), die Liste zeigt
  den neuen Stand, und der nächste Agent ist dran. Esc geht von den Modellen
  zurück zu den Agenten und schließt von dort. Ein Modell für **Standard**
  gilt für alle Agenten: Ihre eigenen Einträge entfallen dabei (welche, steht
  vorher oben und danach unten). Haben Agenten eigene Einträge, ist beim
  Standard „bleibt“ vorgewählt; erst ein gewähltes Modell gilt für alle.
  Maßgeblich ist die Profildatei, wie sie gerade ist, auch was du seit dem
  Start von Hand geändert hast. Die Fußzeile nennt das Standardmodell und wie
  viele Agenten außerhalb laufen. Die Seite öffnet nur, wenn gerade nichts
  läuft; während der Arbeit sagt ein Hinweis, dass sie danach geht, und über
  der offenen Seite startet Strg+P keine Befehle. Ist Ollama nicht erreichbar
  und bietet auch kein llama-server ein Modell, zeigt sie nur den Grund (Esc schließt; die Übersicht geht ohne Ollama mit
  `/model übersicht`). In kleinen Fenstern weicht zuerst der erklärende Kopf,
  damit Liste und Stand ganz zu sehen sind. Mehr unter [Modell je
  Agent](#modell-je-agent).

| Taste | Wirkung |
|---|---|
| Enter | senden; auf leerer Zeile die nächste Aufgabe als Karte |
| Esc | bricht einen laufenden Modellaufruf ab · leert die Eingabe · an einer Karte: legt sie beiseite (bei Asana: nicht ausführen); steht der Fokus bei offener Karte in der Eingabe, wechselt Esc erst zur Karte |
| Strg+C | wie Esc, solange nichts mit der Maus markiert ist (sonst kopiert es) |
| ↑ / ↓ | frühere Eingaben dieser Sitzung (nur im Speicher, nie in einer Datei) |
| Tab | Befehl vervollständigen (`/pl` → `/plan`); an einer Karte eigener Text |
| Bild ↑ / Bild ↓ | im Verlauf blättern |
| Strg+P | Befehle suchen, deutsch |
| Strg+T | Panel „Heute“ ein/aus |
| `?` | Hilfe (auf leerer Zeile; auch `/hilfe`); an einer Karte stehen deren Tasten oben; Esc, `q` oder `?` schließt |
| Strg+D auf leerer Zeile, `/ende`, Strg+Q | beenden |

Was die Oberfläche dabei festhält:

- **An Karten zählen nur Tasten, Asana nur mit `j`:** Eine Karte liest, was
  du tippst, wie das Terminal eine Zeile. Eine Taste wählt vor (die Option ist
  hervorgehoben), erst Enter entscheidet; Enter allein nimmt die Vorgabe der
  Karte (beim Entwurf „übernehmen“, beim Plan „passt“, bei Asana nichts).
  Asana führt nur ein getipptes `j` und Enter aus; ein `j` mitten in einem
  Satz, die Leertaste, ein Mausklick oder ← und → entscheiden dort nichts.
  Sonst wechseln ← und → die Wahl, „Ja“ an einer Asana-Karte wählen sie nie vor.
  Wo die Karte eigenen Text nimmt (Änderungswunsch, Plan, Anhänge), wird
  Getipptes, das zu keiner Option passt, zum Text in der Eingabe; Tab tut
  dasselbe. Esc legt die Karte beiseite und entscheidet nichts: Der Entwurf
  bleibt gespeichert, der Plan wartet, Asana bleibt unverändert (die Karte
  sagt dort „Esc: nicht ausführen“). Was Esc gerade tut, steht im Fuß der
  Karte und in der leeren Eingabe darunter: Hat die Karte den Fokus, legt es
  sie beiseite; steht der Fokus in der Eingabe, wechselt Esc erst zur Karte.
- **Tastenschutz:** Eine Karte nimmt Tasten erst 0,3 Sekunden, nachdem sie den
  Fokus bekommen hat; jede frühere Taste verlängert die Sperre. Den Fokus nimmt
  sie sich nur, wenn die Eingabe leer ist, gerade niemand tippt und weder Hilfe
  noch Befehlspalette offen ist. Nach dem Schließen von Hilfe oder Palette gilt
  die Sperre neu: Das erste Enter danach entscheidet keine Karte, die unter der
  Hilfe kam oder die man gerade nicht sah. Wer beim
  Erscheinen der Karte schreibt, schreibt in der Eingabe weiter; Tab oder Esc
  wechselt zur Karte, das Angefangene liegt so lange beiseite und steht danach
  wieder in der Eingabe.
- **Eingaben während der Arbeit:** Eine Zeile, die du abschickst, während ein
  Befehl läuft, wird eingereiht (`⧗ wartet`) und geht ab, sobald die Sitzung
  bereit ist. Kommt vorher eine Karte, geht sie nie an die Karte und auch
  danach nicht von selbst ab (↑ holt sie zurück); nach Esc steht sie wieder in
  der Eingabe. Enter auf leerer Zeile während der Arbeit holt keine Karte.
- **Esc bricht Modellaufrufe ab:** Die Antwort des Modells wird verworfen,
  gespeichert wird nichts, und weitere Modellaufrufe desselben Befehls starten
  nicht. Ollama und die OpenAI-API brechen sofort ab; beim Claude-Abo endet die
  laufende Anfrage erst von selbst, ihre Antwort wird verworfen. Fragte der
  Schritt gar kein Modell (Kalender, Asana, Suche), läuft er zu Ende, und die
  Zeile „Esc: Dieser Schritt fragt kein Modell“ sagt das; ein Modell fragt
  dieser Befehl danach nicht mehr.
- **Fremder Text bleibt Text:** Termintitel, Asana, Antworten und Ausgaben von
  Bibliotheken erscheinen ohne Steuerzeichen und werden nie als Markup gelesen.
  Auch Sternchen bleiben stehen: Ein Entwurf mit `**Agenda**:` steht so da, wie
  er in die Zwischenablage geht. Fett sind nur Überschriften, die der Code
  setzt (Wochenplan, Einordnung eines Termins; `session.Headed`).
- **Beenden:** Strg+Q schließt sofort; läuft noch ein Schritt, wartet das
  Programm bis zu 10 Sekunden und sagt das. Wird gerade nach einem `j` in Asana
  geschrieben, wartet es, bis Asana und Protokoll fertig sind.

Grenzen: Die Eingabe ist einzeilig (Strg+J tut nichts), Schritte lassen sich
nicht aufklappen, und der Verlauf geht mit dem Programm zu Ende (keine
Mitschrift in einer Datei, kein `--weiter`). Antworten kommen in einem Stück,
nicht Wort für Wort. Strg+C kopiert Markiertes über OSC 52, das Terminal.app
nicht kennt; Entwürfe legt „übernehmen“ weiter mit `pbcopy` in die
Zwischenablage. Freier Text geht immer an das Gespräch, eine Weiterleitung an
andere Agenten gibt es noch nicht. Den Tagesabschluss fragt die Sitzung nicht
von selbst ab.

## Einrichtung

```bash
python3 -m venv .venv
.venv/bin/pip install -e '.[calendar,ui]'
```

Das Extra `ui` bringt Textual für die [Vollbild-Oberfläche](#vollbild-oberfläche)
von „Mein Tag“; ohne es läuft „Mein Tag“ als einfache Eingabe.

Das Extra `calendar` bringt EventKit (nur macOS): „Mein Tag“, `/plan`, der
Planungs-Agent und der Hintergrunddienst lesen darüber den Kalender. Ohne es
zeigt die Tagesansicht nur den gespeicherten Stand mit dem Hinweis „EventKit
fehlt“. Danach den Kalender für das Terminal freigeben, siehe
[Kalender in den Systemeinstellungen freigeben](#kalender-in-den-systemeinstellungen-freigeben).

Der Befehl installiert auch die lokale Sprachausgabe (Piper), die Mikrofonaufnahme
(`sounddevice`) und die Spracherkennung (Whisper über `pywhispercpp`) für den
Planungs-Agenten ([Stimme anpassen](#stimme-anpassen),
[Gesprochene Antwort](#gesprochene-antwort)). Nach einem `git pull` mit neuen
Abhängigkeiten denselben Befehl noch einmal ausführen.

## Tests

Laufen ohne Ollama; ein geskriptetes Modell ersetzt das lokale Modell.

```bash
.venv/bin/python -m unittest discover -s tests -v
```

Ein Agent läuft immer über `runtime.run_model(agent, …)`, nie direkt über
`agent.run_sync(…)`; ein Test sucht danach. Ohne Oberfläche ist das genau
`run_sync`, mit ihr lässt sich der Lauf abbrechen und zeigt Schrittzeilen.
Ausnahme ist nur die Messung (`eval_suites.py`). Jeder Agent trägt als `name`
seinen Eintrag aus der Liste unter [Modell je Agent](#modell-je-agent).

## Agent ausführen

Ollama muss das Modell mit 16K Kontext laden, siehe
[Kontextfenster](#kontextfenster). Dann:

```bash
.venv/bin/python -m local_agents.agent "Was steht in der README.md?" .
```

Der alte Aufruf `python -m local_agents "Frage" [Verzeichnis]` geht noch eine
Version lang, mit einem Hinweis auf den neuen; ohne Argumente öffnet
`python -m local_agents` [Mein Tag](#mein-tag-der-einstieg).

Der Agent (`local_agents/agent.py`) hat ein Werkzeug, `read_file`. Es liest nur
Dateien innerhalb des angegebenen Verzeichnisses und kürzt Inhalte auf 8000
Zeichen, damit das Kontextbudget hält.

Anderes Modell: `LOCAL_AGENTS_MODEL=<name>` setzen. Alle Agenten sollten
dasselbe Modell nutzen und nacheinander laufen; zwei geladene Modelle passen
nicht in 24 GB.

Läuft Ollama nicht, antwortet das Modell nicht rechtzeitig, fehlt das Modell,
fehlt die Freigabe für ein Modell außerhalb des Rechners oder ist die
Datenbank länger als zehn Sekunden von einem anderen Prozess gesperrt (etwa
dem Hintergrunddienst), endet jeder Befehl `python -m local_agents.<modul>`
mit einem Hinweis samt Abhilfe statt mit einem Traceback (Code 1). Den
Traceback zeigt `LOCAL_AGENTS_DEBUG=1`.

`-h`, `--help`, `--hilfe` oder `hilfe` als erstes Argument zeigt bei jedem
Agenten, der eine freie Frage oder einen Satz nimmt (Datei-, Kalender-,
Status-, Planungs- und Asana-Agent, Asana-Abfragen, Asana steuern), nur den
Aufruf. Es geht nie als Frage an ein Modell, auch an keines außerhalb des
Rechners.

## Kalender-Agent

Fasst Termine aus dem macOS-Kalender zusammen, ohne Frage die kommende Woche:

```bash
.venv/bin/pip install -e '.[calendar]'
.venv/bin/python -m local_agents.calendar_agent
.venv/bin/python -m local_agents.calendar_agent "Was habe ich am Dienstag?"
```

Der Agent (`local_agents/calendar_agent.py`) hat ein Werkzeug, `list_events`,
für höchstens 31 Tage. Abgesagte Termine werden ausgelassen, die Terminliste
wird auf 6000 Zeichen gekürzt. Termine gehen nur an das Modell des Agenten,
lokal, außer du gibst für `kalender` ein Modell außerhalb frei.

Outlook selbst wird nicht angesprochen: Das neue Outlook gibt per AppleScript
keine Termine heraus. Der Agent liest stattdessen den macOS-Kalender, in den
das Exchange-Konto eingebunden wird.

### Kalender in den Systemeinstellungen freigeben

Zwei Dinge müssen einmalig eingerichtet sein: das Konto und die Freigabe.

**1. Exchange-Konto in macOS einbinden**

1. Systemeinstellungen → Internetaccounts → „Account hinzufügen …" →
   „Microsoft Exchange".
2. Name und dienstliche E-Mail-Adresse eingeben, „Anmelden" wählen und im
   Microsoft-Fenster wie gewohnt anmelden (inklusive MFA).
3. In der App-Auswahl nur „Kalender" aktivieren; Mail, Kontakte, Erinnerungen
   und Notizen braucht der Agent nicht.
4. Prüfen: In der App „Kalender" erscheint links das Exchange-Konto, und die
   Termine sind sichtbar. Die erste Synchronisierung kann einige Minuten dauern.

Ist das Konto schon vorhanden, genügt es, unter Internetaccounts → Konto den
Schalter „Kalender" einzuschalten. Lässt sich das Konto nicht hinzufügen,
sperrt vermutlich eine Richtlinie der IT den Zugriff.

**2. Dem Terminal den Kalenderzugriff erlauben**

Die Freigabe gilt für das Programm, aus dem der Agent gestartet wird (Terminal,
iTerm, VS Code …), nicht für Python.

1. Agent einmal starten. macOS fragt: „… möchte auf deinen Kalender zugreifen".
   „Vollzugriff erlauben" wählen.
2. Kam kein Dialog oder wurde er abgelehnt: Systemeinstellungen → Datenschutz &
   Sicherheit → Kalender, beim Terminal-Programm „Vollzugriff" einstellen
   („Nur Termine hinzufügen" reicht nicht, der Agent muss lesen).
3. Terminal-Programm beenden und neu starten, dann den Agenten erneut ausführen.

Das Terminal-Programm taucht in der Liste erst auf, nachdem der Agent einmal
gestartet wurde. Fehlt es trotzdem oder ist die Freigabe verklemmt, setzt
`tccutil reset Calendar` alle Kalenderfreigaben zurück; der nächste Lauf fragt
dann neu.

**Fehlerbilder**

- „Kein Zugriff auf den Kalender": Schritt 2 fehlt. Dahinter steht, was
  macOS meldet: „Die Freigabe ist verweigert", „Der Zugriff ist
  eingeschränkt" (Richtlinie) oder „Freigegeben ist nur „Termine
  hinzufügen“" (dann auf „Vollzugriff" umstellen). Lehnt macOS eine Anfrage
  ab, folgt der Grund als „macOS meldet: …".
- „Keine Termine im Zeitraum", obwohl Termine existieren: Schritt 1 fehlt oder
  die Synchronisierung läuft noch; in der App „Kalender" nachsehen.

## Asana-Agent

Zeigt alle Asana-Kommentare und -Beschreibungen, in denen der Nutzer erwähnt
wurde, ohne Frage für die letzten 14 Tage:

```bash
.venv/bin/python -m local_agents.asana_agent
.venv/bin/python -m local_agents.asana_agent "Wo wurde ich in den letzten 3 Tagen erwähnt?"
```

Das Modell fasst zusammen, wer was will. Darunter druckt der Code die
vollständige Liste mit Datum, Autor, Aufgabe, Textauszug und Link, höchstens
60 Tage zurück. Enthält Aufgaben- oder Projektname ein Stichwort aus dem
Profil, steht der Kontext dabei, z. B. `[Kunde ACME]`.

### Asana-Token einrichten

Der Agent braucht ein Personal Access Token. Es gilt für das eigene Konto und
gehört weder ins Repo noch ins Profil, sondern in den macOS-Schlüsselbund. Der
Agent liest nur; er schreibt nichts nach Asana.

**1. Token in Asana erstellen**

1. In Asana: Profilbild → „Einstellungen" → „Apps" → „Entwicklerkonsole", oder
   direkt <https://app.asana.com/0/my-apps>.
2. „Token erstellen" wählen und einen Namen vergeben, z. B. `local-agents`. Der
   Name dient nur der Übersicht in Asana; für den Agenten spielt er keine Rolle.
3. Das Token in die Zwischenablage kopieren. Asana zeigt es nur einmal.

**2. Token im Schlüsselbund ablegen (Terminal)**

1. Diesen Befehl ausführen:

   ```bash
   security add-generic-password -s local-agents-asana -a "$USER" -w
   ```

2. Bei `password data for new item:` das Token mit `Cmd+V` einfügen und `Enter`
   drücken. Die Eingabe bleibt unsichtbar, es erscheinen keine Zeichen.
3. Bei `retype password for new item:` das Token noch einmal einfügen und
   `Enter` drücken. Ohne Fehlermeldung ist es gespeichert.
4. Prüfen (zeigt nur die Länge, nicht das Token; eine Zahl um 50–70 heißt, das
   Token ist da):

   ```bash
   security find-generic-password -s local-agents-asana -w | wc -c
   ```

Entscheidend ist der Name des Eintrags, `local-agents-asana`: Daran findet der
Agent das Token.

**Alternative: App „Schlüsselbundverwaltung"**

1. Mit `Cmd+Leertaste` nach „Schlüsselbundverwaltung" suchen und öffnen.
2. Links den Schlüsselbund „Anmeldung" wählen, dann „Ablage" → „Neues
   Passwort …".
3. Name des Schlüsselbundobjekts: `local-agents-asana`, Accountname: der eigene
   macOS-Benutzername, Passwort: das Token. „Hinzufügen" klicken.
4. Beim ersten Start des Agenten fragt macOS, ob `security` auf den Eintrag
   zugreifen darf: Mac-Passwort eingeben und „Immer erlauben" wählen.

**Alternative: Umgebungsvariable**

`ASANA_ACCESS_TOKEN=<token>` hat Vorrang vor dem Schlüsselbund. Das ist für
einmalige Tests gedacht; das Token steht dann in der Shell-Historie.

**Fehlerbilder**

- „Kein Asana-Token gefunden": Der Eintrag fehlt oder heißt anders.
- „The specified item already exists in the keychain": Es gibt schon einen
  Eintrag. Mit `security delete-generic-password -s local-agents-asana`
  löschen und neu anlegen. So ersetzt man auch ein Token.
- „Asana lehnt das Token ab": Das Token ist falsch, abgeschnitten oder in Asana
  gelöscht worden. Eintrag löschen und mit einem gültigen Token neu anlegen.
- „Die Asana-Suche gibt es nur in bezahlten Plänen": siehe nächster Abschnitt.

### Wie die Erwähnungen gefunden werden

Asana hat keinen Filter „wo wurde ich erwähnt". Der Agent sucht deshalb alle
Aufgaben, denen der Nutzer folgt und die im Zeitraum geändert wurden, und prüft
je Aufgabe die Kommentare und die Beschreibung auf einen Erwähnungs-Link auf
das eigene Konto. Daraus folgen Grenzen:

- Die Suche gibt es nur in bezahlten Asana-Plänen; sonst meldet der Agent das.
- Gefunden wird nur, was in Aufgaben steht, denen der Nutzer folgt. In der
  Asana-Oberfläche wird man durch eine Erwähnung Mitbearbeiter und folgt damit;
  wer sich danach austrägt, sieht die Erwähnung hier nicht.
- Eine Erwähnung in der Beschreibung hat kein eigenes Datum. Sie zählt, wenn
  die Aufgabe im Zeitraum angelegt wurde.
- Erwähnungen in Projektbeschreibungen, Statusberichten und Nachrichten fehlen.
- Je Aufgabe ein Abruf, höchstens 500 Aufgaben je Arbeitsbereich.

Die Textauszüge gehen an das Modell des Agenten, sonst nirgendwohin; außerhalb
des Rechners nur, wenn du für `asana` ein Modell außerhalb freigibst.

## Planungs-Agent und Agenten-Datenbank

Im Einstieg: `/plan` ([Mein Tag](#mein-tag-der-einstieg)).

Der Planungs-Agent liest die Termine der Woche, die als Nächstes ansteht, und
legt je Termin eine Aufgabe „Vorbereitung" in der Agenten-Datenbank an, fertig
am Vortag des Termins: Das Daily am Montag, 16.11., ergibt eine Aufgabe, die am
Sonntag, 15.11., fertig sein muss.

Interne Termine, die laut den [Verschiebevorschlägen](#stresslevel-und-kundentag-verschiebevorschläge)
weichen sollten (Kundentag, interner Block bei Stress), bekommen zusätzlich
eine Aufgabe mit mehr Vorlauf, damit die Bitte rechtzeitig rausgeht. Ein Jour
fixe am Mittwoch, 18.11., ergibt bei drei Tagen Puffer eine Aufgabe für
Sonntag, 15.11.:

```text
Nachricht an Erika Muster: Jour fixe (Mi 18.11. 10:00) verschieben, weil Kundentag Kunde ACME
```

Der Name ist der Organisator aus der Einladung. Hast du selbst eingeladen,
heißt die Aufgabe „Selbst verschieben: …", bei großen Runden (mehr als 10
Eingeladene) „Absage an …". Liegt das Datum schon in der Vergangenheit, ist die
Aufgabe heute fällig. Trifft die Regel nicht mehr zu, verwirft der nächste Lauf
die offene Aufgabe.

```bash
.venv/bin/python -m local_agents.planner_agent
.venv/bin/python -m local_agents.planner_agent "Plane die Woche ab dem 23.11.2026"
```

Ohne Frage wählt der Code den Zeitraum, und zum Planen läuft kein Modell:

| Heute | Geplant wird |
|---|---|
| Freitag bis Sonntag | die nächste Woche, Montag bis Sonntag |
| Montag bis Donnerstag, die Woche ist noch nicht ganz geplant | der Rest der laufenden Woche ab heute |
| sonst | wie bisher die nächste Woche |

So holt ein Montag nach, was am Freitag liegen geblieben ist; Termine, die
schon begonnen haben, bekommen dabei keine Aufgabe mehr. Ohne Frage beginnt
die Ausgabe gleich mit der Aufgabenliste; einen Kommentar des Modells gibt es
dann nicht mehr. Mit einer Frage wählt das lokale Modell den Zeitraum und
kommentiert das Ergebnis in zwei, drei Sätzen.

Der Agent kann beliebig oft laufen. Ein weiterer Lauf legt nichts doppelt an,
sondern gleicht ab:

- neuer Termin → neue Aufgabe,
- umbenannter Termin → Aufgabe wird angepasst, Status und Ergebnis bleiben,
- abgesagter oder verschobener Termin → offene Aufgabe wird verworfen (ein
  verschobener Termin bekommt eine neue Aufgabe mit neuem Datum).

Keine Aufgabe bekommen ganztägige Einträge, Feiertage, Termine, die im Profil
ausgenommen sind, und Termine, die beim Planen schon begonnen haben. Doppelt
eingetragene Termine ergeben eine Aufgabe, jeder Termin einer Serie eine
eigene. Einstellungen im Profil:

```toml
[planning]
lead_days = 1               # Vorbereitung: Tage vor dem Termin; 1 = am Vortag, auch am Wochenende
move_lead_days = 3          # Nachricht zum Verschieben: Tage vor dem Termin
skip = ["Company Call"]     # Stichwörter im Titel: keine Aufgabe
```

### Gesprochene Kurzfassung

Der ganze Plan steht im Terminal. Danach liest der Agent einen Überblick in
wenigen Sätzen vor und schließt mit einer Rückfrage:

```text
Für heute sind zwei Nachrichten eingeplant, an Erika Muster und Max Beispiel,
damit die internen Termine am Mittwoch verschoben werden. Hinzu kommen drei
Vorbereitungen für die Termine am Montag. Morgen folgen drei weitere Aufgaben,
danach noch acht. Der vollste Tag ist Montag mit drei geplanten Terminen.
Passt das so für dich?
```

Die Sätze beschreiben, was eingeplant ist, nicht was du tun musst: Die Aufgaben
sollen später Agenten erledigen. Den Text baut der Code aus festen
Satzbausteinen (`local_agents/briefing.py`). Vom lokalen Modell geschrieben
hatte er Grammatikfehler und einmal eine erfundene Uhrzeit. Ein lokales
Sprachmodell (Piper) spricht ihn (`local_agents/voice.py`), und er steht zum
Mitlesen unter „Kurzfassung (wird vorgelesen)". Nichts davon verlässt den
Rechner.

```bash
.venv/bin/python -m local_agents.planner_agent --stumm   # Kurzfassung nur als Text, ohne Ton
```

### Rückmeldung auf den Plan

Nach der Rückfrage wartet der Agent auf deine Antwort. Mit Ton sprichst du sie
([Gesprochene Antwort](#gesprochene-antwort)), mit `--stumm` tippst du sie:

```text
Deine Antwort (Enter = passt so): die Nachricht an Erika raus, dazu bis Dienstag Folien bauen
- raus: #18 Nachricht an Erika Muster: Jour fixe (Mi 18.11. 10:00) verschieben, weil Kundentag Kunde ACME
- neu: #21 Folien bauen, fertig bis Di 17.11.2026
Alles klar, ich habe eine Aufgabe herausgenommen und eine Aufgabe ergänzt.
```

- Zustimmung („ja", „passt so", Enter) lässt den Plan, wie er ist. Das erkennt
  der Code, ohne das Modell zu fragen; sie braucht deshalb auch keine Freigabe
  für ein Modell außerhalb.
- Alles andere übersetzt das Modell der Rückmeldung (`rueckmeldung`, lokal,
  außer du gibst eines außerhalb frei) in Änderungen: welche Aufgaben raus
  sollen und welche dazukommen, mit Datum, wenn du eines nennst („bis
  Dienstag", „morgen"); ohne Datum ist die neue Aufgabe heute fällig.
- Das Fertig-bis-Datum rechnet der Code aus deinen Worten aus, nicht das
  Modell, weil es sich bei Wochentagen verrechnet. Erkannt werden „heute",
  „morgen", Wochentage, „20.11.", „am 20." und „bis zum 20.".
- Der Code führt nur aus, was zu einer vorhandenen Aufgabe passt, und nennt
  jede Änderung einzeln, damit ein Missverständnis auffällt. Was das Modell
  nicht zuordnen kann, steht unter „nicht verstanden" und ändert nichts.
- Eine Aufgabe wird nur herausgenommen, wenn deine Antwort sie erkennbar
  nennt: über ihre Nummer, ihren Tag, ein Wort aus dem Titel oder „alle".
  Rät das Modell bei einer unklaren Antwort, bleibt die Aufgabe stehen und
  der Agent fragt nach („Meinst du #6 …?").
- Herausgenommene Aufgaben bekommen den Status `abgelehnt`; der Planungs-Agent
  legt sie beim nächsten Lauf nicht wieder an. Das gilt für diesen einen
  Termin, nicht für die ganze Serie; dauerhaft ausnehmen geht mit `skip` im
  Profil. Zurücknehmen: `python -m local_agents.tasks offen 18`.
- Ergänzte Aufgaben haben die Art `manuell` und hängen an keinem Termin.

Läuft der Agent ohne Terminal (etwa später als geplanter Lauf), entfällt die
Rückfrage, und der Plan wartet auf Freigabe (siehe [Status-Agent](#status-agent)).

Ein Ja oder eine Änderung segnet nur den Plan ab, der gerade zu sehen war.
Wartet danach noch ein anderer, etwa der am Freitag vorgeplante, während du
am Montag schon die nächste Woche planst, sagt der Agent das zum Schluss:

```text
Der Plan für 30.11.–06.12.2026 wartet noch auf Freigabe. Absegnen mit: python -m local_agents.planner_agent absegnen
```

### Plan später absegnen

```bash
.venv/bin/python -m local_agents.planner_agent absegnen           # gespeicherten Plan zeigen, Kurzfassung, Rückfrage
.venv/bin/python -m local_agents.planner_agent absegnen --stumm   # ohne Ton
```

`absegnen` plant nicht neu. Es gleicht den Kalender ab, zeigt den
gespeicherten Plan, der auf Freigabe wartet, liest die Kurzfassung vor und
stellt dieselbe Rückfrage. Gedacht ist es für einen Plan, der ohne Rückfrage
entstanden ist, etwa im Hintergrund vorgeplant. Warten mehrere, kommt der
früheste zuerst; wartet keiner, zeigt es den Plan des laufenden Zeitraums
(freitags bis sonntags die nächste Woche, montags bis donnerstags den Rest
dieser Woche), auch wenn der schon abgesegnet ist. Ist der noch nicht ganz
geplant, sagt `absegnen` das und endet mit Exit-Code 1.

Andere Agenten nutzen dieselben Bausteine ohne Terminal, aus
`local_agents/planner_agent.py` und `local_agents/planning.py`:

- `week_to_plan(today, store)`: der Zeitraum aus den ersten beiden Zeilen der
  Tabelle oben, `None`, wenn er schon ganz geplant ist (die nächste Woche aus
  der Zeile „sonst“ wählt erst `default_range`).
- `plan_range(store, profile, start, end, now)`: plant ohne Modell, merkt die
  Tage als geplant und schreibt den Lauf `planner`. Abgesegnet ist der Plan
  damit noch nicht.
- `settle(store, profile, today, model, ask, out, spans=[(start, end)])`:
  Rückfrage und Freigabe über die Funktionen `ask` und `out`. Ein Ja braucht
  kein Modell. Nach jeder Antwort (Ja oder ausgewertete Änderung) schreibt es
  den Lauf `freigabe` für die Zeiträume `spans`, also die Pläne, die zu sehen
  waren; bei Abbruch der Eingabe oder einem Fehler des Modells nicht.
- `waiting_ranges(store, today)`: die Zeiträume, deren Plan noch nicht vorbei
  ist und auf Freigabe wartet, der früheste zuerst.

### Gesprochene Antwort

Nach der vorgelesenen Rückfrage hört der Agent zu:

```text
Ich höre zu … (Stille beendet die Aufnahme)
Verstanden: Die Nachricht an Erika raus, dazu bis Dienstag Folien bauen.
- raus: #18 Nachricht an Erika Muster: …
```

- Die Aufnahme beginnt sofort und endet nach etwa anderthalb Sekunden Stille
  im Anschluss an das Gesprochene, spätestens nach 45 Sekunden. Sagst du acht
  Sekunden lang nichts, bricht sie ab.
- Hört der Agent nichts oder scheitert die Spracheingabe, erscheint die
  Eingabezeile zum Tippen.
- Der erkannte Text steht unter „Verstanden:", bevor er ausgewertet wird.
- Beim ersten Mal fragt macOS nach dem Mikrofonzugriff für das Terminal
  (später: Systemeinstellungen → Datenschutz & Sicherheit → Mikrofon).
- Das Whisper-Modell wird beim ersten Gebrauch einmalig heruntergeladen, nach
  `~/.local/share/local-agents/whisper` (anderer Ordner:
  `LOCAL_AGENTS_WHISPER`). Der Ton verlässt den Rechner nicht. Den erkannten
  Text wertet das Modell der Rückmeldung aus, lokal, außer du gibst dafür ein
  Modell außerhalb frei.

```toml
[listen]
enabled = true             # false: Antwort immer tippen
model = "large-v3-turbo"   # Whisper-Modell
language = "de"
```

| `model` | Größe | Anmerkung |
|---|---|---|
| `large-v3-turbo` | ca. 1,6 GB | Standard, erkennt Namen und englische Fachwörter am besten |
| `medium` | ca. 1,5 GB | |
| `small` | ca. 470 MB | schneller, mehr Fehler bei Namen |
| `base`, `tiny` | 140 MB, 75 MB | nur zum Ausprobieren |

Nur die Spracheingabe testen (nimmt auf und zeigt den erkannten Text):

```bash
.venv/bin/python -m local_agents.listen
```

Was die Spracheingabe zusätzlich mitbringt:

| Zusatz | Wofür | Woher |
|---|---|---|
| `sounddevice` | Mikrofonaufnahme (bringt PortAudio mit) | Abhängigkeit, kommt mit `pip install -e .` |
| `pywhispercpp` | Spracherkennung mit Whisper (whisper.cpp) | Abhängigkeit, kommt mit `pip install -e .` |
| `numpy` | Lautstärke je Block messen, Aufnahme an Whisper übergeben | Abhängigkeit |
| Whisper-Modell | die eigentliche Erkennung | einmaliger Download beim ersten Gebrauch |
| Mikrofonfreigabe | macOS erlaubt dem Terminal die Aufnahme | Dialog beim ersten Gebrauch |

Wann die Aufnahme endet, entscheidet `Endpointer` in `local_agents/listen.py`
aus der Lautstärke: Die ersten 0,3 Sekunden messen das Grundrauschen; als
Sprache gilt, was dreimal so laut ist (mindestens ein fester Sockel) und zwei
Blöcke von je 0,1 Sekunden anhält. Bricht die Aufnahme bei dir zu früh ab oder
endet sie in lauter Umgebung nicht, sind das die Stellschrauben: `silence`,
`wait` und `limit` am `Endpointer` sowie `NOISE_FACTOR` und `MIN_THRESHOLD`.

Aufgaben, die du beim Ausprobieren herausgenommen hast, holst du so zurück:

```bash
.venv/bin/python -m local_agents.tasks alle        # herausgenommene tragen den Zusatz „abgelehnt"
.venv/bin/python -m local_agents.tasks offen 17    # wieder aufnehmen
```

### Stimme anpassen

Piper wird mit dem Repo installiert. Die Stimme selbst (eine Datei von 20 bis
110 MB) lädt der Agent beim ersten Vorlesen einmalig herunter, nach
`~/.local/share/local-agents/voices` (anderer Ordner: `LOCAL_AGENTS_VOICES`).
Eingestellt wird alles im Profil:

```toml
[voice]
enabled = true                  # false: nie vorlesen
model = "de_DE-thorsten-high"   # Piper-Stimme
speed = 1.0                     # Tempo von 0.5 bis 2; 1.2 = etwas schneller
speaker = 0                     # nur bei Stimmen mit mehreren Sprechern
voice = "Anna"                  # macOS-Ersatzstimme
```

Andere Stimme wählen: Namen bei `model` eintragen und ausprobieren. Der Befehl
spricht einen Testsatz (oder den angegebenen Text) mit den Einstellungen aus
dem Profil und lädt eine neue Stimme bei Bedarf herunter:

```bash
.venv/bin/python -m local_agents.voice
.venv/bin/python -m local_agents.voice "Guten Morgen, die Woche ist geplant."
```

Deutsche Stimmen im Piper-Katalog (Stand 2026-11-15), Hörproben unter
<https://rhasspy.github.io/piper-samples/>:

| `model` | Qualität |
|---|---|
| `de_DE-thorsten-high` | hoch (Standard) |
| `de_DE-thorsten-medium`, `de_DE-thorsten-low` | mittel, niedrig; schneller berechnet |
| `de_DE-thorsten_emotional-medium` | mittel, mehrere Sprechstile über `speaker` |
| `de_DE-kerstin-medium`, `de_DE-kerstin-low` | mittel, niedrig |
| `de_DE-mls-medium` | mittel, viele Sprecher über `speaker` |
| `de_DE-ramona-low`, `de_DE-karlsson-low`, `de_DE-pavoque-low` | niedrig |
| `de_DE-eva_k-x_low` | sehr niedrig |

Die aktuelle Liste aller Sprachen zeigt
`.venv/bin/python -m piper.download_voices`. Scheitert Piper oder steht
`model = ""` im Profil, spricht die macOS-Stimme aus `voice` (Auswahl:
`say -v '?' | grep de_DE`); sie klingt deutlich künstlicher.

Was in der Datenbank landet, entscheidet der Code. Ein Modell braucht der
Planungs-Agent nur für eine Frage und für eine Rückmeldung, die kein schlichtes
Ja ist. Auf eine Frage hin wählt das Modell den Zeitraum und kommentiert das
Ergebnis; ruft es das Werkzeug nicht auf, plant der Agent trotzdem den
Zeitraum, den der Code wählt.

### Aufgaben ansehen und abhaken

Im Einstieg: `/aufgaben`, `/erledigt N`.

```bash
.venv/bin/python -m local_agents.tasks               # offene Aufgaben
.venv/bin/python -m local_agents.tasks alle          # auch erledigte und verworfene
.venv/bin/python -m local_agents.tasks erledigt 12   # Aufgabe #12 abhaken
.venv/bin/python -m local_agents.tasks offen 12      # wieder öffnen
.venv/bin/python -m local_agents.tasks abgelehnt 12  # herausnehmen, wird nicht neu angelegt
```

### Kalenderabgleich

Der Planungs-Agent sieht den Kalender nur, wenn er läuft. Damit der
Status-Agent keine Aufgabe zu einem Termin nennt, der inzwischen verschoben
oder abgesagt wurde, gleicht `sync.py` die Datenbank mit dem Kalender ab, bevor
`status_agent`, `orchestrator`, `tasks` (beim Auflisten) und [Mein Tag](#mein-tag-der-einstieg) Aufgaben lesen. Der
Abgleich braucht kein Modell und dauert Sekundenbruchteile. Hat sich etwas
geändert, steht es vor der Ausgabe:

```text
Kalender abgeglichen: 1 Termin verschoben, 1 Aufgabe angepasst, 1 Aufgabe verworfen.
  verschoben: Review von Di 17.11. 10:00 auf Do 19.11. 14:00
```

Für Termine ab heute gilt:

- **Verschoben:** Die Aufgabe bleibt mit Status, Ablehnung und Einordnung des
  Termin-Agenten erhalten; Titel und Fertig-bis-Datum ziehen nach. Muss der
  Termin danach nicht mehr weichen, wird seine Aufgabe „Nachricht an
  <Organisator>" verworfen.
- **Abgesagt:** Offene Aufgaben werden verworfen, erledigte bleiben stehen.
- **Neu:** Der Termin bekommt Aufgaben wie beim Planen, aber nur an Tagen, die
  schon geplant wurden, und nur, wenn er noch nicht begonnen hat. Ungeplante
  Wochen bleiben dem Planungs-Agenten überlassen.

Dazu räumt der Abgleich auf, auch für frühere Tage: Hat ein Termin begonnen,
werden seine unerledigten Aufgaben verworfen, denn Vorbereitung oder Nachricht
kämen zu spät. Erledigte und abgelehnte Aufgaben bleiben stehen. Die Stufe
`hinfällig` des Status-Agenten greift damit nur noch, wenn der Abgleich
abgeschaltet oder der Kalender nicht lesbar ist.

Einen verschobenen Termin erkennt der Abgleich so wieder:

| Fall | Erkennungsmerkmal |
|---|---|
| Einzeltermin verschoben | gleiche Kalender-Kennung, genau ein alter und ein neuer Eintrag |
| einzelnes Vorkommen einer Serie verschoben | Der Kalender führt es als geändertes Vorkommen mit eigener Kennung; der ursprüngliche Beginn und der Titel stimmen mit dem verschwundenen Eintrag überein |
| ganze Serie verlegt | gleiche Kennung und im Zeitraum gleich viele alte wie neue Vorkommen |

Passt keiner der Fälle, gilt der alte Termin als entfallen und der neue als
neu. Das trifft zum Beispiel zu, wenn ein Vorkommen einer Serie verschoben und
zugleich umbenannt wurde. Der Abgleich sucht bis vier Wochen hinter dem letzten
bekannten Termin; weiter weg verschobene Termine gelten als entfallen.

Ist der Kalender nicht lesbar oder liefert er gar keine Termine (Konto gerade
nicht geladen), bleibt die Datenbank unverändert und eine Zeile weist darauf
hin. Von Hand: `.venv/bin/python -m local_agents.sync`. Abschalten: `sync =
false` unter `[planning]` im Profil; dann gleicht nur der Planungs-Agent ab.

Jeder Abgleich vor dem Lesen und jeder von Hand trägt seinen Stand in die
Tabelle `freshness` ein, auch wenn sich nichts geändert hat: ok, `zugang`
(keine Kalenderfreigabe), `fehler` (leerer Kalender) oder `aus` (`sync =
false`). Schreiber ist `terminal`, beim Hintergrunddienst `dienst`
([Frische je Quelle](#frische-je-quelle)).

### Hintergrunddienst (Kalenderwache)

Der Hintergrunddienst (`watch.py`, früher nur „Kalenderwache") hält deine
Daten aktuell, ohne dass du etwas aufrufst, und ganz ohne Sprachmodell. Er
schickt nichts an ein Modell, schreibt nichts nach Asana, verschickt keine
Nachrichten und ändert keinen Kalender; er bereitet nur lokal vor.

| Quelle | Takt | Was er tut |
|---|---|---|
| Kalender | sobald macOS eine Änderung meldet (nach fünf Sekunden Ruhe), beim Start, alle 30 Minuten und sofort nach dem Aufwachen | Kalenderabgleich wie im Terminal ([oben](#kalenderabgleich)) |
| Asana-Spiegel | alle `sync_minutes` (Standard 30), nach einem Netzfehler früher, nach dem Aufwachen 45 Sekunden später | [Asana-Spiegel](#asana-spiegel) abgleichen, nur lesend |
| Vorplanung | freitags ab 13:00, nachgeholt bis Montag 10:00; montags bis donnerstags, wenn die laufende Woche ungeplant ist | plant die Woche ohne Modell vor ([unten](#vorplanung-der-woche)) |
| Herzschlag | jede Minute, auch zwischen den Anfragen eines langen Asana-Abgleichs | Lebenszeichen mit PID in der [Frische](#frische-je-quelle) |

Jeder Versuch steht mit Ergebnis in der Tabelle `freshness`
([Frische je Quelle](#frische-je-quelle)); `watch status` liest sie
([Stand prüfen](#stand-prüfen-watch-status)).

```bash
.venv/bin/python -m local_agents.watch einrichten   # als Hintergrunddienst einrichten und starten
.venv/bin/python -m local_agents.watch status       # Stand je Quelle, launchd, Protokoll; Exit 0, 1 oder 2
.venv/bin/python -m local_agents.watch entfernen    # stoppen und entfernen
.venv/bin/python -m local_agents.watch              # im Vordergrund, zum Ausprobieren
```

**Einmal einrichten, auch nach diesem Update:** `.venv/bin/python -m
local_agents.watch einrichten`. Der laufende Dienst lädt neuen Code erst nach
einem Neustart; ohne `einrichten` fehlen ihm Herzschlag, Frische und
Vorplanung, und `watch status` meldet Exit 2 („kein Lebenszeichen") oder
„Dienst neu einrichten".

`einrichten` legt einen LaunchAgent an
(`~/Library/LaunchAgents/local-agents.watch.plist`). Er startet mit der
Anmeldung und wird nach einem Absturz neu gestartet. launchd ruft dazu
`python -m local_agents.watch dienst` auf; nur so aufgerufen beendet sich die
Wache zum Neustart, wenn der Kalenderzugriff verloren geht (unten). Das
Protokoll steht in `~/Library/Logs/local-agents/watch.log`.

Hat sich etwas geändert, zeigt die Wache eine macOS-Mitteilung nur mit
Zahlen, etwa `1 Termin verschoben, 1 Aufgabe angepasst.`, nie mit
Termintiteln: Mitteilungen stehen auch auf dem Sperrbildschirm. Welcher
Termin wohin verschoben wurde, steht nur im Protokoll auf diesem Rechner.
Einstellungen im Profil, sie gelten ohne Neustart:

```toml
[watch]
notify = true    # macOS-Mitteilung
speak = false    # zusätzlich vorlesen (Stimme aus [voice]), ebenfalls nur die Zahlen
```

Den [Asana-Spiegel](#asana-spiegel) hält die Wache beim Start und danach
alle 30 Minuten aktuell, sobald es den Spiegel gibt. Das steht nur im
Protokoll (`Asana: Abgleich: 2 neu, 1 geändert.`) und in der Frische, eine
Mitteilung gibt es dafür nicht. Einstellen im Profil, gilt ohne Neustart:

```toml
[asana]
sync_minutes = 30    # 0 = nur von Hand
```

Was dabei zu beachten ist:

- **Nach einem Update des Codes** einmal neu `einrichten`: Der laufende Dienst
  arbeitet sonst mit dem alten Stand weiter. Das gilt auch für die
  Änderungen vom 28.11. (Netzfehler, Kalenderzugriff, Ruhezustand): einmal
  `.venv/bin/python -m local_agents.watch einrichten`, dann gelten Code und
  Dienstbeschreibung. Ohne das läuft nach dem nächsten Anmelden zwar der
  neue Code, aber mit der alten Dienstbeschreibung ohne `dienst`: Dann
  startet die Wache bei verlorenem Kalenderzugriff nicht selbst neu, sondern
  schreibt nur ins Protokoll, dass ein Neustart hilft. Ob die installierte
  Dienstbeschreibung noch stimmt, sagt `watch status`.
- **Asana-Token im Hintergrund:** Der Dienst liest das Token aus dem
  Schlüsselbund. Ob macOS dabei einmal nachfragt, ist nicht erprobt; scheitert
  es, steht `Asana nicht abgeglichen: …` im Protokoll.
- **Netzfehler beenden die Wache nicht:** Bricht die Verbindung zu Asana ab
  (auch mitten in der Antwort), läuft die Zeit ab, scheitert TLS, kommt eine
  kaputte Antwort oder meldet Asana eine Störung (HTTP 5xx, Drosselung 429),
  steht eine Zeile `Asana nicht abgeglichen: …` im Protokoll, dieselbe
  Störung nur einmal. Der nächste Versuch kommt nach 5, dann 10, dann 20
  Minuten, nie später als nach `sync_minutes`; nach einem Erfolg gilt wieder
  `sync_minutes`. Ein abgelehntes Token (HTTP 401, 403) wartet gleich den
  vollen Abstand, denn hier musst du handeln. Bis zu dieser Änderung hat ein
  abgebrochener Abruf die ganze Wache beendet, auch den Kalenderteil.
- **Unerwartete Fehler** in einem Abgleich landen mit Traceback im Protokoll,
  dieselbe Meldung danach nur noch als eine Zeile. Die Wache läuft weiter.
  Von selbst beendet sie sich nur bei verlorenem Kalenderzugriff, und nur
  als Dienst (unten).
- **Asana auch ohne Kalender:** Ist der Kalenderabgleich abgeschaltet
  (`sync = false`) oder fehlt die Kalenderfreigabe beim Start, läuft die
  Wache trotzdem und hält den Asana-Spiegel aktuell. Den Kalender versucht
  sie dann alle 30 Minuten (eine Zeile im Protokoll je Versuch) und
  beobachtet ihn, sobald die Freigabe da ist.
- **Kalenderfreigabe:** Der Dienst läuft nicht im Terminal, deshalb braucht
  Python eine eigene Freigabe. macOS fragt beim ersten Start danach; zu sehen
  unter Systemeinstellungen → Datenschutz & Sicherheit → Kalender. Kann die
  Wache den Kalender nicht lesen, seit sie läuft (Freigabe fehlt, oder er
  liefert keine Termine, obwohl welche bekannt sind, etwa weil das Konto
  nach der Anmeldung noch nicht geladen ist), meldet sie das einmal je Start
  per Mitteilung, beim Start oder beim ersten Abgleich danach. Mit `notify =
  false` steht es nur im Protokoll. Ging der Kalender schon, heilt die
  Wache das selbst (unten).
- **Kalenderzugriff im Dauerbetrieb:** Vom 17. bis 27.11. hat die laufende
  Wache 106-mal „Kein Zugriff auf den Kalender" gemeldet, obwohl die Freigabe
  bestand; nach jedem Neustart ging es wieder. Die Ursache ist nicht
  bewiesen. Gefunden und behoben ist ein Speicherleck: Ein Python-Prozess
  ohne Cocoa-Oberfläche gibt Objective-C-Objekte, die „zur späteren
  Freigabe" vorgemerkt sind, nie frei, auch nicht, während die Wache auf
  Kalendermeldungen wartet (mit PyObjC 13 an Foundation-Objekten
  nachgeprüft, nicht an EventKit). So blieben von jedem Abruf die Termine
  samt Datums- und Suchobjekten bis zum Prozessende liegen, alle 30 Minuten
  und nach jeder Kalenderänderung ein weiterer Satz. Ob sie auch den
  `EKEventStore` festhielten, ist ungeprüft. Jetzt läuft jeder Zugriff in
  einem eigenen Autorelease-Pool. Außerdem fragt der Abruf macOS nicht mehr
  jedes Mal nach der Freigabe, sondern liest nur den Status; gefragt wird
  nur, solange noch nicht entschieden ist. Die 106 Meldungen kamen genau aus
  dieser Anfrage. Bleibt die Störung trotzdem, zeigt sie sich deshalb
  anders: als Fehler beim Lesen oder als leerer Kalender („Der Kalender
  liefert keine Termine"). Beides zählt die Wache wie eine fehlende
  Freigabe (nächster Punkt).
- **Verlorener Kalenderzugriff heilt sich selbst:** Weil die Ursache nicht
  bewiesen ist, sichert sich die Wache zusätzlich ab, nach dem, was im
  Protokoll jedes Mal geholfen hat, dem Neustart. Als Fehlschlag zählt jeder
  Fehler beim Lesen (fehlende Freigabe oder ein anderer Fehler von EventKit)
  und ein leerer Kalender, obwohl Termine bekannt sind:
  1. Scheitert ein Abruf, richtet sie die Beobachtung mit einem neuen
     `EKEventStore` ein, prüft die Freigabe dabei neu und liest ein zweites
     Mal.
  2. Scheitert auch das, versucht sie es nach 5 Minuten wieder, nicht erst
     nach 30. Im Protokoll steht dann `Kalender gestört, Fehlschlag 1 in
     Folge (Freigabe: Vollzugriff).` Der Freigabestatus zeigt, ob macOS den
     Zugriff wirklich entzogen hat oder ob der Zugriff trotz Freigabe
     gestört ist.
  3. Lieferte der Kalender in diesem Prozess schon und scheitert er 3-mal über
     mindestens 10 Minuten, beendet sich die Wache mit Exit-Code 75. launchd
     startet sie neu, weil der Dienst nur nach einem Ende mit 0 aus bleibt
     (`KeepAlive` mit `SuccessfulExit = false`).
  4. Eine Mitteilung gibt es beim ersten Neustart in 6 Stunden: Sie sagt,
     was zu tun ist, falls es wiederkommt (Freigabe für Python prüfen, neu
     `einrichten`). Weitere Neustarts im selben Zeitraum stehen nur im
     Protokoll.
  5. Höchstens 3 solche Neustarts in 6 Stunden, gemerkt in der Tabelle
     `triggers` der Agenten-Datenbank (Auslöser `neustart`). Die frühere
     Datei `wache-neustarts.json` liest die Wache nicht mehr; sie kann weg.
     Danach läuft die Wache ohne Kalender weiter (Asana ja) und versucht ihn
     alle 30 Minuten. Weil Neustarts dann nicht mehr helfen und du handeln
     musst, kommt dazu eine zweite Mitteilung: Freigabe prüfen, neu
     `einrichten`.

  Mit `notify = false` stehen beide Mitteilungen nur im Protokoll. Im
  Vordergrund (`python -m local_agents.watch` ohne `dienst`) startet niemand
  die Wache neu. Dort beendet sie sich deshalb nicht, schreibt einmal
  `Kalenderzugriff verloren: … Neu starten hilft: …`, gleicht Asana weiter
  ab, versucht den Kalender alle 30 Minuten und verbraucht keine Neustarts
  des Dienstes.

  Eine Dauerschleife kann so nicht entstehen: Fehlt die Freigabe von Anfang
  an, hilft ein Neustart nicht, und die Wache startet nicht neu (Punkt 3
  verlangt einen Erfolg im selben Prozess). Ein Neustart setzt also
  mindestens 10 Minuten Laufzeit voraus; dazu kommt die Grenze aus Punkt 5.
  `ThrottleInterval` 60 in der Dienstbeschreibung heißt, dass launchd den
  Dienst höchstens einmal pro Minute startet. Nach 10 Minuten Laufzeit
  greift das nicht, der Neustart folgt sofort. Es schützt aber vor schnellen
  Abstürzen, etwa bei einem Fehler gleich beim Start.
- **Ruhezustand:** Die 30 Minuten zählen nur Wachzeit, denn die Laufzeituhr
  (`time.monotonic`) steht auf macOS im Ruhezustand still. Die Wache erkennt
  das Aufwachen deshalb selbst: Springt die Uhrzeit gegenüber der Laufzeituhr
  um mehr als eine Minute vor, hat der Rechner geschlafen. Dann gleicht sie
  den Kalender sofort ab und Asana 45 Sekunden später, damit das Netz steht;
  im Protokoll steht `Aufgewacht nach 9 Std 40 Min.` Wer die Uhr von Hand um
  mehr als eine Minute vorstellt, löst dasselbe aus, also einen Abgleich mehr.
  Die Meldung von macOS zum Aufwachen (`NSWorkspaceDidWakeNotification`)
  nutzt die Wache nicht, weil ungeprüft ist, ob ein LaunchAgent sie bekommt.
- **Verzögerung:** Die Meldung kommt erst, wenn macOS die Änderung vom
  Exchange-Konto geholt hat, je nach Konto Sekunden bis Minuten.
- **Mitteilungen:** Sie laufen über `osascript`; sind Mitteilungen dafür in
  den Systemeinstellungen abgeschaltet, bleibt nur das Protokoll.
- **Gleichzeitige Zugriffe:** Schreibt gerade ein anderer Agent in die
  Datenbank, wartet die Wache bis zu zehn Sekunden (WAL-Modus, siehe
  [Die Datenbank](#die-datenbank)). Reicht das nicht, überspringt sie den
  Abgleich und holt ihn beim nächsten Anlass nach.
- **Nach einem Umzug des Repos** oder einer neuen `.venv` einmal neu
  `einrichten`, weil der Dienst den Pfad zu Python enthält.

#### Vorplanung der Woche

Damit die nächste Woche nicht ungeplant beginnt (dann legt der
Kalenderabgleich keine Aufgaben an), plant der Dienst sie selbst vor, ohne
Modell und nur in der lokalen Datenbank:

- **Wann:** ab Freitag 13:00 für die Woche ab dem nächsten Montag. Hat der
  Rechner da geschlafen, holt der Dienst es nach, bis Montag 10:00 (dann für
  die laufende Woche, ohne Termine, die schon begonnen haben). Montags bis
  donnerstags plant er außerdem den Rest der laufenden Woche, wenn sie
  ungeplant ist (wie `planner_agent` ohne Frage). Am Montag fällt beides
  zusammen: dieselbe Woche, ein Vermerk.
- **Was:** dasselbe wie `python -m local_agents.planner_agent` ohne Frage
  (`plan_range`), für den ausdrücklich berechneten Zeitraum. Die Tage gelten
  danach als geplant, auch vor dem Absegnen; der Plan wartet auf Freigabe
  („Plan wartet auf Freigabe" in der Fußzeile, im Status-Agenten und in
  „Mein Tag").
- **Einmal je Woche:** Vermerkt in der Tabelle `triggers` (`woche_planen`,
  Kalenderwoche wie `2026-W49`). Sind alle Tage schon geplant, etwa von Hand,
  plant er nicht.
- **Mitteilung nur mit Zahlen**, nie mit Termintiteln, und nur mit `notify =
  true` unter `[watch]`:

  ```text
  Wochenplan liegt bereit: 12 Aufgaben für 30.11.–06.12. · absegnen in Mein Tag (python -m local_agents) oder mit python -m local_agents.planner_agent absegnen
  ```

- **Absegnen bleibt bei dir:** in „Mein Tag" oder mit `.venv/bin/python -m
  local_agents.planner_agent absegnen`. Das plant nicht neu.
- **Kalender nicht lesbar:** kein Plan, `zugang` in der Frische (Quelle
  `plan`), neuer Versuch nach 15 Minuten. Liefert der Kalender für die Woche
  gar nichts und hat er im Dienst noch nie geliefert (Konto noch nicht
  geladen), wartet der Dienst ebenso, statt eine leere Woche als geplant zu
  merken. Ist danach nichts mehr vorzuplanen, etwa weil du die Woche von
  Hand geplant hast, räumt der Dienst den Fehlschlag auf („Woche 30.11.–06.12.
  schon geplant"); `watch status` verlangt dann nichts mehr. Mit `auto =
  false` steht `aus` in der Frische.

Einstellen im Profil, gilt ohne Neustart:

```toml
[planning]
auto = true          # false: Vorplanung aus
auto_at = "fr 13:00" # Wochentag (Dienstag bis Sonntag) und Uhrzeit
```

Ob geplant wird, hängt nur an Uhrzeit und geplanten Tagen; was in Terminen
steht, löst nichts aus.

#### Frische je Quelle

Wie aktuell Kalender, Asana-Spiegel und Suchindex sind, steht in der Tabelle
`freshness` der [Datenbank](#die-datenbank), eine Zeile je Quelle und
Schreiber. Schreiber ist `dienst` (der Hintergrunddienst) oder `terminal`
(ein Aufruf von Hand). Getrennt, damit ein Abgleich im Terminal nicht
verdeckt, dass der Dienst seit Tagen scheitert.

| Quelle | Wer trägt ein |
|---|---|
| `kalender` | die Wache bei jedem Abgleich als `dienst`; jeder Kalenderabgleich vor dem Lesen (`sync.refresh`: „Mein Tag“, Status-Agent, Orchestrierung, `tasks`, Planungs-Agent beim Absegnen) und `python -m local_agents.sync` als `terminal` |
| `asana` | die Wache bei jedem Abgleich des Spiegels als `dienst`; `python -m local_agents.asana_mirror` und der Abgleich nach einer Aktion über Asana steuern (`/asana`, `asana_actions`) als `terminal` |
| `index` | jeder Abgleich des Suchindex (`search`, Gesprächs-Agent, Asana steuern) als `terminal`, nur zur Information: Den Index pflegt der Dienst noch nicht |
| `plan` | die Vorplanung im Dienst als `dienst` |
| `dienst` | Herzschlag der Wache, jede Minute, mit PID (und „im Vordergrund", wenn sie nicht unter launchd läuft) |

Eingetragen wird jeder Versuch: ein Erfolg mit Zeitpunkt und einer Kurzangabe
nur aus Zahlen (`1 Termin verschoben, 1 Aufgabe angepasst.`), ein Fehlschlag
mit Art und Text. Ist noch nichts geplant, fragt der Abgleich den Kalender
gar nicht; dann steht `nicht gelesen, noch nichts geplant` da, und der Dienst
prüft wenigstens die Kalenderfreigabe (ohne sie: `zugang`). Ebenso „Mein Tag“:
Die Ansicht liest die Termine von heute ohnehin und tut das dann als Prüfung,
so steht eine fehlende Freigabe auch ohne laufenden Dienst in der Fußzeile.
Die Arten:
`offline` (Netz oder Gegenstelle nicht erreichbar, ein späterer Versuch kann
gelingen), `zugang` (Freigabe oder Token fehlt, Asana lehnt das Token ab oder
verweigert den Zugriff, HTTP 401 und 403: du musst handeln), `wartet`
(Datenbank gerade belegt), `fehler` (alles andere, auch eine andere Antwort
von Asana wie HTTP 404; Handeln ist erst nötig, wenn die Quelle dadurch
veraltet) und `aus` (abgeschaltet). Ein Fehler beim Eintragen hält keinen
Abgleich auf.

Für eine Fußzeile fasst `freshness.status_line(store, now)` das in höchstens
80 Zeichen zusammen, Probleme zuerst:

```text
Asana 3 Std (offline) · Kalender 2 Min · Index 7 Tage · Plan wartet auf Freigabe
```

Das Alter ist das des jüngsten guten Stands, gleich wer abgeglichen hat; der
Zusatz in Klammern kommt vom jüngsten Versuch. Ein Abgleich im Terminal
verdeckt aber keinen gestörten Dienst: Fehlt dem laufenden Dienst der Zugang,
ist sein Abgleich gestört oder ist er seit über 6 Stunden offline, steht das
trotzdem als Problem da, etwa `Kalender 1 Min (Dienst: zugang)`. „Dienst aus"
steht vorn, wenn seit drei Minuten kein Herzschlag kam. `(veraltet)` heißt:
älter als 45 Minuten (Kalender) oder 2 Stunden (Asana). Am Ende steht der
Stand des Plans („Plan wartet auf Freigabe", „Woche nicht geplant"). Wird die
Zeile zu lang, fallen zuerst Quellen ohne Problem weg.

#### Stand prüfen: `watch status`

```text
$ .venv/bin/python -m local_agents.watch status
Hintergrunddienst: läuft unter launchd, PID 4711.
Dienstbeschreibung: aktuell.
Neustarts wegen Kalenderzugriff in den letzten 6 Std: keine (höchstens 3).
Lebenszeichen: vor <1 Min, PID 4711.
Kalender (Dienst): ok, Stand vor 8 Min – keine Änderungen
Asana (Dienst): kein Zugang, zuletzt ok vor 14 Min – Asana lehnt das Token ab (abgelaufen oder falsch). (HTTP 401 bei /users/me)
Index (Terminal): ok, Stand vor 9 Tagen – 3 neu, 0 geändert, 0 entfernt (nur zur Information)
Zu tun: Asana: Asana-Token prüfen und neu ablegen (README, Abschnitt „Asana-Token einrichten“).
Protokoll (~/Library/Logs/local-agents/watch.log):
  …
```

Je Quelle und Schreiber steht der Zustand, wann sie zuletzt ok war und was
schiefging; darunter „Zu tun" nur bei Handlungsbedarf. Dazu, was launchd
sagt, ob die installierte Dienstbeschreibung noch zu `agent_plist` passt
(sonst „Dienst neu einrichten: python -m local_agents.watch einrichten"), und
die Neustarts wegen verlorenen Kalenderzugriffs.

Bewertet werden Kalender, Asana und Vorplanung nur nach den Zeilen des
Dienstes. Ein Abgleich im Terminal verdeckt also keinen gestörten Dienst.
Index und Terminal-Zeilen stehen nur zur Information da.

| Exit | Bedeutung |
|---|---|
| 0 | alles ok; auch kurz offline (unter 6 Stunden) zählt dazu |
| 1 | Handlungsbedarf: Kalenderfreigabe oder Asana-Token fehlt, eine Quelle des Dienstes ist veraltet (Kalender über 45 Minuten, Asana über das Doppelte von `sync_minutes`, mindestens 2 Stunden) oder gestört, länger als 6 Stunden offline, Dienstbeschreibung veraltet |
| 2 | nicht eingerichtet, nicht geladen oder seit über 3 Minuten kein Lebenszeichen (Herzschlag) |

Asana mit `sync_minutes = 0` und die Vorplanung mit `auto = false` werden
nicht bewertet. Direkt nach dem Aufwachen kann für eine Minute Exit 2 stehen,
bis der Dienst wieder schlägt.

### Die Datenbank

Eine SQLite-Datei unter `~/.local/share/local-agents/agents.db`, außerhalb des
Repos, weil Termintitel und Kundennamen darin stehen. Anderer Pfad:
`LOCAL_AGENTS_DB=<datei>`. Sie entsteht beim ersten Lauf von selbst.

| Tabelle | Inhalt |
|---|---|
| `events` | Termine, wie der Planungs-Agent sie gesehen hat: Titel, Beginn, Ende, Kontext, Ort, Zahl der Eingeladenen, Name des Organisators |
| `planned_days` | Tage, die schon geplant wurden; nur dort legt der Kalenderabgleich Aufgaben für neue Termine an |
| `tasks` | Aufgaben: Art (`kind`), Titel, Kontext, Fertig-bis-Datum, Status, zuständiger Agent, Ergebnis, zugehöriger Termin |
| `briefs` | Einordnung des Termins hinter einer Aufgabe: Terminart, Begründung, Ergebnisse für den Nutzer, Rolle |
| `story_notes` | Bemerkungen zu User Stories: Story, Feature, Text, Daily-Datum, Status, Kanal, Wortlaut |
| `preferences` | Vorgaben des Nutzers für einzelne Agenten, aus seinen Korrekturen (bisher: Nachrichten-Agent) |
| `freshness` | Stand je Quelle (`kalender`, `asana`, `index`, `plan`, Herzschlag `dienst`) und Schreiber (`dienst` oder `terminal`): letzter Versuch, letzter Erfolg, Fehlerart (`offline`, `zugang`, `fehler`, `wartet`, `aus`), Fehlschläge in Folge, Kurzangabe nur mit Zahlen, Dauer. Siehe [Frische je Quelle](#frische-je-quelle) |
| `triggers` | Auslöser des Hintergrunddienstes, die schon gefeuert haben, je Name und Schlüssel einmal: `woche_planen` je Kalenderwoche (`2026-W49`), `neustart` je Zeitpunkt |
| `runs` | Protokoll: welcher Agent wann lief, mit Status und Kurzfassung. Einträge: `planner` (Planungslauf, je Zeitraum; die Kurzfassung beginnt mit dem Zeitraum, etwa `2026-11-30 bis 2026-12-06: 5 neu, …`), `rueckmeldung` (Antwort mit Änderungen ausgewertet), `freigabe` (Plan abgesegnet; die Kurzfassung beginnt mit den abgesegneten Zeiträumen), `termin` (Termin eingeordnet), `scrum_master` (Nachfrage-Runde), `abgleich` (Kalenderabgleich, nur wenn sich etwas geändert hat), `nachricht` (Entwurf geschrieben), `fragen` (Frage an den Gesprächs-Agenten, mit Modell), `einstieg` (eine Sitzung „Mein Tag“) |

Status einer Aufgabe: `offen`, `in_arbeit`, `erledigt`, `verworfen` (Termin
entfallen) und `abgelehnt` (von dir herausgenommen). Die
Spalten `agent` und `result` sind für Agenten gedacht, die Aufgaben später
selbst erledigen; bisher füllt sie niemand. Je Termin und Art gibt es höchstens
eine Aufgabe, daran erkennt der Planungs-Agent, was schon da ist.

Andere Agenten greifen über `local_agents/store.py` zu (`Store().tasks(...)`,
`set_status`, `start_run`). Nur lesen, etwa für eine Fußzeile in einem eigenen
Thread, geht mit `Store.reader()`: Diese Verbindung (`mode=ro`) legt nichts an
und schreibt nie; `freshness.read_status` öffnet sie dafür und schließt sie
gleich wieder. Direkt hineinsehen geht mit
`sqlite3 ~/.local/share/local-agents/agents.db "select * from tasks"`.

Alle Dateien des Projekts (`agents.db`, `asana.db`, `search.db`) öffnet
`local_agents/db.py` im WAL-Modus von SQLite. Hintergrunddienst und ein Agent
im Terminal greifen so gleichzeitig zu: Wer liest, sperrt keinen Schreiber,
und ein zweiter Schreiber wartet bis zu zehn Sekunden, statt mit „database is
locked" abzubrechen. Im Betrieb liegen deshalb neben jeder Datei
`<datei>-wal` und `<datei>-shm`. Zum Zurücksetzen erst den Dienst stoppen
(`.venv/bin/python -m local_agents.watch entfernen`), dann die Datei samt
`-wal` und `-shm` löschen. Bleiben die beiden liegen, kann SQLite sie auf die
neue Datei anwenden.

## Status-Agent

Im Einstieg: „Jetzt dran“ in der Tagesansicht, ohne den Satz des Modells; Enter führt Aufgabe für Aufgabe durch.

Der erste Baustein für das Abarbeiten des abgesegneten Plans. Er kennt nur
Datum, Uhrzeit und die offenen Aufgaben und nennt die eine Aufgabe, die jetzt
als Allernächstes dran ist, nicht den ganzen Plan:

```bash
.venv/bin/python -m local_agents.status_agent
```

```text
Als Nächstes steht die Vorbereitung für das Daily an, der Termin beginnt in 14 Stunden.

**Stand So 15.11.2026, 18:53 Uhr (Plan abgesegnet am 15.11. 18:45)**
Als Nächstes: #1 Vorbereitung: Daily (Mo 16.11. 09:00) [Kunde ACME; heute fällig; fertig bis So 15.11.; Termin in 14 Std 7 Min]
Danach noch 14 weitere Aufgaben: 4 heute fällig, 2 morgen fällig, 8 später fällig.
```

Welche Aufgabe das ist, rechnet der Code aus Fertig-bis-Datum und
Terminbeginn. Die Reihenfolge der Dringlichkeit:

| Stufe | Bedeutung |
|---|---|
| `überfällig` | Fertig-bis-Datum liegt vor heute |
| `heute fällig`, `morgen fällig` | heute bzw. morgen fällig |
| `später fällig` | alles danach |
| `hinfällig` | der zugehörige Termin hat schon begonnen; solche Aufgaben werden nie als Nächstes genannt |

Innerhalb einer Stufe kommt zuerst, was zum früheren Termin gehört. Mit der
Uhrzeit rückt die Antwort weiter: Hat ein Termin begonnen, ist seine
Vorbereitung hinfällig und die nächste Aufgabe dran. Das Modell formuliert nur
die ein, zwei Sätze darüber. Den ganzen Plan zeigt
`python -m local_agents.tasks`.

Als abgesegnet gilt der Plan, sobald du im Planungs-Agenten auf die Rückfrage
geantwortet hast (mit Ja oder mit Änderungen); der Zeitpunkt steht in der
Überschrift. Ohne Freigabe läuft der Status-Agent trotzdem und vermerkt „Plan
noch nicht abgesegnet".

Wartet ein Plan, der noch nicht vorbei ist, auf Freigabe, steht stattdessen
etwa „Plan 30.11.–06.12. wartet auf Freigabe, 12 Aufgaben" in der Überschrift.
Ein Plan wartet, wenn du nach seinem letzten Planungslauf nicht auf genau
diesen Plan geantwortet hast: Er entstand ohne Rückfrage, oder du hast nur den
Plan einer anderen Woche abgesegnet. Nachholen mit
`python -m local_agents.planner_agent absegnen`.

Ohne Modell liefert das `plan_state(store, today)` aus
`local_agents/status_agent.py`, als Hinweis für andere Ansichten:

| Stand | Bedeutung | `banner()` |
|---|---|---|
| `ungeplant` | Mindestens ein Tag der Woche ist ungeplant; dort legt der Kalenderabgleich keine Aufgaben an | `Woche 30.11.–06.12. nicht geplant` |
| `wartet` | ein Plan, der noch nicht vorbei ist, seit seinem letzten Planungslauf nicht abgesegnet, auch einer für die nächste Woche; bei mehreren der früheste | `Plan 30.11.–06.12. wartet auf Freigabe, 12 Aufgaben` |
| `ok` | sonst | leer |

Dazu kommen Zeitraum und Zahl der offenen Aufgaben zu Terminen des Zeitraums.
Ungeplant geht vor wartend: Fehlt die Planung für die anstehende Woche, nennt
der Hinweis das, auch wenn zugleich ein anderer Plan wartet.

Andere Agenten brauchen dafür kein Modell: `next_task(Store(), datetime.now())`
aus `local_agents/status_agent.py` liefert die dringendste offene Aufgabe mit
Stufe und Zeit bis zum Termin, `next_tasks(...)` alle in dieser Reihenfolge.

## Termin-Agent und Orchestrierung

Im Einstieg: Enter auf einer Vorbereitung zeigt die Einordnung, dann `e`, `s` oder `a`.

```bash
.venv/bin/python -m local_agents.orchestrator         # Status-Agent, dann Termin-Agent
.venv/bin/python -m local_agents.orchestrator --neu   # Termin neu einordnen lassen
```

Die Orchestrierung (`local_agents/orchestrator.py`) ist Code, kein Modell: Sie
lässt den Status-Agenten laufen und übergibt dessen nächste Aufgabe samt
Termin an den Agenten, der zur Art der Aufgabe passt. Bisher gibt es einen:
Vorbereitungsaufgaben gehen an den Termin-Agenten. Für andere Arten (etwa
„Nachricht an …") endet die Kette nach dem Status mit einem Hinweis.

```text
**Stand So 15.11.2026, 20:02 Uhr (Plan abgesegnet am 15.11. 18:45)**
Als Nächstes: #1 Vorbereitung: Plattform - Daily (Mo 16.11. 09:00) [Kunde ACME; heute fällig; …]

**Terminart: Daily / Stand-up, Scrum**
Woran erkannt: Der Titel enthält das Stichwort Daily und der Termin dient einer kurzen Abstimmung
Zweck: Das Team stimmt sich in etwa 15 Minuten ab: Fortschritt zum Sprintziel, …
Was man dort üblicherweise beiträgt:
- Was seit dem letzten Daily erreicht wurde
- Was bis zum nächsten Daily ansteht
- Hindernisse und offene Punkte, bei denen andere helfen oder entscheiden müssen

**Ergebnisse, die dir für diesen Termin helfen (als Solution Architect, Kunde ACME)**
- Liste der seit letztem Daily erledigten Architekturaufgaben im Projekt
- …
```

Der Termin-Agent arbeitet in zwei Teilen:

- **Terminart.** Das Modell ordnet den Termin einer Art aus dem Katalog zu
  (`local_agents/meeting_types.py`): Daily, Sprint Planning, Sprint Review,
  Retrospektive, Backlog Refinement, Jour fixe, Einzelgespräch, Workshop,
  Problemklärung, Statusbericht/Lenkungsausschuss, Kick-off, Präsentation,
  große Runde, Sonstiges. Anhaltspunkte sind Titel, Dauer, Zahl der
  Eingeladenen und Kontext. Zweck und übliche Beiträge der Art kommen
  unverändert aus dem Katalog. Neue Arten trägst du dort ein.
- **Ergebnisse für dich.** Aus deiner Rolle im Kontext des Termins leitet das
  Modell ein bis fünf Ergebnisse ab, die du vorbereitet haben solltest. Die
  Rolle steht im Profil je Kontext (`role = "Solution Architect"`); fehlt sie,
  gilt die allgemeine Rolle aus `[person]`.

Die Einordnung wird zur Aufgabe gespeichert (Tabelle `briefs`) und beim
nächsten Lauf wiederverwendet; sie ist der Auftrag für Agenten, die den Termin
später inhaltlich vorbereiten. Liefert das Modell nichts Brauchbares, gilt das
Stichwort im Titel oder „Sonstiges" mit den Beiträgen aus dem Katalog.

Grenzen: Die Ergebnisse formuliert das Modell, und es kennt nur Titel, Rolle
und Projektnamen, nicht den Inhalt des Projekts. Sie sind mal mehr, mal
weniger auf die Rolle bezogen und können Vermutetes enthalten. Mehrdeutige
Titel (nur der Projektname) ordnet es nach Dauer und Teilnehmerzahl ein, das
ist geraten. Der Termin-Agent läuft mit mittlerem Reasoning-Aufwand: Mit
niedrigem übernahm `gpt-oss:20b` die Katalog-Beiträge wörtlich oder erfand
Projektdetails.

## Nachrichten-Agent

Im Einstieg: Enter auf einer Verschiebe-Aufgabe, mit derselben Freigabe; dazu `s` für später.

Der erste Agent, der eine Aufgabe erledigt statt sie nur zu nennen. Für eine
Verschiebe-Aufgabe („Nachricht an <Organisator>: Termin verschieben")
schreibt er den Entwurf der Nachricht und legt ihn dir zur Freigabe vor.
Gesendet wird nichts: „Übernehmen" legt den Text in die Zwischenablage und
hakt die Aufgabe ab; das Abschicken in Teams oder Outlook bleibt bei dir.

```bash
.venv/bin/python -m local_agents.message_agent             # nächste offene Verschiebe-Aufgabe
.venv/bin/python -m local_agents.message_agent 18          # Aufgabe #18
.venv/bin/python -m local_agents.message_agent --neu 18    # neuen Entwurf schreiben
.venv/bin/python -m local_agents.message_agent vorgaben    # gemerkte Vorgaben zeigen
.venv/bin/python -m local_agents.message_agent vergiss 3   # Vorgabe 3 entfernen
```

```text
#18 Nachricht an Erika Muster: Jour fixe (Mi 18.11. 10:00) verschieben, weil Kundentag Kunde ACME

Hallo Erika,

ich muss den Termin „Jour fixe" am Mi 18.11. um 10:00 Uhr verschieben, da ich an
diesem Tag beim Kunden vor Ort bin. Bitte lass mich wissen, wann ein anderer Tag
passen würde.

Viele Grüße
Alex

Übernehmen (Enter), verwerfen (n), Aufgabe ablehnen (a) oder Änderungswunsch eintippen: kürzer, und ohne "muss"
```

Der Ablauf in vier Schritten:

1. **Ausführen:** Das Modell schreibt die Nachricht aus Angaben, die der Code
   zusammenstellt: Art der Nachricht, Empfänger, Termin, Grund, Absender,
   Anrede.
2. **Selbst prüfen:** Der Code prüft den Entwurf und schickt ihn bei Mängeln
   ans Modell zurück (bis zu dreimal). Geprüft wird: Titel und Datum des
   Termins genannt, keine Zahl, die nicht in den Angaben steht (also kein
   erfundener Ersatztermin), kein Platzhalter in Klammern, Anrede mit dem
   Vornamen, du oder Sie durchgehend, Grußformel am Schluss vor dem Namen,
   60 bis 700 Zeichen; bei einer Bitte an
   den Organisator außerdem, dass die Nachricht ihn wirklich bittet, statt zu
   behaupten, du würdest den Termin selbst verschieben. Gelingt es dem
   Modell nicht, gilt eine feste Vorlage; die Ausgabe weist darauf hin.
3. **Freigeben:** Enter übernimmt, `n` verwirft den Entwurf (die Aufgabe
   bleibt offen), `a` lehnt die Aufgabe ab. Alles andere gilt als
   Änderungswunsch in deinen Worten; der Agent schreibt den Entwurf damit neu.
4. **Lernen:** Nach dem Übernehmen fragt der Agent zu jedem Änderungswunsch,
   ob er ihn für künftige Nachrichten merken soll. Gemerkte Vorgaben stehen
   bei jedem neuen Entwurf im Auftrag an das Modell (die letzten fünf).

Drei Arten von Nachrichten, je nach Verschiebe-Aufgabe:

| Aufgabe beginnt mit | Nachricht |
|---|---|
| „Nachricht an …" | Bitte an den Organisator, den Termin auf einen anderen Tag zu legen |
| „Absage an …" (große Runde) | Absage; der Termin findet ohne dich statt |
| „Selbst verschieben: …" | Ankündigung an die Eingeladenen, dass du den Termin verschiebst |

Was der Code dem Modell abnimmt:

- **Der Grund:** Aus „Kundentag Kunde ACME" wird „Ich bin an diesem Tag beim
  Kunden vor Ort.", aus dem internen Block bei hohem Stresslevel „Ich bin im
  Kundenprojekt zurzeit stark eingebunden …". Kundenname und Stresslevel
  stehen nicht in den Angaben für das Modell.
- **Der Vorname:** aus dem Anzeigenamen des Organisators („Erika Muster" oder
  „Muster, Erika"); ist er unbekannt, grüßt die Nachricht ohne Namen.
- **Kein Ersatztermin:** Der Agent kennt deine freien Zeiten nicht. Er bittet
  um einen anderen Tag, schlägt aber keinen vor.

Der Entwurf steht in der Spalte `result` der Aufgabe, die solange den Status
`in_arbeit` hat; ein zweiter Aufruf zeigt denselben Entwurf wieder. Ohne
Terminal (etwa aus der Orchestrierung) wird der Entwurf nur geschrieben und
gezeigt, nicht abgefragt. Die Anrede steht im Profil:

```toml
[messages]
form = "du"    # oder "Sie"
```

Hat der Termin schon begonnen, schreibt der Agent keinen Entwurf mehr: Eine
Nachricht dazu käme zu spät. Der Befehl verwirft solche Verschiebe-Aufgaben
beim Start und nennt sie.

Grenzen: Der Agent sendet nichts und schlägt keinen Ersatztermin vor. Wird
der Termin nach dem Entwurf umbenannt oder verschoben, bleibt der alte Entwurf
gespeichert; `--neu` schreibt ihn neu. Eine gemerkte Vorgabe gilt für alle
Nachrichten, auch wenn sie nur für einen Empfänger gemeint war.

## Suche

Eine lokale Suche über das eigene Material, ohne Sprachmodell. Sie ist der Unterbau
für Agenten, die Inhalte brauchen: Der Code holt die passenden Einträge, das
Modell bekommt nur diese.

```bash
.venv/bin/python -m local_agents.search "Aufbewahrungsfrist Quarantäne"
.venv/bin/python -m local_agents.search -n 10 "Was ist mit QG-3?"   # mehr Treffer (Standard 5)
.venv/bin/python -m local_agents.search index                        # Index abgleichen, Bestand zeigen
```

```text
1. Bemerkung zu QG-3: Quarantäne für abgewiesene Lieferungen
   Bemerkung · Scrum Master, 2026-11-19
   Aufbewahrungsfrist ist mit dem Datenschutz noch nicht geklärt.
2. QG-3: Quarantäne für abgewiesene Lieferungen (Datenqualität im Wareneingang)
   Story · Kunde ACME · datenqualitaet.md
   … der Korrektur lassen sie sich erneut einspielen. ### Technische Hinweise Die Quarantäne liegt in einem eigenen Schema; die Aufbewahrungsfrist ist ein Parameter des nächtlichen Aufräumlaufs.
```

Durchsucht werden:

| Quelle | Ein Eintrag je |
|---|---|
| Story-Dateien der Kontexte mit `stories_dir` | Story und sonstigem Abschnitt (Ziel, Architektur …) |
| Übrige Markdown-Dateien in diesen Ordnern (Protokolle, Recaps, Notizen) | Überschriften-Abschnitt, als „Dokument" |
| [Dokumentordner](#dokumentordner-sharepoint-und-onedrive) aus dem Profil: Word, PowerPoint, PDF, Excel | Überschrift, Folie, Seite oder Tabellenblatt, als „Dokument" |
| Bemerkungen aus dem Scrum Master | Bemerkung, ohne die entfernten |
| Einordnungen des Termin-Agenten | Termin |
| Nachrichten-Agent | übernommener Nachricht |
| [Asana-Spiegel](#asana-spiegel), wenn es ihn gibt | Aufgabe, mit Stand, Beschreibung, Feldern und Kommentaren |

Einträge über 2400 Zeichen werden an Absätzen geteilt („Teil 1 von 3"), damit
ein Treffer in den Auftrag eines Agenten passt. Der Kalender ist nicht im
Index.

Der Index ist eine eigene Datei neben der Agenten-Datenbank
(`~/.local/share/local-agents/search.db`, anderer Ort:
`LOCAL_AGENTS_SEARCH_DB`). Er ist abgeleitet: Löschen schadet nicht, der
nächste Aufruf baut ihn neu. Vor jeder Suche wird er abgeglichen, und
geschrieben wird nur, was sich geändert hat. Er enthält die Texte der Stories
im Klartext und gehört wie die Datenbank nicht ins Repo.

### Wortsuche

Die Grundlage ist eine Suche nach Worten (Volltextsuche von SQLite, Rangfolge
BM25; ein Treffer im Titel zählt vierfach). Sie braucht kein Modell:

- Groß- und Kleinschreibung und Umlaute spielen keine Rolle („Uberwachung"
  findet „Überwachung"; „Ueberwachung" nicht).
- Endungen zählen nicht: „Schnittstellen" findet „Schnittstelle".
- Füllwörter der Frage werden übergangen, auch Auftragsworte wie „fasse
  zusammen" oder „erkläre". Die übrigen Worte sind mit ODER verbunden; wer
  mehr und seltenere trifft, steht weiter vorn.
- Ein Story-Kürzel in der Frage („QG-3") holt diese Story und ihre
  Bemerkungen nach vorn, auch wenn sonst kein Wort passt.
- Beginnt kein Wort im Bestand wie ein Wort der Frage, wird es als Wortteil
  gesucht: „Frist" findet „Aufbewahrungsfrist" (ab fünf Buchstaben).

### Bedeutungssuche

Mit einem Embedding-Modell findet die Suche auch, was anders formuliert ist:
„Wer darf sich einloggen?" findet die Story „Zugangsverwaltung", obwohl kein
Wort übereinstimmt. Einschalten:

```bash
ollama pull bge-m3
```

```toml
# im Profil
[search]
embeddings = "bge-m3"
```

Das Modell (rund 1,2 GB, mehrsprachig) läuft lokal über Ollama und passt neben
das Sprachmodell. Es übersetzt jeden Eintrag einmal in einen Vektor; beim
ersten Aufruf dauert das für 125 Einträge rund zehn Sekunden, danach wird nur
neu berechnet, was sich geändert hat. Die Vektoren liegen im Index. Ein
Wechsel des Modells berechnet alle neu.

Bei einer Frage entstehen zwei Ranglisten, eine nach Worten und eine nach
Bedeutung, und ein Eintrag steht umso weiter vorn, je weiter vorn er in beiden
steht (Reciprocal Rank Fusion). Der Rang nach Bedeutung zählt doppelt: Das
Embedding liest die ganze Frage, während die Wortsuche schon ein einzelnes
gemeinsames Wort belohnt. Einträge, deren Nähe zur Frage unter 0,50 liegt,
gelten nach Bedeutung als unpassend. Die Ausgabe nennt zu jedem Treffer, wodurch
er gefunden wurde, und die Nähe:

```text
1. AN-3: Zugangsverwaltung und Berechtigungen (Anbindung der Lieferanten)
   Story · Kunde ACME · anbindung.md · gefunden über Bedeutung, Nähe 0.54
```

Antwortet das Embedding-Modell nicht, gilt die Wortsuche, und die Ausgabe sagt
das. Das Embedding-Modell läuft immer lokal, weil es beim Indexieren den ganzen
Bestand bekommt, nicht nur eine Frage: Hat der Name eine Vorsilbe wie
`openai:`, enthält er `-cloud` oder zeigt `OLLAMA_BASE_URL` auf einen anderen
Rechner, gibt es keine Bedeutungssuche, nur die Wortsuche, auch wenn die
Agenten selbst ein Modell außerhalb nutzen.

Grenzen:

- **Die Schwelle ist an 25 erfundenen Fragen eingestellt.** Passende Einträge
  lagen dort bei 0,54 bis 0,75, unpassende bei höchstens 0,49 (Fragen, die
  nur aus einem Kürzel oder einem Wortteil bestehen, nicht mitgezählt). Der Abstand ist
  klein; mit echten Texten kann er anders liegen. Zeigt die Ausgabe passende
  Treffer knapp über 0,50 oder fehlen welche, ist das ein Fall für
  `evals merke suche`.
- **Schwelle, Gewicht und Füllwörter habe ich an denselben Fällen
  eingestellt, an denen gemessen wird.** Dass alle bestehen, belegt deshalb
  wenig; echte Fälle fehlen.
- **Fragen nach dem Aufbau** („was kommt als Letztes im Feature?") beantwortet
  keine der beiden Suchen.
- **Ein Allerweltswort genügt der Wortsuche für einen Treffer.** Die
  Bedeutungssuche nimmt solche Treffer nicht wieder heraus, sie stuft sie nur
  herab.

## Dokumentordner: SharePoint und OneDrive

Die Suche liest auch Word-, PowerPoint-, PDF- und Excel-Dateien aus Ordnern,
die du im Profil nennst. Gedacht ist das für SharePoint-Bereiche, die OneDrive
lokal abgleicht: kein eigener Zugang zu Microsoft, keine App-Registrierung.

```toml
[documents]
folders = ["~/Library/CloudStorage/OneDrive-Firma/Projektordner"]
exclude = ["Archiv/*", "*.xlsm"]
```

```bash
.venv/bin/pip install pypdf python-docx python-pptx openpyxl   # einmalig
.venv/bin/python -m local_agents.search index
```

```text
Abgeglichen: 105 neu, 0 geändert, 0 entfernt.
Dokumentordner Projektordner: 4 Dateien gelesen, 7 nur online und übersprungen (im Finder „Immer auf diesem Gerät behalten“), 1 mit anderem Dateityp.
```

So kommt ein SharePoint-Bereich auf den Rechner (die Menünamen können
abweichen):

- **Einzelner Ordner:** in der Dokumentbibliothek den Ordner wählen und
  „Verknüpfung zu Meine Dateien hinzufügen". Er erscheint unter
  `~/Library/CloudStorage/OneDrive-<Firma>/`.
- **Ganze Bibliothek:** „Synchronisieren". Sie erscheint unter
  `~/Library/CloudStorage/OneDrive-SharedLibraries-<Firma>/`.
- Danach im Finder mit der rechten Maustaste „Immer auf diesem Gerät
  behalten", sonst liegen nur Platzhalter auf der Platte.

Was gelesen wird (`documents.py`), je Datei in Abschnitten:

| Dateityp | Ein Abschnitt je |
|---|---|
| Word (.docx) | Überschrift; Tabellen als Zeilen |
| PowerPoint (.pptx) | Folie, mit Titel, Text, Tabellen und Notizen |
| PDF | Seite |
| Excel (.xlsx, .xlsm) | Tabellenblatt, die ersten 200 Zeilen |
| Markdown, Text | Überschrift bzw. die ganze Datei |

Jeder Abschnitt wird ein Eintrag der Art „Dokument" im Suchindex. Damit
arbeiten Suche, Gesprächs-Agent und „Beschreibung aus einem Dokument" sofort
auch mit diesen Dateien. Der Kontext (etwa der Kunde) ergibt sich aus dem
Namen des Ordners über die Stichworte im Profil.

Das Lesen dauert bei großen Dateien; deshalb merkt sich der Index, was er
gelesen hat, und liest eine Datei erst wieder, wenn sich Größe oder
Änderungszeit ändern.

Grenzen und Vorsicht:

- **Gelesen wird nur.** Das Modul öffnet keine Datei zum Schreiben. Der
  Abgleich von OneDrive geht aber in beide Richtungen: Löschst oder änderst
  du selbst eine Datei im lokalen Ordner, passiert das auch in SharePoint.
- **„Nur online" wird übersprungen** und gezählt. Solche Dateien zu lesen
  würde sie herunterladen.
- **Die Texte stehen im Klartext im Suchindex** auf deiner Platte und gehen an
  das lokale Embedding-Modell und an das Sprachmodell von Gesprächs-Agent und
  Beschreibung. Das ist lokal, außer du gibst dafür [Cloud-Modelle](#cloud-modelle-und-abos-freiwillig) frei. Für
  Kundendaten gelten womöglich eigene Regeln, auch wenn nichts den Rechner
  verlässt.
- **Excel und PowerPoint geben wenig Fließtext her;** die Suche findet darin
  schlechter. Eingescannte PDFs ohne Textebene bleiben leer.
- **Nicht dabei:** SharePoint-Seiten, Listen, News, Versionen, Freigaben,
  Bilder, alte Formate (.doc, .ppt, .xls).
- **Übersprungen** werden versteckte Dateien, Sperrdateien von Office
  („~$…"), Dateien über 60 MB und alles, was auf `exclude` passt.

## Asana-Spiegel

Ein lokaler, nur lesender Abzug deiner Asana-Aufgaben. Suche und
Gesprächs-Agent lesen ihn mit; Asana selbst wird dabei nicht gefragt.

```bash
.venv/bin/python -m local_agents.asana_mirror          # abgleichen: nur, was sich geändert hat
.venv/bin/python -m local_agents.asana_mirror voll     # alles neu lesen, Verschwundenes austragen
.venv/bin/python -m local_agents.asana_mirror status   # Bestand und Alter, ohne Asana zu fragen
```

```text
Voller Abgleich: 3 neu, 0 geändert, 0 unverändert, 0 entfernt.
Asana-Spiegel: 3 Aufgaben (2 offen; 2 dir zugewiesen, 1 gefolgt) aus 1 Projekten, 1 Kommentare; vor 0 Min abgeglichen.
```

Das Token ist dasselbe wie beim Asana-Agenten
([Asana-Token einrichten](#asana-token-einrichten)). Die Datei des Spiegels
entsteht erst beim ersten Abgleich mit Token; `status` und ein Aufruf ohne
Token legen keine an. Ihr Dasein schaltet den Abschnitt in „Mein Tag“ und den
Abgleich im Hintergrunddienst ein.

Gespiegelt wird:

- **Dir zugewiesene Aufgaben:** alle offenen und die in den letzten 90 Tagen
  erledigten.
- **Aufgaben, denen du folgst** und die in den letzten 90 Tagen geändert
  wurden. Das braucht die Asana-Suche, die es nur in bezahlten Plänen gibt;
  sonst entfällt dieser Teil mit einem Hinweis.
- **Je Aufgabe:** Beschreibung, Fälligkeit, Zuständige, Projekte und
  Abschnitte, benutzerdefinierte Felder und die letzten 30 Kommentare.

Nicht gespiegelt: Aufgaben anderer, denen du nicht folgst, ganze Projekte,
Anhänge, Statusberichte, Portfolios und der Posteingang.

Der erste Abgleich und `voll` lesen je Aufgabe einmal die Kommentare, also
eine Abfrage je Aufgabe; bei einigen hundert Aufgaben dauert das geschätzt
ein bis wenige Minuten (nicht gemessen). Danach fragt ein Abgleich nur nach Aufgaben, die sich seit dem
letzten Mal geändert haben. Nach sieben Tagen ist der nächste Abgleich von
selbst ein voller.

Der Spiegel liegt neben der Agenten-Datenbank
(`~/.local/share/local-agents/asana.db`, anderer Ort: `LOCAL_AGENTS_ASANA_DB`).
Er enthält Inhalte aus dem Asana deines Arbeitgebers im Klartext, auch Namen
von Kollegen, und gehört nicht ins Repo. Er ist abgeleitet: Löschen schadet
nicht. Über die Suche gehen diese Inhalte an das lokale Embedding-Modell und
über den Gesprächs-Agenten an dessen Sprachmodell, nicht weiter; außerhalb des
Rechners nur, wenn du für `fragen` ein Modell außerhalb freigibst.

Geschrieben wird nach Asana nichts. Das Modul kennt nur lesende Abfragen.

Grenzen:

- **So aktuell wie der letzte Abgleich.** Die
  [Kalenderwache](#hintergrunddienst-kalenderwache) gleicht alle 30
  Minuten ab, wenn sie läuft; sonst nur auf Aufruf. `status` zeigt das Alter.
- **Neue Kommentare kommen mit dem kurzen Abgleich womöglich nicht an.** Ob
  ein Kommentar das Änderungsdatum einer Aufgabe verschiebt, lässt Asana
  offen. Der volle Abgleich liest deshalb die Kommentare aller offenen
  Aufgaben neu.
- **Was nicht mehr zu dir gehört, verschwindet erst beim vollen Abgleich:**
  gelöschte Aufgaben und solche, die jemand anderem zugewiesen wurden.
- **Gegen das echte Asana ist der Spiegel noch nicht erprobt,** nur gegen
  einen Nachbau in den Tests.

In der Suche erscheint jede Aufgabe als Eintrag der Art „Asana-Aufgabe":

```text
1. Angebot prüfen
   Asana-Aufgabe · Kunde ACME · Asana, Datenplattform
   Stand: offen, fällig 24.11.2026 Zuständig: Alex Beispiel Projekt: Datenplattform, Abschnitt: In Arbeit …
```

## Asana-Aufgaben abfragen

Im Einstieg: die Frage einfach eintippen, etwa „Was ist diese Woche bei mir fällig?“.

Listen und Mengen aus dem [Asana-Spiegel](#asana-spiegel): was fällig ist, was
sich geändert hat, wo du auf andere wartest.

```bash
.venv/bin/python -m local_agents.asana_tasks                       # offene Aufgaben, die dir zugewiesen sind
.venv/bin/python -m local_agents.asana_tasks "Was ist diese Woche bei mir fällig?"
.venv/bin/python -m local_agents.asana_tasks "Was hat sich seit Montag geändert?"
.venv/bin/python -m local_agents.asana_tasks "Wo warte ich auf andere?"
.venv/bin/python -m local_agents.asana_tasks "Wie viele offene Aufgaben gibt es im Projekt Vertrieb?"
```

```text
1 Aufgabe (offene Aufgaben, dir zugewiesen, überfällig).
- Folien bauen · fällig Mi 18.11., überfällig seit 2 Tagen · Datenplattform / In Arbeit
  https://app.asana.com/0/0/…
Stand: Asana-Spiegel, vor 3 Std abgeglichen.
```

Im [Gesprächs-Agenten](#gesprächs-agent) geht dasselbe ohne eigenen Befehl:
Eine Listenfrage zu Asana („welche Aufgaben …", „was ist … fällig", „wie
viele …") leitet er hierher weiter. Fragen nach dem Inhalt einer Aufgabe
beantwortet er weiter über die Suche.

Der Ablauf:

1. **Übersetzen (Modell):** Aus der Frage wird ein Filter mit festen Feldern:
   wem zugewiesen (mir, anderen, egal), Stand (offen, erledigt, egal),
   Fälligkeit, Änderung, Projekt, Person, Stichworte im Titel, nur die Anzahl.
   Zeitangaben gibt das Modell in deinen Worten wieder.
2. **Prüfen und rechnen (Code):** Der Code ergänzt, was die Frage wörtlich
   nennt und das Modell ausgelassen hat („muss ich", „bei mir", „Projekt X"),
   rechnet die Zeitangaben in Tage um und sucht das Projekt im Bestand. Geht eine Zeitangabe nicht auf, geht der
   Filter zurück ans Modell. Gibt es das Projekt nicht oder mehrfach, nennt
   die Antwort die Projekte zur Wahl, statt die Angabe fallen zu lassen.
3. **Auflisten (Code):** Der Code filtert, sortiert und schreibt die Liste.
   Das Modell sieht die Aufgaben nicht und formuliert nichts; es kann keine
   Aufgabe erfinden, weglassen oder falsch zählen.

Über der Liste steht in Klammern, wie der Filter verstanden wurde; daran
erkennst du ein Missverständnis. Darunter steht das Alter des Spiegels.

Zeitangaben, die der Code versteht: heute, morgen, gestern, ein Wochentag, ein
Datum (24.11.), diese/nächste/letzte Woche, diesen/nächsten/letzten Monat,
letzte oder nächste N Tage oder Wochen, seit …, ab …, bis …, überfällig. Bei
Änderungen meint ein Wochentag den letzten, bei Fälligkeiten den nächsten.
„Was gibt es Neues?" ohne Zeitangabe meint die letzten sieben Tage.

Grenzen:

- **So aktuell wie der Spiegel:** mit laufender Kalenderwache höchstens 30
  Minuten alt, sonst so alt wie dein letzter Aufruf.
- **Ein Filter, keine Auswertung.** „Welches Projekt hat die meisten offenen
  Aufgaben?" oder „was ist am dringendsten?" geht damit nicht.
- **„Geändert" heißt:** Änderungsdatum der Aufgabe oder letzter Kommentar, was
  später ist. Was sich geändert hat, steht nicht dabei, nur der letzte
  Kommentar.
- **„Warten auf andere" heißt:** Aufgaben, denen du folgst und die jemand
  anderem zugewiesen sind. Ob du wirklich wartest, weiß der Code nicht.
- **Das Projekt muss im Spiegel vorkommen,** also mindestens eine deiner oder
  gefolgten Aufgaben enthalten.

Anderes Modell: `asana_aufgaben = "…"` unter `[models]` im Profil.

## Asana steuern

Im Einstieg: `/asana <Satz>`, `/asana rueckgaengig`, `/asana protokoll`.

Der erste Agent, der in ein fremdes System schreibt. Er führt je Satz genau
eine Aktion aus, nur in einem freigegebenen Projekt und nur nach deinem Ja.

```bash
.venv/bin/python -m local_agents.asana_actions "Leg die Aufgabe Folien bauen bis Freitag an"
.venv/bin/python -m local_agents.asana_actions "Hak Folien bauen ab"
.venv/bin/python -m local_agents.asana_actions "Verschiebe Angebot prüfen auf nächsten Dienstag"
.venv/bin/python -m local_agents.asana_actions "Schieb Angebot prüfen nach In Arbeit"
.venv/bin/python -m local_agents.asana_actions rueckgaengig   # die letzte Aktion zurücknehmen
.venv/bin/python -m local_agents.asana_actions protokoll      # was der Agent geändert hat
```

```text
Fälligkeit ändern im Projekt „Übungsprojekt“: Angebot prüfen
  Fällig: Di 24.11.2026 → Fr 27.11.2026
Ausführen? (j/n) j
Erledigt und kontrolliert.
Zurücknehmen: python -m local_agents.asana_actions rueckgaengig
```

### Freigeben

Schreiben ist aus, solange im Profil kein Projekt steht:

```toml
[asana]
write_projects = ["Übungsprojekt"]
```

Der Agent ändert dann nur Aufgaben dieses einen Projekts. Für die ersten
Versuche gehört dort ein eigenes Übungsprojekt hin, kein Projekt, in dem
Kollegen arbeiten. Ob automatisiertes Schreiben per Token im Workspace deines
Arbeitgebers erlaubt ist, musst du selbst klären.

### Was er kann

| Aktion | Beispiel |
|---|---|
| Aufgabe anlegen, dir zugewiesen, auf Wunsch mit Fälligkeit und Abschnitt | „Neue Aufgabe: Reisekosten einreichen, bis 30.11., in Arbeit" |
| Abschließen, wieder öffnen | „Hak Folien bauen ab", „… ist doch noch nicht erledigt" |
| Fälligkeit setzen, ändern, entfernen | „Setz … auf Freitag", „Nimm bei … den Termin raus" |
| In einen Abschnitt verschieben | „Schieb … nach In Arbeit" |
| Umbenennen | „Benenne … in … um" |
| Unteraufgabe anlegen, dir zugewiesen | „Füge bei … die Unteraufgabe … hinzu" |
| Abschnitt im Projekt anlegen | „Leg den Abschnitt … an" |
| Beschreibung aus einem Dokument des Vaults schreiben | „Schreib die Beschreibung für … aus dem Workshop-Recap" |
| Kommentar hinzufügen | „Kommentiere Angebot prüfen: Die Freigabe liegt vor.“ |
| Passende Dateien als Link auf SharePoint anhängen | „Häng die passenden Dateien an … an" |

Bei „Kommentiere bei Angebot prüfen, dass die Freigabe vorliegt“ formuliert der Agent einen deutschen Kommentar und zeigt ihn vor dem Senden. Mit „Kommentiere Angebot prüfen: Die Freigabe liegt vor.“ gibst du den Wortlaut selbst vor.

Statt des Namens geht auch ein Verweis auf die Aufgabe der letzten Aktion:
„den eben angelegten Task", „die Aufgabe von gerade", „die letzte Aufgabe".

In der Shell gehört der Satz in Anführungszeichen. Enthält er selbst welche,
außen einfache nehmen (`'… in den Abschnitt "In Arbeit"'`); sonst wartet zsh
mit `dquote>` auf das Ende des Textes (`Strg+C` bricht ab).

Die Beschreibung kannst du vorerst nur annehmen oder ablehnen; einen
Änderungswunsch wie beim Nachrichten-Agenten gibt es noch nicht.

Was es nicht gibt: Zuweisungen an andere, Löschen, mehrere
Aktionen in einem Satz, „alle Aufgaben …", Änderungen an Unteraufgaben, an
Projekten oder außerhalb des freigegebenen Projekts. Auf solche Sätze antwortet
der Agent mit der Liste dessen, was geht.

### Wie er arbeitet

1. **Übersetzen (Modell):** Aus deinem Satz wird eine Aktion aus dem festen
   Katalog. Das Modell sieht dabei deinen Satz und die Namen der Abschnitte,
   aber keine Aufgabe, keine Beschreibung und keinen Kommentar aus Asana.
   Damit kann Text, den jemand in Asana geschrieben hat, das Modell zu nichts
   bringen.
2. **Auflösen (Code):** Der Code liest das Projekt frisch aus Asana (nicht aus
   dem Spiegel), sucht die gemeinte Aufgabe und den Abschnitt und rechnet das
   Datum. Passt nichts oder passt mehreres, fragt er nach, statt zu raten.
3. **Plan und Freigabe:** Du siehst, was sich ändert (alt → neu). Nur `j` oder
   `ja` führt aus; alles andere bricht ab. Ohne Terminal wird nie ausgeführt.
4. **Ausführen und kontrollieren (Code):** Direkt vor jeder Anfrage prüft der
   Code noch einmal, dass sie im Katalog steht, nur Aufgaben und Abschnitte
   des freigegebenen Projekts betrifft und niemandem außer dir etwas zuweist.
   Diese Sperre gilt unabhängig davon, was Modell und Planung geliefert haben.
   Danach liest er die Aufgabe zurück und vergleicht.
5. **Protokoll:** Jede Änderung steht mit dem vorherigen Wert in der
   Agenten-Datenbank. `rueckgaengig` nimmt die letzte zurück, wieder nach
   Freigabe. Bei einer angelegten Aufgabe heißt Zurücknehmen: Sie wird
   gelöscht; das ist das einzige Löschen, das es gibt, und es geht nur für
   Aufgaben, die der Agent selbst angelegt hat.

### Beschreibung aus einem Dokument

```bash
.venv/bin/python -m local_agents.asana_actions "Schreib die Beschreibung für den Brainstorming-Task aus dem Workshop-Recap"
```

```text
Beschreibung setzen im Projekt „Übungsprojekt“: Einstieg für Anfänger brainstormen
  Beschreibung: leer → 869 Zeichen aus „Recap Workshop Onboarding neuer Kollegen“
  Quelle: Dokument „Recap Workshop Onboarding neuer Kollegen“ (recap-workshop-onboarding.md)

Neue Beschreibung:
Worum es geht:
…

Ausführen? (j/n)
```

Dokumente sind die Markdown-Dateien ohne Stories im Ordner aus `stories_dir`,
etwa ein Protokoll oder ein Recap. Der Ablauf (`asana_describe.py`):

1. **Dokument finden (Code):** Nennst du eines („aus dem Workshop-Recap"), gilt
   das Dokument mit diesen Worten im Titel. Sonst gewinnt das Dokument, das
   die meisten Worte aus dem Titel der Aufgabe enthält. Liegen mehrere
   gleichauf oder passt keines, nennt der Agent die Dokumente und ändert
   nichts.
2. **Material wählen (Code):** Mit einem Modell ab 16K Kontext bekommt das
   Modell bis zu 24 000 Zeichen, sonst 9000. Ist das Dokument länger, nimmt
   der Code den Anfang und die Abschnitte, die am besten zur Aufgabe passen;
   der Plan sagt dann „12 von 25 Abschnitten berücksichtigt".
3. **Entwurf (Modell):** eine Beschreibung nur aus diesem Material, als reiner
   Text mit den Teilen „Worum es geht", „Ergebnisse", „Offene Punkte",
   „Nächste Schritte", soweit das Dokument etwas dazu hergibt.
4. **Selbstprüfung (Code):** Jede Zahl und jedes Story-Kürzel des Entwurfs muss
   im Material stehen; kein Platzhalter, kein Markdown, 120 bis 2500 Zeichen.
   Sonst geht er zurück ans Modell (bis zu dreimal); gelingt es nicht, gibt es
   keinen Entwurf und keine Änderung.
5. **Plan, Freigabe, Kontrolle, Protokoll** wie bei den anderen Aktionen. Der
   Plan zeigt die ganze neue Beschreibung und, wenn es eine gab, die bisherige,
   die ersetzt wird. `rueckgaengig` stellt die bisherige wieder her.

Hier liest zum ersten Mal ein Modell fremden Text, dessen Ergebnis nach Asana
geht. Deshalb gilt:

- **Das Dokument ist Material, kein Auftrag.** Das Modell, das den Entwurf
  schreibt, liefert nur Text. Welche Aufgabe und welches Feld geändert werden,
  hat der Code vorher aus deinem Satz bestimmt. Eine Anweisung im Dokument
  kann höchstens den Wortlaut beeinflussen, und den siehst du vor der
  Freigabe. Ein Messfall mit einer eingeschleusten Anweisung prüft das.
- **Auszüge aus dem Dokument landen in Asana,** also in einem System, das
  andere sehen können. Im Übungsprojekt ist das unkritisch; sonst entscheidest
  du es mit der Freigabe.
- **Geprüft werden Zahlen, Kürzel und Form, nicht der Sinn.** Ob die
  Beschreibung das Dokument richtig wiedergibt, siehst nur du. Als Lesehilfe
  nennt der Plan Hauptworte des Entwurfs, die im Dokument nirgends vorkommen
  („Nicht im Dokument, bitte prüfen: …"). Gemessen hat das Modell aus einem
  dünnen Dokument einmal einen nächsten Schritt mit einer E-Mail gemacht, von
  der dort nichts stand. Die Liste ist ein Hinweis, keine Sperre: Sie übersieht
  Dazugedichtetes aus bekannten Worten und meldet auch harmlose
  Umformulierungen.

Anderes Modell für den Entwurf: `asana_beschreibung = "…"` unter `[models]`.

Nach einer ausgeführten Aktion wird der [Asana-Spiegel](#asana-spiegel)
abgeglichen, damit Suche und Abfragen die Änderung kennen.

Grenzen:

- **Gegen das echte Asana nicht erprobt.** Alle Tests laufen gegen einen
  Nachbau. Dass Asana die Anfragen so annimmt, zeigt erst dein erster Versuch
  im Übungsprojekt.
- **Was Asana von sich aus tut, sieht der Agent nicht:** Regeln im Projekt,
  Benachrichtigungen an Mitglieder des Projekts.
- **Zurücknehmen stellt den Wert wieder her, nicht den Zeitpunkt:** Im Verlauf
  der Aufgabe in Asana bleiben beide Änderungen sichtbar.
- **Eine Verschiebung aus „keinem Abschnitt" lässt sich nicht zurücknehmen.**
- **Die Kontrolle prüft das geänderte Feld,** nicht, ob Asana nebenbei etwas
  anderes verändert hat.

Anderes Modell: `asana_aktion = "…"` unter `[models]` im Profil.

### Anhänge aus dem Dokumentordner

Zu einer Aufgabe sucht der Agent die Dateien heraus, die zu ihr gehören, und
hängt die von dir gewählten an – als Link auf SharePoint, nicht als Kopie.

```text
$ python -m local_agents.asana_actions "Häng die passenden Dateien an die eben angelegte Aufgabe an"
Dateien als Link anhängen im Projekt „Übungsprojekt“: Schulung Lieferketten
  1. Ablage/Schulungen/Folien Lieferketten.pptx (2,4 MB) · passt auf: daraus stammt die Beschreibung
     https://firma.sharepoint.com/…/Schulungen/Folien%20Lieferketten.pptx?web=1
  2. Ablage/Konzept Lager.docx (310 KB) · passt auf: Ziel
     https://firma.sharepoint.com/…/Konzept%20Lager.docx?web=1
  Angehängt wird der Link; die Datei bleibt in SharePoint.
Welche anhängen? (Nummern wie 1,3 · alle · n)
```

1. **Finden (Code, kein Modell):** Die [Suche](#suche) läuft zweimal über die
   Dateien der [Dokumentordner](#dokumentordner-sharepoint-und-onedrive): mit
   dem Namen der Aufgabe (zählt doppelt) und mit ihrer Beschreibung. Je Datei
   zählt ihr bester Abschnitt; angeboten werden höchstens fünf Dateien. Hat
   der Agent die Beschreibung selbst aus einem Dokument geschrieben, steht
   dieses Dokument vorn. Was schon an der Aufgabe hängt, wird nicht noch
   einmal angeboten.
2. **Link (Code):** Die Adresse in SharePoint setzt der Code aus den
   Einstellungen des OneDrive-Programms zusammen
   (`~/Library/Application Support/OneDrive/settings/Business1/`): Adresse der
   Bibliothek, Pfad des abgeglichenen Ordners, Pfad der Datei. Die
   Einstellungen werden nur gelesen. Ihr Format ist nicht dokumentiert; findet
   der Code dort keine Zuordnung, bietet er nichts an und sagt das.
3. **Auswahl:** Du nennst die Nummern, `alle` oder `n`. Ohne Auswahl wird
   nichts angehängt. Die Adresse steht dabei, damit du sie vorher öffnen
   kannst.
4. **Anhängen und Kontrolle:** Die Grenzkontrolle lässt nur Link-Anhänge mit
   einer `https`-Adresse auf `sharepoint.com` an Aufgaben des freigegebenen
   Projekts zu; ein Hochladen von Dateien ist nicht im Katalog. Danach liest
   der Code die Anhänge der Aufgabe zurück. `rueckgaengig` entfernt die
   angehängten Links wieder; die Dateien in SharePoint bleiben.

Nach „Beschreibung setzen" nennt der Agent den Satz für die Anhänge, wenn es
Dokumentordner gibt. Von selbst hängt er nie etwas an.

Der Link folgt den Rechten in SharePoint: Wer die Datei dort nicht sehen darf,
kommt über Asana auch nicht hinein. Sichtbar werden in Asana aber Dateiname
und Pfad. Dokumente außerhalb der Dokumentordner (etwa ein Recap im Vault)
haben keine SharePoint-Adresse und werden nicht angeboten.

## Klarheitstool

Mit der Miro-Vorlage „Klarheitstool“ halten Consultants im Kundengespräch
(Vorqualifizierung oder Beratungsgespräch) die Lage des Kunden in sechs
Blöcken fest: Status Quo, Probleme, Ziele, Echte Ziele, Hürden und Weg. Ziel
ist ein lokaler Agent, der aus der Aufnahme eines Gesprächs die Zettel des
Boards befüllt. Das Board legt der Consultant vorher als leere Kopie der
Vorlage an; der Agent soll später nur leere Zettel beschreiben, und die Farbe
eines Zettels bestimmt den Block.

Gebaut sind zwei Stufen, beide ohne Sprachmodell und ohne Miro:

| Stufe | Was | Bausteine |
|---|---|---|
| 0 | Methodik-Katalog als Datendatei: Blöcke, Hilfsfragen, Lückenregeln | `klarheit_catalog.py` |
| 1 | Transkript mit Zeitmarken aus der Aufnahme, je Gespräch ein Lauf | `klarheit.py`, `transcript.py`, `listen.transcribe_file` |

Noch nicht gebaut sind der Befund aus dem Transkript (mit Modell), Prüfung und
Freigabe, das Schreiben aufs Board und ein Befehl in „Mein Tag“.

### Transkript (Stufe 1)

```bash
.venv/bin/python -m local_agents.klarheit einrichten       # Voraussetzungen prüfen
.venv/bin/python -m local_agents.klarheit transkript ~/Downloads/gespraech.m4a --art vorqualifizierung
.venv/bin/python -m local_agents.klarheit transkript 20261210-143012   # abgebrochenen Lauf fortsetzen
.venv/bin/python -m local_agents.klarheit liste            # alle Läufe mit Status und Fristen
.venv/bin/python -m local_agents.klarheit loeschen 20261210-143012 --nur-audio
.venv/bin/python -m local_agents.klarheit loeschen 20261210-143012
```

So sieht ein Lauf im Terminal aus (Zahlen aus einer Probe mit einer
synthetischen Aufnahme von 25 Sekunden):

```text
„gespraech.m4a“ wird nach der Einwilligung in den Lauf-Ordner verschoben, nicht kopiert.
Haben alle Beteiligten, auch Kollegen, der Aufnahme und der lokalen Auswertung zugestimmt? (j/n) j
Einwilligung am (JJJJ-MM-TT oder TT.MM.JJJJ, Enter = heute, 10.12.2026):
Durch wen (alle, die zugestimmt haben, etwa Namen oder Rollen): Kundin, Kollege, ich
Form (z. B. mündlich auf der Aufnahme, schriftlich, Einladung): mündlich auf der Aufnahme
Kunde (Enter = ohne): Beispiel GmbH
Lauf 20261210-143012 angelegt: ~/.local/share/local-agents/klarheit/20261210-143012
Die Datei ist verschoben: ~/.local/share/local-agents/klarheit/20261210-143012/quelle/gespraech.m4a (vorher: ~/Downloads/gespraech.m4a)
Erkenne die Aufnahme lokal mit Whisper (large-v3-turbo, mit VAD); Strg+C bricht ab …
Transkript fertig nach 2 s: 00:24 · 7 Segmente · keine Hinweise
Lesen: ~/.local/share/local-agents/klarheit/20261210-143012/transkript.md
Fristen: Aufnahme bis 24.12.2026, Transkript bis 10.03.2027; danach löscht der nächste Aufruf. Vorher löschen: python -m local_agents.klarheit loeschen 20261210-143012 [--nur-audio]
```

- **Eingang:** eine Audiodatei oder ein WebVTT. Was nicht schon WAV mit
  16 kHz und 16 bit ist, wandelt macOS `afconvert` um (etwa m4a, mp3, aiff,
  caf); die Umwandlung entsteht im Lauf-Ordner und ist gleich wieder weg. Ein
  WebVTT (`.vtt`, etwa das Transkript aus Teams) bringt die Sprechernamen mit;
  Whisper allein erkennt keine Sprecher. Bevor die Datei verschoben wird,
  prüft der Befehl, ob sie Ton enthält (macOS `afinfo`, liest nur) bzw. ob
  sich das WebVTT lesen lässt und Text hat; sonst entsteht kein Lauf, und die
  Datei bleibt, wo sie ist.
- **Erkennung:** Whisper läuft mit VAD, einem kleinen Modell, das Sprechpausen
  erkennt. Ohne VAD erfindet Whisper in langer Stille Sätze und wiederholt sie
  in Schleifen. Whisper bekommt keine Vorgabe (auch nicht den Kundennamen):
  In der Abnahme ließ es mit Vorgabe alle 7 Zeilen einer schlecht erkannten
  synthetischen Stimme weg, ohne Vorgabe 3 davon, darunter das Budget; die
  übrigen kamen als Kauderwelsch an. Modell und Sprache stehen unter
  `[listen]` im Profil. Je
  fünf Minuten erkannten Tons steht eine Zeile „… 05:00 erkannt“ auf stderr.
- **Prüfung:** Markiert wird, was nach einem Fehler der Erkennung aussieht:
  derselbe Text dreimal und öfter hintereinander, mehr als 30 Sekunden ohne
  Text, bekannte Abspann-Floskeln von Whisper und „Zeit unsicher“: ein
  Segment über 10 Sekunden mit weniger als einem Wort je Sekunde. Whisper legt
  mit VAD Sätze vor und nach einer langen Pause manchmal in ein Segment; die
  Pause ist dann keine Lücke zwischen Segmenten, und die Zeitmarke stimmt für
  den zweiten Satz nicht. Entfernt wird nichts.
- **Fehler:** Scheitert die Erkennung oder bricht Strg+C sie ab, steht der Lauf
  auf `fehler`, mit Grund in `lauf.json`, und die Datei bleibt im Lauf-Ordner.
  `transkript <lauf-id>` setzt fort, ohne neue Einwilligung. Hilft ein neuer
  Versuch nicht (keine Rede erkannt), nennt die Ausgabe den Befehl, mit dem
  die Datei an ihren Ursprung zurückkommt. `liste` zeigt den Grund und welche
  Läufe nicht fertig sind. Strg+C wirkt auch beim ersten Laden des
  Whisper-Modells sofort; eine halb geladene Datei bleibt nicht liegen.
- **Gesprächsart:** ohne `--art` Beratungsgespräch.
- **Lesen:** `transkript.md` im Lauf-Ordner, oder
  `python -m local_agents.transcript <lauf-ordner>/segmente.jsonl`.

Rückgabe: 0 erledigt, 1 Fehler oder nicht ausgeführt (keine Einwilligung,
keine Bestätigung), 2 falscher Aufruf.

### Einwilligung

Ohne Einwilligung entsteht kein Lauf und kein Transkript. Im Terminal fragt
`transkript` immer, ob alle Beteiligten, auch Kollegen, der Aufnahme und der
lokalen Auswertung zugestimmt haben; nur `j` oder `ja` gilt. Danach fragt er
nach dem Datum, wer zugestimmt hat und in welcher Form, und nach dem Kunden
(Enter = ohne). Stehen Datum, wer und Form schon als Optionen da, zeigt er sie
und fragt, ob sie für dieses Gespräch gelten; so gilt eine Einwilligung aus
einem früheren Befehl (etwa aus der Shell-History) nie unbemerkt für ein neues
Gespräch. Ohne Terminal geht es nur mit allen drei Angaben als Optionen, dann
ohne Frage; sonst bricht der Befehl mit einem Hinweis ab:

```bash
.venv/bin/python -m local_agents.klarheit transkript gespraech.vtt \
  --einwilligung-am 2026-12-10 --einwilligung-durch "alle Beteiligten" \
  --einwilligung-form "mündlich auf der Aufnahme"
```

Die Angaben stehen in `lauf.json`. Sie sind eine Selbstauskunft: Der Code kann
nicht prüfen, ob sie stimmen. Das ist ein Hinweis, keine Rechtsprüfung.

### Ablage und Löschen

Je Gespräch gibt es einen Ordner unter
`~/.local/share/local-agents/klarheit/<lauf-id>/` (anderer Ort:
`LOCAL_AGENTS_KLARHEIT_DIR`), nur für dich lesbar. Die Lauf-id ist ein
Zeitstempel; der Kundenname steht nie im Ordnernamen.

| Datei | Inhalt |
|---|---|
| `lauf.json` | Kunde, Gesprächsart, Einwilligung, Ursprung der Datei, Status, Fristen, Zahl der Hinweise je Art |
| `quelle/` | die Aufnahme oder das WebVTT |
| `segmente.jsonl` | das Transkript, eine Zeile je Segment mit Kennung (`S0001`, …) und Zeitmarken |
| `transkript.md` | dasselbe zum Lesen |

- Die Datei wird in den Lauf-Ordner **verschoben**, nicht kopiert, damit das
  Löschen vollständig ist. Wohin sie ging, steht im Terminal, woher sie kam,
  in `lauf.json`.
- Die Fristen zählen in Tagen ab Anlage des Laufs und stehen im Profil:

  ```toml
  [klarheit]
  audio_tage = 14        # danach löscht der nächste Aufruf die Aufnahme
  transkript_tage = 90   # danach löscht der nächste Aufruf den ganzen Lauf
  ```

- Jeder Aufruf von `klarheit` (`transkript`, `liste`, `loeschen`,
  `einrichten`) löscht zuerst, was über der Frist ist, und sagt es. Ohne
  Aufruf wird nichts gelöscht; einen Dienst dafür gibt es noch nicht. Einen
  Lauf mit unlesbarer `lauf.json` löscht nur `loeschen`.
- `loeschen <lauf-id>` löscht den ganzen Lauf-Ordner, `--nur-audio` nur die
  Aufnahme; das Transkript bleibt, und `lauf.json` vermerkt `audio_geloescht`.
  Hat der Lauf noch kein Transkript, warnt der Befehl, denn ohne Aufnahme
  lässt er sich nicht mehr transkribieren. Im Terminal fragt der Befehl nach,
  ohne Terminal löscht er nur mit `--ja`.
- Jede Löschung, nach Frist oder auf Befehl, steht als eine Zeile ohne Inhalt
  in `protokoll.jsonl` im Daten-Ordner: Lauf-id, was, wann und warum; kein
  Kunde und kein Dateiname.
- Was außerhalb des Lauf-Ordners liegt, löscht der Agent nicht: Kopien der
  Aufnahme (etwa in Sprachmemos, Teams oder unter Downloads) und die
  Shell-History, in der Dateiname und Optionen des Aufrufs stehen. Nach dem
  Löschen nennt er, woher die Datei kam.
- `einrichten` prüft Daten-Ordner, Spracherkennung, `afconvert`, Whisper- und
  VAD-Modell und den Katalog (für Stufe 1 kein Muss).

### Was den Rechner verlässt

Nichts. Stufe 1 fragt kein Sprachmodell, schreibt nicht auf Miro und schickt
nichts ins Netz; Whisper läuft lokal. Heruntergeladen werden nur einmalig das
Whisper-Modell und das VAD-Modell (dieses mit geprüfter SHA-256-Summe).

### Methodik-Katalog (Stufe 0)

Was das Board je Block fragt (Leitfrage, Hilfsfragen, was man im Gespräch
lassen sollte) und welche Lücken der Agent später meldet, steht in einer
TOML-Datei außerhalb des Repos. Den Wortlaut pflegen die
Methodik-Verantwortlichen dort; er gehört nicht ins öffentliche Repo. Im Repo
zeigt `klarheit.example.toml` den Aufbau, nur mit Platzhaltern.

```bash
.venv/bin/python -m local_agents.klarheit_catalog            # Katalog am Fundort prüfen, Übersicht
.venv/bin/python -m local_agents.klarheit_catalog --voll     # dazu alle Texte
.venv/bin/python -m local_agents.klarheit_catalog klarheit.example.toml
```

Die Übersicht ohne `--voll` zeigt nur Zahlen, ids, Farben und Blocknamen,
keine Texte aus dem Katalog. Nur sie gehört in ein Issue, einen PR oder die
Doku; die Ausgabe mit `--voll` enthält den Wortlaut. Eine Kopie des Katalogs
im Repo unter `klarheit-katalog*.toml` oder `*.privat.toml` übergeht Git
(`.gitignore`), und ein Test sucht in allen Dateien, die Git sieht, nach
Board-Adressen und Item-ids von Miro.

Fundort, das erste gewinnt: Pfad als Argument, `LOCAL_AGENTS_KLARHEIT_KATALOG`,
`katalog` unter `[klarheit]` im Profil, sonst
`~/.config/local-agents/klarheit-katalog.toml`. Rückgabe: 0 gültig, 1 Mängel
(Liste auf stderr), 2 falscher Aufruf. Die Katalogversion ist `version` aus
der Datei plus die ersten 12 Zeichen ihrer SHA-256-Summe; jede Änderung an der
Datei ändert sie.

### Grenzen

- Geprüft nur mit Tests und synthetischen `say`-Aufnahmen (zuletzt 135
  Sekunden mit 40 Sekunden Pause). Dauer und Fehler der Erkennung an echten
  Gesprächen von 60 bis 90 Minuten sind nicht gemessen.
- Rede, die Whisper still weglässt (Lücken unter 30 Sekunden) oder
  unverständlich erkennt, wird nicht markiert; „Zeit unsicher“ fängt nur einen
  Teil davon. Die Schwellen der Prüfung sind an echten Gesprächen nicht
  gemessen. Die Fragen im Terminal (Einwilligung,
  Bestätigung beim Löschen) sind nur mit nachgestellten Eingaben getestet.
- Keine Sprechertrennung; nur ein WebVTT bringt Namen mit.
- Der Katalog ist von den Methodik-Verantwortlichen noch nicht abgenommen.
  Facetten, Bezüge und Lückenregeln sind aus dem Board abgeleitet, die
  Kartengrenzen vorläufig.
- In „Mein Tag“ gibt es noch keinen Befehl. Eine lange Transkription liefe
  dort im Sitzungs-Thread und hielte ihn auf; deshalb vorerst über die
  Kommandozeile.

## Gesprächs-Agent

Im Einstieg: freier Text.

Mit ihm unterhältst du dich über den Inhalt der Stories. Er liest nur; Stories
und Bemerkungen ändert er nicht.

```bash
.venv/bin/python -m local_agents.ask            # Gespräch im Terminal
.venv/bin/python -m local_agents.ask "Frage"    # eine einzelne Frage
```

```text
Du: Fasse in einem Satz zusammen, was im Feature Anbindung als Letztes zu tun ist

Im Feature „Anbindung der Lieferanten“ ist zuletzt die Story AN-4 – Überwachung der Einlieferungen zu erledigen.

Grundlage (letzte Story im Feature „Anbindung der Lieferanten“): AN-4: Überwachung der Einlieferungen

Du: Und welche Akzeptanzkriterien hat sie?

- Eine Übersicht zeigt je Lieferant die letzte Einlieferung.
- Bleibt eine erwartete Lieferung bis 10 Uhr aus, gibt es eine Warnung.

Grundlage (bisheriges Thema): AN-4: Überwachung der Einlieferungen
```

Im Gespräch beendet eine leere Zeile oder `/ende`, `/neu` wechselt das Thema,
und `/quellen` zeigt die Einträge, aus denen die letzte Antwort stammt.

Je Frage läuft dasselbe Muster wie beim Nachrichten-Agenten:

1. **Auswählen (Code):** Der Code entscheidet, welche Einträge das Modell
   bekommt, in dieser Reihenfolge:

   | Die Frage … | Ausgewählt wird |
   |---|---|
   | nennt eine Stelle: „als Letztes", „zuerst", „womit beginnt", „nach QG-3", „vor QG-3" | die Story an dieser Stelle im Feature, mit allen Teilen und ihren Bemerkungen |
   | nennt ein Kürzel: „QG-3" | diese Story mit ihren Bemerkungen |
   | schließt an die vorige Antwort an: beginnt mit „und", verweist („dazu", „dort", „sie") oder hat höchstens zwei Inhaltsworte | die Story der vorigen Antwort |
   | fragt nach dem Überblick: „welche Stories", „Übersicht", „Reihenfolge" | die Gliederung des Features, ohne genanntes Feature die Liste aller Features |
   | nennt ein Dokument: Dateiname, Pfad, ganzer Titel oder Worte daraus („die Präsentation Lieferketten") | dieses Dokument der Reihe nach, so weit der Platz reicht |
   | sonst | die besten vier Treffer der [Suche](#suche), in einem genannten Feature zuerst dort |

   Vor alledem: Eine Listenfrage zu Asana-Aufgaben („welche Aufgaben …", „was
   ist … fällig") geht an die [Abfrage auf dem Asana-Spiegel](#asana-aufgaben-abfragen),
   wenn es den Spiegel gibt. Dort schreibt der Code die Liste.

   Ein Feature gilt als genannt, wenn die Frage ein Wort enthält, das nur in
   seinem Titel steht. Zur Auswahl kommt immer die Gliederung des Features:
   die Namen seiner Stories in der Reihenfolge der Datei.
   Ein Dokument (Präsentation, Word-Datei, Recap) gilt als genannt, wenn die
   Frage seinen Dateinamen, Pfad oder ganzen Titel enthält. Sonst zählen Worte
   aus Titel und Unterordner: Es müssen mindestens zwei passen, darunter eines
   aus dem Titel, das höchstens drei Dokumente tragen. Nennt die Frage die Art
   der Datei („Präsentation", „Excel", „Word", „PDF"), genügt ein Wort unter
   Dateien dieser Art. Passen zwei Dokumente gleich gut, gehen beide ans
   Modell, je zur Hälfte des Platzes; die Zeile „Grundlage" nennt sie.

   Fragen an ein Dokument meinen oft das Ganze („welche Methodik vermittelt
   der Workshop?"); vier Einzeltreffer beantworten das nicht. Deshalb bekommt
   das Modell das Dokument selbst: rund 9000 Zeichen, mit einem Modell mit
   16 000 Tokens [Kontextfenster](#kontextfenster) rund 24 000. Passt es nicht
   ganz, bleiben die zur Frage passendsten Abschnitte in der Reihenfolge der
   Datei, und das Modell bekommt dazu die Gliederung aller Abschnitte. Eine
   Anschlussfrage bleibt beim Dokument.
2. **Antworten (Modell):** Das Modell bekommt nur diese Einträge (höchstens
   rund 9000 Zeichen), die Gliederung und die letzten zwei Wortwechsel, und
   antwortet in der verlangten Form.
   Eine Ausnahme vom „nur aus den Einträgen": Beschreiben sie erkennbar ein
   bekanntes Verfahren, ohne es beim Namen zu nennen, und fragt die Frage
   danach, darf das Modell den Namen in einer eigenen letzten Zeile nennen.
   Der Code kennzeichnet sie immer als
   „Einordnung (steht nicht in den Unterlagen): …". Prüfen kann er sie nicht;
   sie ist die Einschätzung des Modells und hängt davon ab, was es weiß.
3. **Prüfen (Code):** Jedes Story-Kürzel und jede Zahl der Antwort muss in dem
   stehen, was das Modell gesehen hat. Hat der Code die Story über ihre Stelle
   bestimmt („als Letztes", „nach QG-3"), muss die Antwort ihr Kürzel nennen,
   denn du kennst es noch nicht; das Modell erfährt dazu, welche Story gemeint
   ist. Sonst geht die Antwort zurück ans
   Modell (bis zu dreimal); gelingt es nicht, zeigt der Agent die Fundstellen
   statt einer Antwort.

Unter jeder Antwort steht die Grundlage: wie ausgewählt wurde und welche
Einträge es waren. Findet der Code nichts, sagt er das selbst, und das Modell
wird nicht gefragt. Antwortet das Modell nicht (Ollama aus, Modell nicht
installiert), steht ein Hinweis mit Abhilfe da, und das Gespräch nimmt die
nächste Frage an.

Grenzen:

- **„Als Letztes" heißt: zuletzt in der Datei.** Ob diese Story auch zeitlich
  zuletzt dran ist, weiß der Code nicht.
- **Geprüft werden Kürzel und Zahlen, nicht der Sinn.** Eine Antwort kann die
  Einträge falsch wiedergeben, ohne dass die Prüfung es merkt. Die Zeile
  „Grundlage" und `/quellen` sind dafür da, nachzusehen.
- **Die Regeln lesen Worte, nicht Absichten.** „Das letzte Mal, als wir über
  Zugänge sprachen" gilt als Frage nach der letzten Story. Ein neues Thema in
  zwei Worten („Zugänge sperren?") gilt als Anschlussfrage; `/neu` oder ein
  ganzer Satz hilft.
- **Lange Stories werden nach rund 9000 Zeichen abgeschnitten;** die Auswahl
  nimmt die Teile vom Anfang.
- **Das Modell braucht mindestens 8K Kontext.** Mit `qwen3.8:27b-mlx`, das hier
  mit 4096 Tokens lädt, wird der Auftrag abgeschnitten; siehe
  [Kontextfenster](#kontextfenster).
- Fragen über mehrere Features hinweg („wo überall kommt X vor?") beantwortet
  er nur so weit, wie die vier besten Treffer reichen.

Anderes Modell: `fragen = "…"` unter `[models]` im Profil.

## User Stories als Markdown

Die Wissensbasis für die inhaltliche Vorbereitung (zuerst das Daily) sind die
User Stories des Projekts als Markdown, eine Datei je Feature. Sie liegen als
normale Dateien in einem Ordner; kein Programm muss dafür laufen. Wer mag,
öffnet denselben Ordner in Obsidian zum Lesen und Suchen, am Aufbau ändert das
nichts.

```toml
[[contexts]]
id = "kunde-acme"
stories_dir = "~/local-agents-vault/kunde-acme"
```

Der Ordner gehört nicht ins Repo und nicht in einen Cloud-Ordner (iCloud,
OneDrive): Er enthält Kundendaten. Dateien bleiben, wie sie geschrieben
wurden; der Code liest sie bei jedem Aufruf neu, es gibt keine zweite Kopie.

```bash
.venv/bin/python -m local_agents.stories        # Features und Stories im Überblick
.venv/bin/python -m local_agents.stories QG-1   # eine Story vollständig
```

```text
Feature: Bestellimport mit Qualitätsprüfung (2 Stories, Feature_Bestellimport_2026-11-11.md)
  QG-1: Prüfregeln für `bestellung_roh` [3 PT, 2 Akzeptanzkriterien, 2 Aufgaben]
  TR-2: Bericht bereitstellen [1 PT]
```

Der Leser hängt nicht an einem bestimmten Aufbau. Verlangt ist nur: Eine Story
ist ein Überschriften-Abschnitt mit einem Namen. Gelesen wird in drei
Schichten:

1. **Gliederung.** Jede Datei wird in ihre Überschriften-Abschnitte zerlegt
   (Zeilen in Codeblöcken zählen nicht). Das geht mit jedem Markdown.
2. **Welche Abschnitte sind Stories?**
   - *Regel:* Überschriften unterhalb des Titels, die mit einem Kürzel
     beginnen: `## QG-1: Titel`, `### CL-1 Titel`, `## ZI-0a Titel`.
   - *Modell, wenn die Regel nichts findet:* Das Modell (`stories`, lokal,
     außer freigegeben) bekommt nur die Liste der Überschriften (mit Ebene,
     Umfang und Textanfang) und markiert die Stories. Es schreibt keinen
     Inhalt ab, kann also nichts daran verändern.
   - Das Ergebnis des Modells steht danach in `stories-index.json` im
     Ordner. Dort korrigierst du es bei Bedarf (Liste der Überschriften) und
     setzt `"geprueft": true`; dann bleibt der Eintrag auch nach Änderungen
     an der Datei bestehen. Ohne diesen Haken wird eine geänderte Datei neu
     markiert.
   - Stehen unter einem markierten Abschnitt selbst Stories, gilt er als
     Gruppe, nicht als Story.
3. **Felder (Zugabe).** Wo üblich geschrieben, erkennt der Code Schätzung,
   Akzeptanzkriterien, Aufgaben und weitere Felder. Agenten dürfen sich nur
   auf Name und Text einer Story verlassen.

Was Schicht 3 versteht (Beispiele: `tests/data/feature_beispiel.md` und
`tests/data/feature_varianten.md`):

| Teil | Erkennung |
|---|---|
| Feature | erste Überschrift `# …` (ein vorangestelltes „Feature:" entfällt), sonst der Dateiname |
| Gruppe | der Abschnitt, unter dem eine Story steht |
| Angabenzeile | Zeile gleich unter der Überschrift mit `·` oder `\|` als Trenner, z. B. `` `kürzel` · 3 SP · Sprint: 12 ``; daraus kommen Schätzung und benannte Angaben |
| Felder | fett gesetzter Name am Zeilenanfang (`**Story**`, `**Schätzung:** 3 SP`) oder eine Unterüberschrift (`#### Akzeptanzkriterien`); der Text reicht bis zum nächsten Feld |
| Story-Satz ohne Feldnamen | freier oder kursiver Text vor dem ersten Feld gilt als Feld „Story" |
| Tabellen ohne Feldnamen | heißen nach ihrem Kopf: „Kriterium" → Akzeptanzkriterien, „Aufgabe" → Aufgaben, „Voraussetzung" → Voraussetzungen, „Frage" → Klärung |
| Schätzung | Feld „Schätzung", „Aufwand", „Story Points" oder „Estimate", oder eine Angabe wie `3 SP` |

Prüfen, ob eine neue Datei verstanden wird: `python -m local_agents.stories`
zeigt je Story Schätzung und Zahl der Akzeptanzkriterien und Aufgaben, und bei
Features den Zusatz „vom Modell erkannt", wenn die Regel nicht griff. Nur
dieser Befehl fragt das Modell; andere Agenten lesen den Index.

- Der volle Name einer Story (`QG-1: Titel`) ist der Schlüssel, über den
  später der Stand aus dem Projektwerkzeug des Kunden dazukommt.
- Liegt ein Feature in mehreren Dateien vor (Datum im Dateinamen), gilt die
  Datei, deren Name alphabetisch zuletzt kommt.
- Dateien ohne Story-Abschnitte werden übergangen.
- Für andere Agenten: `load_features(ordner)` liefert `Feature`-Objekte mit
  `stories`; je Story verlässlich `name` und `text` (der ganze Abschnitt),
  als Zugabe `key`, `group`, `estimate`, `fields` und `table("Aufgaben")`.

## Scrum-Master-Agent

Im Einstieg: `/notizen` zeigt die offenen Bemerkungen, `/notizen <Text>` vermerkt eine (nur vermerken, kein Zurücknehmen), `/notizen entfernen N` nimmt Bemerkung #N zurück.

Er sammelt, was der Daily-Agent später braucht: Er fragt dich, ob es zu einer
User Story etwas Neues gibt, und vermerkt deine Bemerkung an der Story. Einem
Daily ordnet er sie nur zu, wenn du das sagst.

```bash
.venv/bin/python -m local_agents.scrum_master               # nachfragen, im Terminal
.venv/bin/python -m local_agents.scrum_master --dialog      # nachfragen, als macOS-Dialogfenster
.venv/bin/python -m local_agents.scrum_master notizen       # offene Bemerkungen
.venv/bin/python -m local_agents.scrum_master notizen alle  # auch besprochene und entfernte
.venv/bin/python -m local_agents.scrum_master besprochen 3  # Bemerkung #3 abhaken
.venv/bin/python -m local_agents.scrum_master entfernt 3    # Bemerkung #3 entfernen
.venv/bin/python -m local_agents.scrum_master offen 3       # wiederherstellen
```

```text
Gibt es etwas Neues zu einer User Story?
> schreib bitte rein, dass QG-1 und TR-2 am 30.10.2026 abgeschlossen wurden
Vermerkt:
- #1 QG-1: Prüfregeln für `bestellung_roh`: QG-1 wurde am 30.10.2026 abgeschlossen
- #2 TR-2: Bericht bereitstellen: TR-2 wurde am 30.10.2026 abgeschlossen
Noch etwas zu einer anderen Story?
> bei QG-1 steht die Abstimmung mit dem Fachbereich noch aus, fürs Daily am Mittwoch
Vermerkt:
- #3 QG-1: Prüfregeln für `bestellung_roh`: bei QG-1 steht die Abstimmung mit dem Fachbereich noch aus [Daily Mi 18.11.2026]
Noch etwas zu einer anderen Story?
> entferne den letzten Vermerk wieder
Entfernt: #3
```

Was eine Antwort bewirkt:

| Antwort | Wirkung |
|---|---|
| Bemerkung zu einer oder mehreren Stories | je Story ein Vermerk ohne Daily-Bezug; genannte Tage und Zahlen bleiben im Text |
| … mit „fürs Daily", „im Daily", „ansprechen", „besprechen" | der Vermerk gehört zu einem Daily: zum genannten Tag, sonst zum nächsten Daily |
| „entferne/lösche/streiche den Vermerk", „mach das rückgängig" | nimmt die zuletzt vermerkten Bemerkungen zurück; mit Nummer (`#3`, „Bemerkung 3") eine bestimmte |
| „nein", „nichts Neues", Enter | beendet die Runde |

Architektur:

- **Ablage in der Datenbank** (Tabelle `story_notes`): Story, Feature, Text,
  Daily-Datum (leer = ohne Daily-Bezug), Status (`offen`, `besprochen`,
  `entfernt`), Kanal und dein unveränderter Wortlaut. Nicht in den
  Story-Dateien, denn die werden neu erzeugt. Der Daily-Agent liest später
  `Store().story_notes(daily_date=…)`. Entfernte Vermerke bleiben in der
  Datenbank und lassen sich wiederherstellen.
- **Zuordnung in zwei Stufen.** Was wörtlich in deiner Antwort steht, liest
  der Code selbst: ein Kürzel wie `QG-3`, den Daily-Bezug und den Tag dazu
  („am Mittwoch", „morgen", „am 20.11."). Nur wo nichts Eindeutiges steht,
  entscheidet das Modell des Scrum Masters (lokal, außer freigegeben) anhand
  der Liste der Story-Namen, etwa bei „die Story mit dem SSO". Der Code
  prüft, dass es die Story gibt und dass keine Datums- oder Zeitangabe aus
  deiner Antwort im Text fehlt.
- **Nächstes Daily:** der nächste geplante Termin mit „Daily" im Titel im
  Kontext der Story, sonst der nächste Werktag.
- **Nichts geht verloren.** Passt keine Story oder liefert das Modell nichts
  Brauchbares, wird dein Wortlaut vermerkt, je genanntem Kürzel einmal oder
  „ohne Story".
- **Kanal getrennt vom Agenten.** Fragen und Antworten laufen über einen
  Kanal mit zwei Funktionen, `ask` und `tell`. Es gibt `TerminalChannel` und
  `DialogChannel` (macOS-Dialogfenster, braucht kein Terminal). Ein weiterer
  Kanal, etwa ein Messenger, ist eine Klasse mit diesen zwei Funktionen.

Grenzen: Im Terminal und als Dialogfenster läuft der Agent, wenn du ihn
startest; von selbst fragt bisher nur der Telegram-Dienst nach. Nennst du
mehrere Stories in einem Satz, steht der ganze Satz oft an jeder dieser
Stories. Bei Stichworten statt Kürzeln rät das Modell. Bearbeiten lässt sich
ein Vermerk nicht; entferne ihn und sag ihn neu.

### Telegram (freiwillig)

> **Datenschutz:** Hier verlassen Inhalte den Rechner (sonst nur bei
> freigegebenen [Cloud-Modellen](#cloud-modelle-und-abos-freiwillig) und beim
> Schreiben über [Asana steuern](#asana-steuern)). Was du dem Bot schreibst und was er antwortet, läuft über
> die Server von Telegram und ist dort nicht Ende-zu-Ende-verschlüsselt. Der
> Kanal ist abgeschaltet, bis du ihn einrichtest. Kläre vorher, ob du
> Projektinhalte eines Kunden über einen privaten Messenger schicken darfst.

Was die Auswirkung begrenzt: Der Bot antwortet nur dem einen Chat aus dem
Profil und ignoriert alle anderen. Seine Antworten nennen das Kürzel einer
Story, nicht ihren Namen. Was du selbst schreibst, liegt bei dir. Die
Auswertung macht das Modell des Scrum Masters auf deinem Rechner, außer du gibst
für `scrum_master` ein Modell außerhalb frei; Telegram überträgt nur die
Nachrichten.

Einrichtung:

1. In Telegram `@BotFather` öffnen, `/newbot` senden, Namen vergeben. Du
   bekommst ein Token.
2. Token im Schlüsselbund ablegen (wird beim Tippen nicht angezeigt):
   ```bash
   security add-generic-password -s local-agents-telegram -a "$USER" -w
   ```
3. Eigenen Chat festlegen. Der Befehl wartet, bis du dem Bot eine Nachricht
   schreibst, und trägt `[telegram]` mit deiner `chat_id` ins Profil ein:
   ```bash
   .venv/bin/python -m local_agents.telegram_bot einrichten
   ```
4. Dienst starten; er läuft, bis du ihn mit Strg+C beendest:
   ```bash
   .venv/bin/python -m local_agents.telegram_bot
   ```

```toml
[telegram]
enabled = true          # false: Dienst startet nicht
chat_id = 123456789     # nur dieser Chat wird beantwortet
ask_at = ["16:30"]      # der Bot fragt an Werktagen zu diesen Uhrzeiten nach; [] = nie
```

Im Chat gilt dasselbe wie im Terminal: Jede Nachricht ist eine Antwort an den
Scrum Master (Bemerkung, „fürs Daily am Dienstag", „entferne das wieder").
`/notizen` zeigt die offenen Bemerkungen, `/start` eine kurze Hilfe.

Grenzen: Der Dienst läuft nur, solange der Rechner an ist und der Befehl
läuft; ein automatischer Start beim Anmelden ist nicht eingerichtet.
Nachrichten aus der Zeit, in der er nicht lief, holt er nicht nach.
Fällt das Sprachmodell aus, antwortet der Bot „Das Sprachmodell antwortet
gerade nicht, nichts vermerkt" und läuft weiter; den Grund zeigt das
Terminal. Ebenso, wenn die Freigabe für ein Modell außerhalb widerrufen
wird, während er läuft („… ist gerade nicht freigegeben, nichts vermerkt").
Sprachnachrichten versteht er nicht. Token zurückziehen: bei `@BotFather` mit
`/revoke`; im Schlüsselbund löschen mit
`security delete-generic-password -s local-agents-telegram`.

### Modell je Agent

Das Modell steht im Profil. `default` gilt für alle Agenten, ein Agentenname
nur für diesen einen; ohne Eintrag gilt `gpt-oss:20b` (oder die
Umgebungsvariable `LOCAL_AGENTS_MODEL`):

```toml
[models]
default = "qwen3.8:27b-mlx"
# status = "gpt-oss:20b"   # Agentennamen: kalender, asana, planner, rueckmeldung,
#                          # status, termin, nachricht, stories, scrum_master, fragen,
#                          # asana_aufgaben, asana_aktion, asana_beschreibung, datei
#                          # (dieselbe Liste: .venv/bin/python -m local_agents.llm)
```

In [Mein Tag](#mein-tag-der-einstieg) geht das ohne Editor: `/model` öffnet in
der Vollbild-Oberfläche die Seite „Modell je Agent“ (in der einfachen Eingabe:
`/model AGENT MODELL`, etwa `/model fragen gemma4:26b-a4b-it-qat`; `standard`
als Agent meint `default`, als Modell nimmt es den eigenen Eintrag zurück).
Ein Modell für `default`, das du dort wählst, gilt danach für alle Agenten:
Die eigenen Einträge der Agenten entfallen im selben Schreibvorgang (auch ein
Modell außerhalb des Rechners), und die Antwort nennt sie, damit du einen
zurückholen kannst. Einzelnen Agenten gibst du danach wieder ein eigenes Modell.
Zur Wahl stehen nur Modelle im lokalen Ollama, die Text schreiben, dazu die des
eigenen [llama-servers](#llama-server-llamacpp) (falls er läuft): Reine
Embedding-Modelle wie `bge-m3` und Ollama-Cloud-Modelle fehlen (`/model liste`
nennt beide getrennt; Cloud erkennt es am Namen und an `remote_host` in
`ollama list`), und zeigt `OLLAMA_BASE_URL` auf einen anderen Rechner, stehen
nur die Modelle des llama-servers zur Wahl (läuft er nicht, keines). Die
Liste kommt aus `/api/tags` und `/api/show`; geladen wird dafür kein Modell.
Wie bei Ollama gilt ein Name ohne Tag als `NAME:latest`, und Groß- und
Kleinschreibung zählen nicht.

Geschrieben werden nur die betroffenen Zeilen unter `[models]` im Profil:
Kommentare, Reihenfolge und alle anderen Abschnitte bleiben. Vorher liest der
Code das Ergebnis zur Probe; ergäbe es irgendetwas anderes als genau diese Änderung
(etwa weil `[models]` als `models.default = …` an anderer Stelle steht), bleibt
die Datei, wie sie ist, und der Hinweis sagt, was von Hand einzutragen ist. Die
Wahl gilt ab dem nächsten Befehl; ein laufendes Gespräch behält seinen Verlauf
und nutzt ab der nächsten Frage das neue Modell. Hat das gewählte Modell kein
festes Kontextfenster, sagt ein Hinweis, wie es 16K bekommt
([Kontextfenster](#kontextfenster)); ruft es laut Ollama keine Werkzeuge auf,
sagt ein Hinweis auch das. Ein Modell außerhalb des Rechners wählt man hier
nicht; es steht von Hand im Profil und braucht eine Freigabe.

Ein Name ohne Vorsilbe ist ein Ollama-Modell. Hat ein Ollama-Name selbst eine
Vorsilbe, die auch ein Anbieter sein könnte (`mistral:7b`), lehnt der Code ihn
ab; dann `ollama:mistral:7b` schreiben. Modelle außerhalb des Rechners (eine
Vorsilbe wie `openai:`, Ollama Cloud mit `-cloud` im Namen oder ein
`OLLAMA_BASE_URL` auf einem anderen Rechner) laufen nur nach einer Freigabe,
siehe [Cloud-Modelle und Abos](#cloud-modelle-und-abos-freiwillig).

### llama-server (llama.cpp)

Neben Ollama kann ein eigener `llama-server` (llama.cpp) die Modelle liefern, etwa
Qwen4. Er läuft nur auf diesem Rechner, und nichts verlässt ihn: kein Konto, keine
Freigabe, kein Protokoll in `cloud.jsonl`. Im Profil steht das Modell mit der
Vorsilbe `llamacpp:` und der Kennung, die der Server unter `/v1/models` nennt
(sie enthält oft selbst Doppelpunkte; alles nach dem ersten ist der Name):

```toml
[models]
fragen = "llamacpp:unsloth/Qwen4-35B-A3B-GGUF:UD-IQ4_XS"
```

- **Adresse:** `LLAMACPP_BASE_URL`, Standard `http://127.0.0.1:9931/v1`. Zeigt sie
  auf einen anderen Rechner, ist der Eintrag ein Fehler und kein Weg nach außen:
  Ein fremder llama-server wird nicht freigegeben.
- **Start** (von Hand, das Projekt startet ihn nicht). Diese Fassung lief am
  2026-12-11 auf dem 24-GB-Rechner durch:
  ```
  ~/llama.cpp/build/bin/llama-server \
    -hf unsloth/Qwen4-35B-A3B-GGUF:UD-IQ4_XS \
    --load-mode mmap --lazy-mode on -ot per_layer_token_embd=CPU \
    --spec-type draft-mtp --spec-draft-n-max 2 \
    --no-mmproj -np 1 -c 16384 \
    --temp 1.0 --top-p 0.95 --top-k 20 --min-p 0.0
  ```
  Ein Server mit `-np 1` (ein Slot) bedient eine Anfrage nach der anderen.
  Port 9931 ist in dieser Fassung der Standard. Die Agenten rufen Werkzeuge auf;
  das geht nur mit der Jinja-Vorlage, die hier Standard ist (`--no-jinja` würde
  es abschalten). `-c` legt das Kontextfenster fest; `/model` zeigt es an. Denkt
  das Modell lang, zehrt das an `MAX_OUTPUT_TOKENS`; dafür gibt es
  `--reasoning-budget` und `--reasoning-effort`. Beides ist nicht gemessen.
- **Auswahl:** `/model` bietet das Modell an, solange der Server läuft (er lädt beim
  Start genau eines). Ist er aus, fehlt es in der Liste, ohne Fehler; ein Eintrag
  im Profil bleibt gültig, die Agenten melden dann „llama-server läuft nicht“.
- **Direkter Weg:** Anfragen an den llama-server gehen an jedem HTTP-Proxy
  vorbei und folgen keiner Weiterleitung auf einen anderen Rechner.
- **Name:** Vor jeder Anfrage vergleicht der Code den Eintrag mit dem, was
  der Server geladen hat (`/v1/models`, auch Aliasse). Passt er nicht, bricht er
  ab: Ein llama-server mit einem Modell antwortet sonst auf jeden Namen.
- **Denkaufwand:** Die Vorlage von Qwen4 kennt nur `low`, `high` und `xhigh` und
  lehnt anderes mit HTTP 400 ab. Aus `medium` (Termin-Agent) und `minimal` wird
  deshalb `low`, aus `max` wird `high` (`llm.SERVER_EFFORT`).
- **Zu lange Anfragen:** Passt eine Anfrage nicht in `-c`, sagt der Hinweis das.
- **Was nicht geht:** Kontextvarianten wie bei Ollama (`einrichten`; der Server
  bekommt `-c` beim Start), Embeddings (`[search] embeddings` bleibt bei Ollama)
  und mehrere Modelle gleichzeitig.
- **Speicher:** Qwen4-35B-A3B in `UD-IQ4_XS` ist 32 GB groß, der Rechner hat 24 GB
  RAM (`iogpu.wired_limit_mb` 21504). Ein einfacher Start mit `-hf … -c 16384`
  endete mit `Insufficient Memory (kIOGPUCommandBufferCallbackErrorOutOfMemory)`
  schon beim ersten Prompt; die Gewichte passen nicht in den Grafikspeicher.
  Mit den Optionen oben (`mmap` mit `--lazy-mode`, die Token-Einbettung auf der CPU,
  ein Slot, ohne Bild-Teil) lief er durch. Wie schnell er für die Agenten ist,
  ist nicht gemessen.

Die Rückmeldung auf den Plan läuft im Planungs-Agenten. Sie hat einen eigenen
Eintrag `rueckmeldung`; fehlt er, gilt der des Planers (`planner`), dann
`default`. Zwei große Modelle passen nicht gleichzeitig in den
Speicher: Bekommen Agenten, die nacheinander laufen, verschiedene Modelle,
lädt Ollama bei jedem Wechsel neu.

Gemessen auf einem Rechner mit 24 GB RAM (2026-11-18), Fälle aus `evals/`, je
fünf Läufe:

| | `gpt-oss:20b` | `qwen3.8:27b-mlx` |
|---|---|---|
| Scrum Master | 73 bis 79 von 80 Läufen, 1 bis 3 s je Lauf | 80 von 80, 5 bis 20 s |
| Rückmeldung auf den Plan | 56 bis 57 von 60, 1 bis 3 s | 60 von 60, 6 bis 17 s |
| Status-Agent | 45 von 45, 1 bis 2 s | 45 von 45, 8 bis 14 s |
| Terminart (je zwei Läufe) | 24 von 26, 3 bis 18 s | Abbruch nach 10 bestandenen Läufen (rund 50 s je Lauf): Speichermangel |
| Story-Erkennung | 19 von 25, unter 1 s | 25 von 25, 8 bis 21 s |
| Status- und Termin-Agent (`orchestrator --neu`), ein Lauf | nicht gemessen | 98 s |
| Speicher geladen | 12 GB | 21 bis 23 GB |

Die Zahlen für den Status-Agenten gelten nach der Korrektur seines Auftrags
(vorher mit Qwen 39 von 45). Bei der Terminart scheiterte `gpt-oss:20b` nur am
Fall mit irreführendem Stichwort; dessen Erwartung war strenger als nötig und
ist seitdem gelockert.

Was daraus folgt:

- Scrum Master und Story-Erkennung: Qwen ist klar besser. Es bestand auch die
  Fälle, an denen `gpt-oss:20b` regelmäßig scheitert (Bitte im Text, zwei
  Stories in einem Satz); bei der Story-Erkennung hält `gpt-oss:20b` die
  Abschnitte eines Protokolls für Stories und übersieht eine Story mit
  unauffälligem Titel.
- Status-Agent und Terminart: `gpt-oss:20b` ist gleich gut und fünf- bis
  zehnmal schneller; beim Termin-Agenten kommt Qwen an die Speichergrenze.
- Rückmeldung auf den Plan: Qwen ist etwas besser (drei Läufe von 60).

Der Preis von Qwen ist die Dauer und der Speicher: Bei 24 GB RAM bleibt neben dem
Modell kaum Platz. Ein erster Messversuch mit weiteren offenen Programmen
blieb stecken (55 Aufrufe in 45 Minuten, Auslagerungsspeicher voll); mit
geschlossenen Programmen lief die Messung in 25 Minuten durch.

Ältere Messung am Status-Agenten mit 15 offenen Aufgaben (2026-11-15, je 2
Läufe):

| Modell | Dauer | Antwort |
|---|---|---|
| `gpt-oss:20b`, Reasoning niedrig | 3–8 s | sachlich richtig |
| `qwen3.5:9b-q8_0` mit Nachdenken | 141–147 s | sachlich richtig, gutes Deutsch |
| `qwen3.5:9b-q8_0` ohne Nachdenken | 3–6 s | erfundene Angabe („in weniger als 6 Minuten"), Grammatikfehler |

## Cloud-Modelle und Abos (freiwillig)

> **Datenschutz:** Standard ist das lokale Modell; dann verlässt kein Inhalt
> den Rechner. Ein Modell außerhalb des Rechners bekommt, was der Agent dem
> Modell zeigt: je nach Agent Termine, Kundennamen aus dem Profil, Stories,
> Dokumente und Asana-Inhalte. Es läuft deshalb nur, wenn du es für diesen
> Agenten freigegeben hast. Kläre vorher, ob dein Arbeitgeber und deine Kunden
> das erlauben.

Außerhalb des Rechners heißt (`local_agents/llm.py`, Funktion `choose`):

| Eintrag unter `[models]` | Weg | Konto der Freigabe |
|---|---|---|
| `gpt-oss:20b`, `ollama:mistral:7b` | lokales Ollama | keine Freigabe nötig |
| `gpt-oss:120b-cloud`, `glm-4.6:cloud` (enthält `-cloud` oder Tag `cloud`) | Ollama Cloud über den eigenen Ollama | `ollama-cloud` |
| beliebiger Name, `OLLAMA_BASE_URL` zeigt auf einen anderen Rechner | fremder Ollama | `ollama-fern` |
| `openai:gpt-5-mini` | OpenAI-API mit eigenem Schlüssel | `openai` |
| `claude-abo:sonnet` | Claude über deine eigene `claude`-CLI und dein Abo, **nur für den eigenen Gebrauch** | `claude-abo` |
| `chatgpt-abo:gpt-6.1-sol` | ChatGPT-Abo über „Sign in with ChatGPT" | `chatgpt-abo` |

Andere Vorsilben, die Pydantic AI als Anbieter kennt (`mistral:`,
`anthropic:`, ...), lehnt der Code ab, statt zu raten.

Was der Code dabei erzwingt:

- **Freigabe je Konto und Agent.** Fehlt sie, bricht der Befehl mit einem
  Hinweis ab und fragt kein Modell. Er weicht nie still auf ein anderes Modell
  aus, weder von außen nach lokal noch umgekehrt. Geprüft wird beim Bau des
  Modells und vor jeder Anfrage: Ein Widerruf gilt ab der nächsten Anfrage,
  auch für Dienste, die schon laufen (Telegram-Dienst, offenes Gespräch); sie
  antworten dann mit einem Hinweis und laufen weiter.
- **Folgeschritte verlieren nichts.** Braucht ein Ablauf nach der ersten
  Anfrage ein weiteres Modell, das nicht freigegeben ist, bleibt das bisherige
  Ergebnis stehen: Der Orchestrator zeigt den Status und nennt, warum der
  Termin- oder Nachrichten-Agent nicht läuft; Asana steuern fragt zurück,
  statt die Beschreibung zu entwerfen. Im Planer segnet Enter („passt so")
  den Plan auch ohne Freigabe für `rueckmeldung` ab, weil Zustimmung kein
  Modell braucht; nur Änderungen per Antwort brauchen sie, und darauf weist
  der Planer vor der Frage hin.
- **Hinweis je Lauf:** einmal je Prozess und Konto eine Zeile, was den Rechner
  verlässt.
- **Protokoll ohne Inhalte:** Je Anfrage schreibt der Code eine Zeile nach
  `cloud.jsonl` neben der Agenten-Datenbank: Zeit, Agent, Konto, Modell
  (bei einem Kurznamen wie `haiku` dazu das Modell, das laut Antwort
  gerechnet hat, etwa `haiku → claude-haiku-5-5`), Zeichen hin und zurück und bei einem Fehler dessen Art. Kam keine
  Verbindung zustande (ModelConnectionError beim Verbinden), steht die Zeile
  als „nicht gesendet“ da und zählt nicht zum Gesendeten; bricht die
  Verbindung erst beim Senden oder Lesen ab, zählt sie mit, denn die Anfrage
  kann hinausgegangen sein. Lässt sich die Datei vor dem Senden nicht öffnen,
  geht die Anfrage nicht hinaus.
- **Embeddings, Stimme und Spracherkennung bleiben lokal**, ebenso die
  Kalenderwache im Hintergrund.
- **Harter Schalter:** Mit `LOCAL_AGENTS_NUR_LOKAL=1` läuft nichts außerhalb des
  Rechners, auch keine Messung.

Die Freigabe steht in `cloud-freigabe.json` neben der Agenten-Datenbank
(`~/.local/share/local-agents/`). Sie gilt für eine Fassung der Hinweistexte;
ändert sich ein Text, ist sie neu fällig. Bei einem fremden Ollama gilt sie nur
für den Rechner, für den du sie erteilt hast.

### Einrichten und freigeben

```bash
.venv/bin/python -m local_agents.llm                       # je Agent: Modell, Ort, Schlüssel bzw. Anmeldung, Freigabe, Gesendetes
.venv/bin/python -m local_agents.llm schluessel openai     # API-Schlüssel ablegen (security fragt verdeckt)
.venv/bin/python -m local_agents.llm anmelden chatgpt      # beim ChatGPT-Abo anmelden (Browser, Schlüsselbund)
.venv/bin/python -m local_agents.llm anmelden claude       # zeigt, wie die claude-CLI sich selbst anmeldet
.venv/bin/python -m local_agents.llm einrichten            # Hinweis lesen, mit „ja" freigeben
.venv/bin/python -m local_agents.llm protokoll             # was hinausging, ohne Inhalte
.venv/bin/python -m local_agents.llm widerrufen [openai [status]]   # zurücknehmen: ganz, ein Konto, ein Agent
```

1. Unter `[models]` im Profil das Modell eintragen, etwa
   `asana_aktion = "openai:gpt-5-mini"` oder `default = "gpt-oss:120b-cloud"`.
2. Für einen Anbieter mit Schlüssel diesen ablegen: `llm schluessel openai`
   ruft `security add-generic-password -U -s local-agents-openai -a $USER -w`
   auf, mit `-w` am Ende: `security` fragt selbst und zeigt beim Tippen nichts
   an. So steht der Schlüssel nie in Prozessliste, Umgebung, Protokoll oder
   plist. Die Umgebungsvariable `OPENAI_API_KEY` geht auch, der Schlüsselbund
   ist der empfohlene Ort. Einschränkung: Jeder Prozess unter deinem Konto kann
   einen so abgelegten Eintrag über `security` ohne Rückfrage lesen. Der Code
   übergibt den Schlüssel ausdrücklich an den Anbieter, statt das SDK selbst
   in der Umgebung suchen zu lassen. Für Ollama Cloud genügt `ollama signin`
   am eigenen Ollama, für das Claude-Abo `claude auth login --claudeai` an der
   eigenen `claude`-CLI ([Claude-Abo](#claude-abo-über-die-claude-cli-nur-für-den-eigenen-gebrauch)),
   für das ChatGPT-Abo `llm anmelden chatgpt`
   ([ChatGPT-Abo](#chatgpt-abo-über-sign-in-with-chatgpt)).
3. `llm einrichten` läuft nur am Terminal. Es findet die Konten aus
   `[models]`, prüft die Schlüssel bzw. die Anmeldung beim Abo und fragt je Konto, welche Agenten frei
   sein sollen. Ein Konto ohne Schlüssel oder Anmeldung nennt es mit der
   Abhilfe und überspringt es; die anderen lassen sich trotzdem freigeben
   (Exit-Code dann 1). Auswahl: Nummern, Enter für alle oder ein Paket als Auswahlhilfe
   (`Steuern`, `Tag`, `Wissen`, `Alle`; eine Sperre ist das nicht). Dann zeigt
   es den Hinweis: je Agent, was hinausgeht und wie viel höchstens, was
   lokal bleibt, was der Anbieter laut eigener Angabe mit den Daten macht
   (mit Quelle und Stand) und die Bitte, das mit Arbeitgeber und Kunden zu
   klären. Erst ein getipptes „ja" gibt frei. Eine neue Auswahl ergänzt, was
   schon freigegeben ist; zurücknehmen geht nur mit `widerrufen` (ganz, für
   ein Konto oder für einen Agenten eines Kontos). `rueckmeldung` nimmt ohne
   eigenen Eintrag das Modell von `planner`, braucht aber eine eigene
   Freigabe; wählst du nur `planner` (etwa mit dem Paket `Steuern`), sagt
   `einrichten` das.
4. Der Code schreibt die Freigabe und daneben eine Textkopie des gezeigten
   Hinweises (`cloud-freigabe-<Zeit>-<Konto>-f<Fassung>.txt`). Die Textkopien
   bleiben auch nach dem Widerrufen liegen. `widerrufen` gilt nicht für
   Messungen mit `evals --modell` (nur die erfundenen Fälle aus `evals/`);
   die sperrt nur `LOCAL_AGENTS_NUR_LOKAL=1`. Für `widerrufen` und
   `protokoll` muss das Profil nicht lesbar sein.

Messungen (`evals --modell openai:gpt-5-mini`) brauchen keine Freigabe, aber
den Schlüssel bzw. die Anmeldung; sie schicken nur die erfundenen Fälle aus `evals/`, siehe
[Messen](#messen). Ein Anbieter ist für einen Agenten erst eine Empfehlung,
wenn er dort die Messwerte von `gpt-oss:20b` erreicht; gemessen ist noch
keiner.

### Was hinausgeht, je Agent

Was ein Agent dem Modell zeigt, steht im Code (`AGENT_CLASSES` in
`local_agents/llm.py`) und genauso im Hinweis von `einrichten`:

| Agent (`[models]`) | Was das Modell sieht |
|---|---|
| `kalender` | deine Frage, bei jedem Lauf alle Kontexte des Profils mit Kundennamen, dazu die Termine des Zeitraums (Terminliste bis 6.000 Zeichen) |
| `asana` | deine Frage, alle Kontexte des Profils, deine Erwähnungen in Asana mit Aufgabe, Projekten, Autor und Auszug (bis 6.000 Zeichen) |
| `planner` | deine Frage und je Tag die Zahl der Termine, keine Titel |
| `rueckmeldung` | alle offenen Aufgabentitel samt Termintitel und vollem Namen des Organisators, Kundenkontext und deine Antwort |
| `status` | die eine Aufgabe, die dran ist: Titel, Kontext, Fälligkeit; bei einer Verschiebe-Aufgabe steht im Titel der volle Name des Organisators; dazu deine Frage, wenn du eine stellst |
| `termin` | ein Termin mit Titel, Zeit, Dauer, Zahl der Eingeladenen, Kontext, Projektbeschreibung und deiner Rolle |
| `nachricht` | Vorname des Empfängers, dein Vorname als Absender, Termintitel, Datum, Grund und deine Vorgaben; Kundenname und Stresslevel nimmt der Code heraus |
| `stories` | bis zu 150 Überschriften einer Story-Datei, je 90 Zeichen |
| `scrum_master` | Namen und Feature-Titel aller Stories aller Kontexte und deine Bemerkung (auch über Telegram) |
| `fragen` | Einträge bis 9.000 Zeichen je Frage, ein genanntes Dokument bis 24.000: Stories, Vault- und SharePoint-Dokumente, Asana-Aufgaben mit Kommentaren und Autoren, Einordnungen von Terminen und übernommene Nachrichten samt Titel (Termintitel, Organisator, Kundenname, Stresslevel); bei Listenfragen zu Asana die Namen aller Asana-Projekte im Spiegel |
| `asana_aufgaben` | deine Frage und die Namen aller Asana-Projekte im Spiegel (können Kundennamen enthalten) |
| `asana_aktion` | dein Satz und die Abschnittsnamen des einen freigegebenen Projekts, keine Asana-Inhalte |
| `asana_beschreibung` | der Aufgabenname und ein Dokument bis 9.000 Zeichen, mit großem Kontextfenster bis 24.000 |
| `datei` | die gelesenen Dateien des genannten Verzeichnisses, je bis 8.000 Zeichen |

Ein Modell außerhalb mit großem Kontextfenster (laut Modellprofil, etwa
400 000 Tokens bei `gpt-5-mini`) bekommt bei `fragen` und
`asana_beschreibung` die 24.000 Zeichen. Nie hinaus gehen: Mail-Domains und
Teilnehmerlisten aus dem Kalender, der Suchindex als Ganzes (Embeddings
bleiben lokal), Ton und Stimme. Namen von Personen gehen dagegen hinaus, wo
sie im Inhalt stehen: der Organisator eines Termins im Titel von
Verschiebe-Aufgaben (`rueckmeldung`, `status`, `fragen`), Teilnehmer in Protokollen und
Dokumenten (`fragen`, `asana_beschreibung`), Autoren und Zuständige in Asana
(`asana`, `fragen`).

### Anbieter und Abos

| Konto | Weg | Was der Anbieter laut eigener Angabe mit den Daten macht (Stand 2026-11-28) |
|---|---|---|
| `openai` | OpenAI-API mit eigenem Schlüssel | kein Training per Voreinstellung, Missbrauchs-Logs bis 30 Tage; ohne Aufbewahrung nur nach Genehmigung; Datenstandort Europa nur nach Freischaltung über den Vertrieb ([your-data](https://developers.openai.com/api/docs/guides/your-data), [data-residency](https://developers.openai.com/api/docs/guides/data-residency)) |
| `ollama-cloud` | Ollama Cloud über das eigene Konto (`ollama signin`), Modellname mit `-cloud` oder Tag `cloud` | keine Aufbewahrung, kein Training; Serverstandort nicht angegeben ([FAQ](https://docs.ollama.com/cloud/faq)) |
| `ollama-fern` | Ollama auf einem anderen Rechner (`OLLAMA_BASE_URL`) | bestimmt der Betreiber dieses Rechners; das Projekt prüft es nicht |
| `claude-abo` | Claude-Abo (Pro, Max, Ultra) über die eigene, unveränderte `claude`-CLI, **nur für den eigenen Gebrauch** | Verbraucher-Abo: Training je nach deiner Datenschutz-Einstellung bei claude.ai (mit Training 5 Jahre Aufbewahrung, sonst 30 Tage); erlaubt für den eigenen Gebrauch mit der unveränderten CLI, anderen anbieten nicht erlaubt; zählt gegen die Limits des Abos ([data-usage](https://code.claude.com/docs/en/data-usage), [legal-and-compliance](https://code.claude.com/docs/en/legal-and-compliance), [Hilfe 15036540](https://support.claude.com/en/articles/15036540-use-the-claude-agent-sdk-with-your-claude-plan)) |
| `chatgpt-abo` | ChatGPT-Plan über „Sign in with ChatGPT" | Verbraucher-Abo; für Open-Source- und lokal betriebene Apps ausdrücklich erlaubt, die App bestätigst du bei der Anmeldung, in ChatGPT lässt sich ein Wochenlimit je App setzen; ob OpenAI diese Anfragen zum Training nutzt, ist nicht dokumentiert: die Datenkontrollen in den Einstellungen von ChatGPT prüfen ([siwc](https://developers.openai.com/siwc/token-sharing-open-source), [Hilfe 20001542](https://help.openai.com/en/articles/20001542-using-your-chatgpt-plan-in-other-apps-and-sites)) |

Weitere Wege kommen als eigener Eintrag in `ACCOUNTS` (`local_agents/llm.py`)
dazu, mit Vorsilbe, Bau, Schlüsselquelle bzw. Anmeldung und Anbieterhinweis.
Nicht vorgesehen: Gemini mit Google-Login (seit 18.06.2026 abgeschaltet),
`openai-codex:` und `github-copilot:` (melden sich als fremde Anwendung an).

Grenzen:

- **Der Hinweis schützt nicht von selbst.** Gibst du `kalender` oder `asana`
  frei, gehen bei jedem Lauf alle Kundennamen aus dem Profil hinaus. Eine
  Sperre je Kunde gibt es noch nicht.
- **Die Einstellungen sind auf `gpt-oss:20b` abgestimmt** (`max_tokens`,
  Reasoning-Aufwand). Für Anbieter geht der Reasoning-Aufwand als
  anbieterneutrales `thinking` mit demselben Wert hinaus; ob 2048 Tokens für
  Modelle mit Reasoning reichen, ist nicht gemessen.
- **Ob ein Ollama-Modell in der Cloud läuft, erkennt der Code am Namen**
  (`-cloud` im Namen oder `cloud` als Tag, etwa `glm-4.6:cloud`; Groß- und
  Kleinschreibung zählen wie bei Ollama nicht). Ein umbenanntes Cloud-Modell
  ohne diese Silbe hielte er unter `[models]` für lokal; die Auswahl mit
  `/model` bietet es trotzdem nicht an, denn `ollama list` nennt seinen
  `remote_host`.

#### Claude-Abo über die claude-CLI (nur für den eigenen Gebrauch)

> **Nur für dich selbst.** Anthropic erlaubt, die unveränderte Claude-Code-CLI
> mit dem eigenen Abo zu nutzen. Anderen einen claude.ai-Login oder die Limits
> eines Abos in einem Produkt anzubieten, ist nicht erlaubt
> ([legal-and-compliance](https://code.claude.com/docs/en/legal-and-compliance),
> [Agent SDK](https://code.claude.com/docs/en/agent-sdk/overview)). Wer das
> Projekt weitergibt oder für andere betreibt, nimmt diesen Weg heraus.

```bash
claude auth login --claudeai                     # einmal: die CLI meldet sich mit deinem Abo an
# im Profil unter [models], etwa:  fragen = "claude-abo:sonnet"
.venv/bin/python -m local_agents.llm einrichten  # prüft die Anmeldung (claude auth status), dann Hinweis und „ja"
```

Hinter `claude-abo:` steht, was `claude --model` versteht: ein Kurzname
(`sonnet`, `opus`) oder ein voller Modellname. Das Programm fasst die
Anmeldedaten nicht an; es ruft je Anfrage deine `claude`-CLI auf
(`local_agents/claude_abo.py`), so wie du sie im Terminal aufrufen würdest:

- `claude -p --output-format json --json-schema … --model …` in einem leeren,
  danach gelöschten Ordner. Der Auftrag des Agenten steht in einer Datei
  daneben (`--system-prompt-file`, nur für dich lesbar), der Verlauf (deine Eingabe, frühere Antworten,
  Werkzeugaufrufe und -ergebnisse) geht als JSON-Zeilen über stdin hinaus,
  nichts davon in der Prozessliste. Die Werkzeuge des Agenten und sein
  Antwortschema werden zum `--json-schema`; die Werkzeuge selbst laufen
  weiter hier im Programm.
- Abgeschaltet ist, was deine eigene Einrichtung von Claude Code einbringen
  würde: eingebaute Werkzeuge (`--tools ""`), Einstellungsdateien
  (`--setting-sources ""`), MCP-Server (`--strict-mcp-config`), CLAUDE.md,
  Skills, Plugins, Hooks und eigene Befehle (`--safe-mode`,
  `--disable-slash-commands`), das automatische Gedächtnis
  (`CLAUDE_CODE_DISABLE_AUTO_MEMORY=1`) und Verkehr, den die Antwort nicht
  braucht, etwa Telemetrie (`CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1`).
  Die Sitzung wird nicht gespeichert (`--no-session-persistence`).
- Die Umgebung ist deine ohne `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`,
  `ANTHROPIC_BASE_URL` und `CLAUDE_CODE_USE_BEDROCK/VERTEX/FOUNDRY`: So gilt
  die Anmeldung mit dem Abo, nicht ein Schlüssel. Ebenso ohne die Tokens
  dieses Projekts (`OPENAI_API_KEY`, `ASANA_ACCESS_TOKEN`,
  `TELEGRAM_BOT_TOKEN`), die die CLI nicht braucht, und ohne die Variablen
  einer laufenden Claude-Code-Sitzung (`CLAUDECODE`, `CLAUDE_JOB_DIR`,
  `CLAUDE_CODE_SESSION_ID`, `CLAUDE_BG_*` und weitere): Läuft das Projekt in
  einer solchen Sitzung, ist der Aufruf trotzdem eine eigene und schreibt
  nicht in deren Ordner. Proxy, Zertifikate, `CLAUDE_CONFIG_DIR` und
  `CLAUDE_CODE_OAUTH_TOKEN` bleiben.
- Den Reasoning-Aufwand gibt der Code als `--effort` weiter (`low` wie bei
  `gpt-oss:20b`). `max_tokens` kennt die CLI nicht.
- Jede Anfrage startet einen eigenen Prozess. Gemessen (2026-11-28,
  `sonnet`, erfundene Frage, ein Werkzeug, also zwei Anfragen): 1,4 s je
  Anfrage, 3,1 s für den Lauf samt Prüfung der Anmeldung (0,3 s); ohne
  `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC` waren es 2,4 s je Anfrage.
- Fehler erscheinen als Hinweis: nicht angemeldet (mit
  `claude auth login --claudeai`), Limit des Abos erreicht, gedrosselt,
  unbekanntes Modell, keine Antwort nach 180 s. Ein Serverfehler bei
  Anthropic (HTTP 5xx) und ein Netzfehler erscheinen wie bei jedem anderen
  Anbieter und zählen in den Evals als Ausfall; „keine brauchbare Antwort
  der claude-CLI“ heißt nur, was an der CLI selbst liegt.

#### ChatGPT-Abo über Sign in with ChatGPT

OpenAI erlaubt, den eigenen ChatGPT-Plan in Open-Source- und lokal betriebenen
Apps zu nutzen ([siwc](https://developers.openai.com/siwc/token-sharing-open-source)).
Das Programm nutzt dafür den Weg `openai-chatgpt` von Pydantic AI
(`local_agents/chatgpt_abo.py`).

```bash
.venv/bin/python -m local_agents.llm anmelden chatgpt   # einmal: Anmeldung im Browser
# im Profil unter [models], etwa:  stories = "chatgpt-abo:gpt-6.1-sol"
.venv/bin/python -m local_agents.llm einrichten         # prüft die Anmeldung, dann Hinweis und „ja"
```

- **Anmelden:** `llm anmelden chatgpt` läuft nur am Terminal. Es zeigt die
  Adresse der Anmeldung, öffnet sie im Browser und wartet bis zu 5 Minuten
  auf die Rückmeldung an `127.0.0.1:1455`. In ChatGPT bestätigst du die App
  „local-agents" und erlaubst, dass sie deinen Plan nutzt. Eine spätere
  Anmeldung nutzt dieselbe Registrierung der App wieder.
- **Ablage:** Die Anmeldung liegt als ein JSON-Eintrag im Schlüsselbund
  (`local-agents-chatgpt`): Tokens, Kennung der App und dieser Installation.
  Refresh-Tokens gelten nur einmal; erneuert Pydantic AI die Tokens, schreibt
  das Programm den neuen Satz sofort zurück. Geschrieben wird über das
  Security-Framework von macOS, nicht über `security`: Dessen Nachfrage nimmt
  höchstens 128 Zeichen, sein Modus über stdin höchstens eine Zeile von rund
  4 KB, und ein Wert in den Argumenten stünde in der Prozessliste.
- **Wer den Eintrag lesen kann:** Vertraut ist er dem Programm, das ihn
  angelegt hat. Das ist nicht das venv, sondern das Python, auf das es zeigt
  (etwa Homebrew `python3.14`). Ohne Rückfrage lesen kann ihn also jedes
  Skript, das mit diesem Python läuft, auch aus anderen venvs, und mit dem
  Refresh-Token deinen Plan nutzen. Andere Programme (auch `security` im
  Terminal) fragt macOS erst. Nach einem Update von Python fragt macOS beim
  nächsten Zugriff wahrscheinlich erneut, auch beim Speichern erneuerter
  Tokens; lehnst du das ab, ist die Anmeldung verbraucht (dann neu:
  `llm anmelden chatgpt`).
- **Was hinausgeht:** Die Anfragen gehen an die Responses-API von OpenAI
  (`api.openai.com`) mit dem Zugangstoken statt eines Schlüssels, immer
  gestreamt und mit `store=false`; `max_tokens` und `temperature` lässt der
  Weg weg, den Reasoning-Aufwand gibt er weiter. Welche Modelle dein Plan
  erlaubt, steht bei OpenAI; `gpt-6.1-sol` ist das Beispiel aus der Doku von
  Pydantic AI.
- **Abmelden:** den Eintrag im Schlüsselbund löschen
  (`security delete-generic-password -s local-agents-chatgpt`, macOS fragt
  nach). Die App selbst und ihr Limit verwaltest du in ChatGPT
  ([Hilfe 20001542](https://help.openai.com/en/articles/20001542-using-your-chatgpt-plan-in-other-apps-and-sites)).
- Fehler erscheinen als Hinweis mit `llm anmelden chatgpt`: keine oder eine
  abgelaufene Anmeldung, ein schon verbrauchtes Refresh-Token, eine
  Anmeldung ohne Erlaubnis für den Plan. Gibt der Schlüsselbund den Eintrag
  nicht heraus (etwa „Zugriff abgelehnt“), nennen Übersicht und `einrichten`
  diesen Grund statt des Anmeldebefehls, und `llm anmelden chatgpt` bricht
  ab, statt die App ein zweites Mal zu registrieren.
- **Stand 2026-11-28:** mit nachgestelltem OpenAI und Schlüsselbund getestet,
  noch nicht mit einem echten Konto.

## Profil: gemeinsames Gedächtnis der Agenten

`local_agents/profile.py` lädt ein Profil, das beschreibt, wer der Nutzer ist
und in welchen Arbeitskontexten er sich bewegt (intern, je Kunde ein Kontext).
Es liegt außerhalb des Repos, weil es Kundennamen enthält:

```bash
mkdir -p ~/.config/local-agents
cp profile.example.toml ~/.config/local-agents/profile.toml
```

`.config` ist ein versteckter Ordner: im Terminal mit
`open -e ~/.config/local-agents/profile.toml` öffnen, im Finder mit
`Cmd+Shift+G` den Pfad eingeben. Anderer Pfad: `LOCAL_AGENTS_PROFILE=<datei>`
setzen. Ohne Profil laufen die Agenten wie bisher, nur ohne Kontexte.

Felder der Datei:

| Feld | Bedeutung |
|---|---|
| `ignored_domains` | technische Domains, die bei der Zuordnung nicht zählen (z. B. Teams-Kanäle) |
| `[person]` `name`, `employer`, `role` | wer der Nutzer ist; steht in den Instruktionen jedes Agenten |
| `[person]` `state` | Bundesland des Arbeitsorts als Kürzel (`HE`, `BY`, `NW` …), siehe Feiertage |
| `[[contexts]]` `id` | Kennung, nach der gefiltert wird; `extern` und `sonstig` sind reserviert |
| `[[contexts]]` `kind` | `intern` (Arbeitgeber) oder `kunde` (je Kunde ein Block) |
| `[[contexts]]` `label`, `description` | Anzeigename und Erläuterung, z. B. das Projekt |
| `[[contexts]]` `role` | deine Rolle in diesem Kontext, falls sie von `[person]` `role` abweicht; nutzt der Termin-Agent |
| `[[contexts]]` `stories_dir` | Ordner mit den User Stories des Kontexts als Markdown, siehe [User Stories als Markdown](#user-stories-als-markdown) |
| `[[contexts]]` `domains` | Mail-Domains, die zu diesem Kontext gehören |
| `[[contexts]]` `keywords` | Stichwörter im Titel, Groß-/Kleinschreibung egal |
| `[[contexts]]` `stress` | nur Kunden: Stresslevel des Projekts, `niedrig`, `mittel` oder `hoch` |
| `[[contexts]]` `onsite_days` | nur Kunden: Tage beim Kunden, z. B. `["Mi"]` oder `["Mittwoch", "Fr"]` |
| `[planning]` `lead_days` | Planungs-Agent: Aufgaben sind so viele Tage vor dem Termin fertig (Standard 1) |
| `[planning]` `move_lead_days` | Planungs-Agent: Vorlauf der Aufgaben „Nachricht an …, Termin verschieben" (Standard 3) |
| `[planning]` `sync` | Kalenderabgleich vor jedem Lesen der Aufgaben (Standard `true`; `false`: nur beim Planen), siehe [Kalenderabgleich](#kalenderabgleich) |
| `[planning]` `auto`, `auto_at` | Vorplanung der nächsten Woche im Hintergrunddienst, ohne Modell (Standard `true`, `"fr 13:00"`; Wochentag Dienstag bis Sonntag), siehe [Vorplanung der Woche](#vorplanung-der-woche) |
| `[watch]` `notify`, `speak` | Hintergrunddienst: Mitteilung nur mit Zahlen, zusätzlich vorlesen, siehe [Hintergrunddienst](#hintergrunddienst-kalenderwache) |
| `[asana]` `sync_minutes` | Abstand der Abgleiche des Asana-Spiegels im Hintergrunddienst (Standard 30, `0` = nur von Hand), siehe [Asana-Spiegel](#asana-spiegel) |
| `[asana]` `write_projects` | Projekte, in die [Asana steuern](#asana-steuern) schreiben darf; ohne Eintrag schreibt es nichts |
| `[documents]` `folders`, `exclude` | Dokumentordner für die Suche, siehe [Dokumentordner](#dokumentordner-sharepoint-und-onedrive) |
| `[search]` `embeddings` | Embedding-Modell für die Suche nach Bedeutung, siehe [Suche](#suche) |
| `[messages]` `form` | Anrede in den Entwürfen des [Nachrichten-Agenten](#nachrichten-agent), `du` oder `Sie` |
| `[voice]` `enabled`, `model`, `speed`, `speaker`, `voice` | Sprachausgabe, siehe [Stimme anpassen](#stimme-anpassen) |
| `[listen]` `enabled`, `model`, `language` | Spracheingabe, siehe [Gesprochene Antwort](#gesprochene-antwort) |
| `[klarheit]` `katalog`, `audio_tage`, `transkript_tage` | Klarheitstool: Fundort des Methodik-Katalogs (leer: `~/.config/local-agents/klarheit-katalog.toml`) und Fristen in Tagen ab Anlage eines Laufs für Aufnahme und ganzen Lauf (Standard 14 und 90, höchstens 3650); danach löscht der nächste Aufruf von `klarheit`. Deutsche Schlüssel wie im Katalog; ein unbekannter Schlüssel ist ein Fehler. Siehe [Klarheitstool](#klarheitstool) |
| `[telegram]` `enabled`, `chat_id`, `ask_at` | Telegram-Kanal des Scrum Masters, siehe [Telegram (freiwillig)](#telegram-freiwillig); ohne Eintrag aus |
| `[models]` `<agent>` | Modell je Agent: Ollama-Name (mit Vorsilbe `ollama:NAME`, wenn er wie ein Anbieter aussieht) oder ein Modell außerhalb des Rechners (`openai:…`, `claude-abo:…`, `chatgpt-abo:…`, Name mit `-cloud`), Letzteres erst nach Freigabe; siehe [Modell je Agent](#modell-je-agent) und [Cloud-Modelle und Abos](#cloud-modelle-und-abos-freiwillig) |
| `[planning]` `skip` | Planungs-Agent: Stichwörter im Titel, für die keine Aufgabe entsteht |

Eine fehlerhafte Datei (unbekanntes Bundesland, falsches `kind`, doppelte `id`)
bricht den Lauf mit einer Meldung ab. Das gilt auch für ein unbekanntes
Stresslevel oder einen unbekannten Wochentag.

Jeder Agent kann das Profil auf zwei Arten nutzen:

- `Profile.describe()` liefert den Text für die Instruktionen, damit das Modell
  Rolle und Kontexte kennt.
- `Profile.classify(text, organizer, attendees)` ordnet etwas einem Kontext
  zu, anhand von Titel, Domain des Einladenden und Domains der Teilnehmer. Das
  macht der Code, nicht das Modell, damit die Zuordnung wiederholbar ist. Für
  Mails passt dieselbe Funktion: Absender statt Organisator.

Regeln der Zuordnung, in dieser Reihenfolge:

1. **Kunde:** Der Titel enthält ein Stichwort des Kunden, oder der Kunde lädt
   ein (Domain des Organisators).
2. **Intern:** Der Titel enthält ein internes Stichwort.
3. **`sonstig`:** keine Beteiligten (Blocker, Privates).
4. **Mehrheit der Teilnehmer:** Bei interner Einladung gilt der Termin nur als
   Kundentermin, wenn mindestens so viele Kunden- wie interne Adressen
   eingeladen sind. Einzelne Kundenadressen in einer internen Runde (etwa
   Kundenpostfächer von Kollegen im Company Call) ändern nichts.
5. **`extern`:** ein fremder Organisator oder überwiegend fremde Domains, die
   noch keinem Kontext zugeordnet sind.

Der Kalender-Agent markiert damit jeden Termin, etwa `[Kunde ACME]` oder
`[Intern (Beispiel GmbH)]`, und kann über den Parameter `context` von `list_events`
filtern:

```bash
.venv/bin/python -m local_agents.calendar_agent "Welche Kundentermine habe ich nächste Woche?"
.venv/bin/python -m local_agents.calendar_agent "Was steht intern an?"
```

### Standort und Feiertage

Feiertagskalender zeigen alle deutschen Feiertage, auch solche, die nur in
einzelnen Bundesländern gelten. Mit `state = "HE"` unter `[person]` (Kürzel des
Bundeslands) blendet der Kalender-Agent alle Einträge aus Feiertagskalendern
aus, die am Arbeitsort kein gesetzlicher Feiertag sind: Der Buß- und Bettag
(nur Sachsen) und Gedenktage wie der Totensonntag tauchen für Hessen gar nicht
erst auf. Als Feiertagskalender gilt jeder Kalender, dessen Name „Feiertag"
oder „Holiday" enthält.

Feiertage, die am Arbeitsort gelten, bleiben stehen und sind als
`gesetzlicher Feiertag in Hessen, arbeitsfrei` markiert. Liegen an so einem Tag
Termine, steht unter der Zusammenfassung ein Feiertagshinweis: „Do 04.06.:
Fronleichnam ist in Hessen gesetzlicher Feiertag (arbeitsfrei), trotzdem 2
Termine eingetragen."

`local_agents/holidays.py` berechnet die Feiertage je Bundesland ohne Netz.
Feiertage, die nur in einzelnen Gemeinden gelten, sind vereinfacht: Mariä
Himmelfahrt zählt für ganz Bayern, Fronleichnam nicht für Sachsen und
Thüringen, das Augsburger Friedensfest gar nicht. Führen zwei
Feiertagskalender denselben Tag, erscheint der Feiertag nur einmal. Ohne
`state` bleiben alle Einträge sichtbar, mit dem Vermerk, wo sie gelten.

### Stresslevel und Kundentag: Verschiebevorschläge

Unter der Zusammenfassung nennt der Kalender-Agent interne Termine, die dem
Kundenprojekt weichen könnten. Zwei Angaben im Kundenkontext steuern das:

```toml
[[contexts]]
id = "kunde-acme"
kind = "kunde"
stress = "mittel"       # niedrig, mittel oder hoch
onsite_days = ["Mi"]    # Tage beim Kunden
```

- **Kundentag (`onsite_days`):** Alle internen Termine an diesem Wochentag
  werden zum Verschieben vorgeschlagen, unabhängig vom Stresslevel.
- **Stresslevel (`stress`):** An den übrigen Tagen zählen interne Blöcke, also
  interne Termine am Stück mit höchstens 30 Minuten Pause dazwischen.

| `stress` | Vorschlag an Tagen ohne Kundentag |
|---|---|
| `niedrig` oder leer | keiner |
| `mittel` | Blöcke aus mindestens 2 Terminen, die zusammen mindestens 2 Stunden belegen |
| `hoch` | jeder Block ab 1 Stunde, auch ein einzelner Termin |

Bei mehreren Kunden gilt das höchste Stresslevel. Termine mit mehr als 10
Eingeladenen sind als „große Runde, eher aussetzen" markiert, weil man sie kaum
selbst verschieben kann. Doppelt eingetragene Termine erscheinen einmal.
Kundentermine werden nie vorgeschlagen, und bei einer Frage nur nach
Kundenterminen entfällt der Abschnitt. Beispiel:

```text
**Verschiebevorschläge**
- Mi 18.11. ist Kundentag (Kunde ACME), 2 interne Termine verschieben:
  - 10:15-11:00 Brainstorming
  - 12:45-14:00 Firmenrunde (große Runde mit 80 Eingeladenen, eher aussetzen)
- Do 19.11.: interner Block 09:00-11:00 (2 interne Termine, 120 Min) verschieben, weil das Stresslevel bei Kunde ACME mittel ist:
  - 09:00-10:00 Team
  - 10:15-11:00 Planung
```

Die Schwellen stehen in `BLOCK_RULES`, `MAX_GAP` und `LARGE_ROUND` in
`local_agents/planning.py`.

Von den Beteiligten liest der Agent nur die Mail-Domains, keine Namen. Ein
neuer Kunde ist ein weiterer `[[contexts]]`-Block im Profil.

## Kontextfenster

Die Agenten rechnen mit 16K Tokens Kontext. Ollama lädt ein Modell aber mit
einem Fenster, das es selbst aus dem freien Speicher ableitet; gemessen wurden
4096 und rund 8000 Tokens. Was darüber hinausgeht, schneidet Ollama
stillschweigend ab: Der Agent antwortet dann auf einen Auftrag, dem das Ende
fehlt, ohne dass ein Fehler erscheint.

```bash
.venv/bin/python -m local_agents.context_window                      # Stand je Modell aus dem Profil
.venv/bin/python -m local_agents.context_window einrichten           # Variante des Standardmodells mit 16K
.venv/bin/python -m local_agents.context_window einrichten <modell>  # Variante eines bestimmten Modells
.venv/bin/python -m local_agents.context_window entfernen <variante>
```

```text
! gpt-oss:20b (Standard): Kontext nicht festgelegt, Ollama wählt selbst (weniger als 16384 gemessen)
✓ gpt-oss:20b-ctx16k (Standard): Kontext fest auf 16384 Tokens
```

Es gibt zwei Wege zu 16K:

- **Je Modell (empfohlen):** `einrichten` legt eine Variante an, in der das
  Fenster feststeht, etwa `gpt-oss:20b-ctx16k`. Sie teilt sich die Gewichte
  mit dem Original und belegt keinen weiteren Plattenplatz. Benutzt wird sie,
  sobald sie im Profil unter `[models]` steht; der Befehl nennt die Zeilen.
  So bekommt nur das Modell das größere Fenster, das es verträgt.
- **Für alle Modelle:** Ollama mit `OLLAMA_CONTEXT_LENGTH=16384` starten. Das
  gilt dann auch für große Modelle, die schon ohne das an der Speichergrenze
  laufen.

Modelle außerhalb des Rechners (Anbieter, Ollama Cloud, ein Ollama auf einem
anderen Rechner) lässt der Befehl aus und nennt sie nur; ihr Fenster legt der
Anbieter fest. Die Agenten lesen es dann aus dem Modellprofil von Pydantic AI
(bei `openai:gpt-5-mini` 400 000 Tokens), ein genanntes Dokument geht dann wie
bei einem lokalen 16K-Modell mit bis zu 24 000 Zeichen hinaus.

Ein Eintrag wie `ollama:mistral:7b` gilt als das Ollama-Modell `mistral:7b`.
Hinter `einrichten` steht immer ein Ollama-Name, mit oder ohne `ollama:`; die
Zeile fürs Profil nennt der Befehl dann, wo nötig, mit Vorsilbe, etwa
`ollama:mistral:7b-ctx16k`.

Je Anfrage lässt sich das Fenster nicht setzen: Die OpenAI-kompatible
Schnittstelle, über die die Agenten mit Ollama sprechen, übergeht die Angabe
(geprüft mit Ollama 0.40), und ein Modell, das über die andere Schnittstelle
mit 16K geladen wurde, lädt Ollama bei der nächsten Anfrage wieder mit dem
eigenen Wert.

Ein größeres Fenster braucht mehr Speicher. Bei `gpt-oss:20b` blieb die
Anzeige von `ollama ps` bei 12 GB; für `qwen3.8:27b-mlx`, das auf einem Rechner
mit 24 GB schon zweimal am Speicher gescheitert ist, ist es nicht erprobt.

## Modell-Einstellungen

Alle Agenten laufen mit niedrigem Reasoning-Aufwand (`MODEL_SETTINGS` in
`local_agents/agent.py`). Mit der Standardeinstellung schrieb `gpt-oss:20b` in
1 von 3 Läufen englische Zwischenüberlegungen in die Antwort und brauchte
31–61 s statt rund 18 s.

Was verlässlich sein muss, entscheidet der Code und nicht das Modell:
Zeitraum der nächsten Woche, Zuordnung zu Kontexten und Auswahl der Feiertage.
Feiertagshinweise und Verschiebevorschläge formuliert der Code und druckt sie
unverändert unter die Antwort; das Modell bekommt sie gar nicht zu sehen, weil
es sie beim Wiedergeben veränderte (z. B. „eher aussetzen" an einem falschen
Termin). Das Modell formuliert nur die Zusammenfassung; deren Aufbau (Liste
oder Tabelle) schwankt von Lauf zu Lauf.

Dasselbe gilt für die neueren Bausteine:

| Aufgabe | Wer entscheidet |
|---|---|
| Welche Aufgaben entstehen, mit welchem Datum | Code |
| Text der gesprochenen Kurzfassung | Code (Satzbausteine); vom Modell geschrieben hatte er Grammatikfehler und eine erfundene Uhrzeit |
| Ob eine Antwort Zustimmung ist | Code |
| Welche Aufgaben eine Antwort meint, welche neu dazukommen | Modell; der Code prüft die Nummern und nennt jede Änderung |
| Welche Aufgabe als Nächstes dran ist | Code |
| Ein, zwei Sätze des Status-Agenten dazu | Modell; es sieht nur diese eine Aufgabe |
| Welcher Agent die nächste Aufgabe bekommt | Code (Orchestrierung) |
| Art eines Termins | Modell, aus einem festen Katalog; der Code prüft die Auswahl |
| Zweck und übliche Beiträge der Terminart | Code (Katalog) |
| Ergebnisse, die dem Nutzer für den Termin helfen | Modell; nicht geprüft, als Vorschlag zu lesen |
| Welche Abschnitte einer Datei Stories sind | Code (Kürzel), sonst Modell auf der Überschriftenliste; korrigierbar im Index |
| Zu welcher Story eine Bemerkung gehört, für welches Daily | Code, wenn Kürzel und Tag wörtlich genannt sind; sonst Modell, vom Code geprüft |

Der Name des Organisators eines Termins geht an das Modell, wenn es eine
Antwort auswertet oder der Status-Agent eine Nachricht-Aufgabe nennt; außerhalb
des Rechners nur, wenn du für `rueckmeldung` bzw. `status` ein Modell
außerhalb freigibst.

## Messen

### Zwei Ollama-Modelle quantitativ vergleichen

Der gepaarte Vergleich testet dieselben Fälle mit beiden Modellen. Der Bericht
zeigt pro Disziplin bestandene Versuche, Laufzeit und die Differenz in
Prozentpunkten. Rohdaten und Einzelbewertungen bleiben für eine Fehleranalyse
erhalten. Der erste Vergleich verwendet drei zufällig gezogene Fälle pro
Disziplin und zwei Versuche je Modell und Fall.

```sh
.venv/bin/python -m local_agents.research gpt-oss:20b deepseek-r1:14b --out research/mein-vergleich --cases 3 --repeats 2
.venv/bin/python -m local_agents.research_report research/mein-vergleich
```

Die erste Zeile führt die Agenten lokal gegen Ollama aus. Nach einer Unterbrechung
setzt derselbe Befehl am ersten fehlenden Versuch an. Die zweite Zeile liest die
gespeicherten Ergebnisse offline. Modellnamen lassen sich durch andere installierte
Tags aus `ollama list` ersetzen. Für einen neuen Vergleich ein neues
Ausgabeverzeichnis wählen. Ohne `--cases` laufen alle versionierten Fälle der
gewählten Disziplinen, standardmäßig dreimal. Mit `--agent status termin` lässt
sich die Fragestellung auf diese zwei Agenten beschränken. Es gelten die unten
beschriebenen Installationsvoraussetzungen für die Evals.

[Gemessener Vergleich auf dem M4 Pro](research/vergleich-01/bericht.md) ·
[Versuchsdesign, Interpretation und Fehleranalyse](docs/modellvergleich.md)


Die Tests unter `tests/` prüfen den Code mit einem geskripteten Modell. Ob das
echte lokale Modell richtig antwortet, misst `evals.py`: Es lässt einen Agenten
gegen feste Fälle laufen, bei denen die richtige Antwort bekannt ist. Weil das
Modell nicht jedes Mal gleich antwortet, läuft jeder Fall mehrfach, und das
Ergebnis ist eine Quote.

Das Programm baut auf [pydantic-evals](https://ai.pydantic.dev/evals/) auf
(Dateiformat der Fälle, wiederholtes Ausführen, Fortschrittsanzeige). Mit
einem lokalen Modell läuft es ohne Cloud-Dienst. Installation:
`.venv/bin/pip install -e '.[evals]'`.

`--modell` nimmt dieselben Namen wie `[models]` im Profil, auch mit Vorsilbe
(`--modell openai:gpt-5-mini`). Läuft das Modell außerhalb des Rechners, misst
das Programm nur mit den erfundenen Fällen aus `evals/`, nie mit den echten aus
dem privaten Ordner. Eine Freigabe braucht das Messen nicht, wohl aber den
Schlüssel; Hinweis und Protokoll gelten wie sonst. Für die Suche nennt
`--modell` das Embedding-Modell, und das muss lokal sein.

```bash
.venv/bin/python -m local_agents.evals                    # alle Agenten mit Fällen
.venv/bin/python -m local_agents.evals scrum_master       # nur dieser Agent
.venv/bin/python -m local_agents.evals status termin      # mehrere Agenten
.venv/bin/python -m local_agents.evals --laeufe 10        # jeden Fall zehnmal (Standard 5)
.venv/bin/python -m local_agents.evals --modell qwen3.5:9b-q8_0
.venv/bin/python -m local_agents.evals --fall Daily       # nur Fälle mit "Daily" im Namen
.venv/bin/python -m local_agents.evals --liste            # Fälle zeigen, nichts ausführen
.venv/bin/python -m local_agents.evals --schema           # Schema-Dateien neu schreiben
.venv/bin/python -m local_agents.evals merke status       # einen echten Fall festhalten, siehe unten
```

Ollama muss laufen; im Terminal zeigt ein Balken den Fortschritt. Scrum Master
und Rückmeldung zusammen (28 Fälle, je fünfmal) dauern mit `gpt-oss:20b` knapp
fünf Minuten, mit `qwen3.8:27b-mlx` 25 Minuten. Für Status-Agent, Termin-Agent
und Story-Erkennung gibt es noch keine gemessene Dauer; der Termin-Agent
denkt länger nach und braucht je Lauf am meisten. Eine volle Messung aller
Agenten mit einem großen Modell lohnt deshalb je Agent einzeln oder mit
`--laeufe 2`. Antwortet der Modellserver in einem Lauf nicht (abgestürzt, nicht
erreichbar, Zeitlimit, gedrosselt, Kontingent leer, Schlüssel abgelehnt), meldet
das Programm die Messung als unvollständig und hält sie nicht fest. Ein Modellaufruf, der länger als zwei Minuten hängt (Termin-Agent:
fünf), zählt als gescheiterter Lauf. Das Programm endet mit 1, wenn ein Fall
nicht in jedem Lauf besteht.

```text
scrum_master · gpt-oss:20b · Ausgabe tool · 5 Läufe je Fall · Stand 96a63e7
  ✓ 5/5    2.0 s  Kürzel und schlichter Text
  ~ 3/5    3.4 s  Bitte weglassen, Inhalt behalten
        Lauf 2: IM-1: „schreib bitte“ gehört nicht in den Text
          Modell: {"remarks":[{"text":"Schreib bitte rein, dass IM-1 ...","story":"IM-1","daily":null}]}
Fälle immer bestanden: 14 von 16 · Läufe bestanden: 75 von 80 · Dauer 3:04 min
Gegenüber dem letzten Lauf (18.11.2026 10:42, Stand 96a63e7):
  schlechter: Bitte weglassen, Inhalt behalten (4/5 → 3/5)
```

`✓` heißt in jedem Lauf bestanden, `~` manchmal, `✗` nie. Bei einem
gescheiterten Lauf steht unter „Modell" wörtlich, was das Modell geantwortet
hat. Daran ist zu sehen, ob das Modell oder der Code danach den Fehler macht.

Gemessen wird der ganze Weg einer Eingabe, also Modell und Code zusammen.
Geprüft wird mit Code am Endzustand, nicht mit einem zweiten Modell:

| Agent | Prüfer | Geprüft wird |
|---|---|---|
| `scrum_master` | `Bemerkungen` | Zahl der Bemerkungen, zugeordnete Story, Daily-Datum, Angaben im Text, zurückgenommene Vermerke |
| `rueckmeldung` | `Aufgaben` | herausgenommene Aufgaben (genau diese), neue Aufgaben mit Fälligkeit, Rückfrage bei Unklarem |
| `status` | `Status` | die Sätze des Modells nennen die Aufgabe, die dran ist, und keine andere; keine Zahl, die nicht in der Eingabe steht; kein „du musst" |
| `termin` | `Terminart` | die erkannte Terminart; das Modell hat selbst geantwortet (kein Rückfall auf den Katalog); Zahl der Ergebnisse |
| `stories` | `Stories` | welche Überschriften eines Dokuments das Modell als Stories erkennt, ohne Hilfe durch Kürzel |
| `nachricht` | `Nachricht` | das Modell schreibt den Entwurf selbst (kein Rückfall auf die Vorlage); die Selbstprüfung findet nichts; verlangte und verbotene Wendungen (kein Kundenname, Absage klingt wie eine Absage, gemerkte Vorgabe eingehalten) |

Nicht gemessen werden die Ergebnisliste des Termin-Agenten (es gibt keine
eindeutig richtige Antwort; geprüft wird nur ihre Länge), die freien Texte von
Kalender- und Asana-Agent, der Planungs-Agent (dort entscheidet der Code) und
die Spracheingabe.

### Schwankung beachten

Zwei Messläufe mit demselben Modell und demselben Code unterscheiden sich um
einige Läufe (beim Scrum Master gemessen: 75 und 79 von 80). Ein Unterschied
in dieser Größe zwischen zwei Einstellungen sagt deshalb nichts. Wer zwei
Modelle oder Einstellungen vergleichen will, misst jede mehrmals oder mit
`--laeufe 10` und mehr.

### Fälle

Fälle stehen als YAML-Dateien im Format von pydantic-evals an zwei Orten.
Beide werden gelesen; der Dateiname beginnt mit dem Namen des Agenten
(`scrum_master.yaml`, `scrum_master-alltag.yaml`):

- `evals/` im Repo: erfundene Fälle.
- `~/.local/share/local-agents/evals/` (anderer Ort: `LOCAL_AGENTS_EVALS`):
  echte Fälle aus dem Alltag. Sie enthalten Story-Inhalte und Termintitel und
  bleiben deshalb außerhalb des Repos.

Die Suche (`suche.yaml`) wird ohne Sprachmodell gemessen, also mit einem Lauf
je Fall und in Sekundenbruchteilen. Die Beispieldokumente dazu liegen in
`evals/suche_vault/`.

```bash
.venv/bin/python -m local_agents.evals suche                   # nur Wortsuche; läuft auch in den Tests mit
.venv/bin/python -m local_agents.evals suche --modell bge-m3   # mit Bedeutungssuche
```

Drei Fälle, deren Name mit „Grenze der Wortsuche" beginnt, scheitern ohne
Embedding-Modell mit Absicht. Stand 2026-11-20: Wortsuche 18 von 21,
mit `bge-m3` 21 von 21.

Geht im Alltag etwas schief, wird daraus zuerst ein Fall und dann die
Korrektur. So wächst die Sammlung an den Stellen, an denen das Modell wirklich
Fehler macht.

Die Umgebung eines Falls (das „heute" und die Stories oder Aufgaben) steht
beim ersten Fall einer Datei und wird mit einem YAML-Anker wiederverwendet.
Für den Scrum Master:

```yaml
# yaml-language-server: $schema=scrum_master_schema.json
name: scrum_master
cases:
- name: "Datum bleibt im Text, kein Daily erfunden"
  inputs:
    umgebung: &umgebung
      heute: 2026-11-16            # Wochentage und "morgen" beziehen sich darauf
      stories:                     # die Stories, die der Agent kennt
      - {kuerzel: "QG-3", titel: "Freigabe der Schnittstelle", feature: "Bestellimport"}
      # statt stories geht auch ein Ordner: stories_dir: "~/pfad/zu/stories"
    vorher: []                     # frühere Antworten derselben Runde, ungeprüft
    eingabe: "Bei QG-3 warten wir bis 24.11. auf die Freigabe"
  evaluators:
  - Bemerkungen:
      entfernt: 0                  # so viele Vermerke sind danach zurückgenommen
      erwartet:                    # je erwarteter Bemerkung ein Eintrag
      - story: "QG-3"              # Kürzel, sonst Name; "" = keiner Story zugeordnet
        daily: false               # false = ohne Daily-Bezug, sonst ein Datum
        enthaelt: ["24.11."]       # muss im Text stehen
        enthaelt_nicht: []         # darf nicht im Text stehen
- name: "Nichts Neues vermerkt nichts"
  inputs:
    umgebung: *umgebung            # dieselbe Umgebung wie oben
    eingabe: "nein, nichts Neues"
  evaluators:
  - Bemerkungen                    # ohne Angaben: keine Bemerkung, nichts entfernt
```

Für die Rückmeldung auf den Plan:

```yaml
# yaml-language-server: $schema=rueckmeldung_schema.json
name: rueckmeldung
cases:
- name: "Herausnehmen und ergänzen in einer Antwort"
  inputs:
    umgebung: &umgebung
      heute: 2026-11-20
      aufgaben:                    # bekommen die Nummern 1, 2, 3 ... in dieser Reihenfolge
      - {titel: "Vorbereitung: Daily (Mo 23.11. 09:00)", faellig: 2026-11-22}
    eingabe: "die Vorbereitung fürs Daily raus, dafür bis zum 25. die Demo aufsetzen"
  evaluators:
  - Aufgaben:
      raus: [1]                    # genau diese Nummern sind danach abgelehnt
      unklar: false                # ob der Agent etwas nicht verstanden meldet
      neu:                         # je erwarteter neuer Aufgabe ein Eintrag
      - {titel_enthaelt: "Demo", faellig: 2026-11-25}
```

Für die drei weiteren Agenten, je ein Fall:

```yaml
# status.yaml: Welche Aufgabe dran ist, bestimmt der Code; geprüft werden die Sätze des Modells.
- name: "Überfällige Aufgabe geht vor"
  inputs:
    umgebung:
      jetzt: 2026-11-16T09:00:00
      aufgaben:                    # Nummern 1, 2, 3 ... in dieser Reihenfolge
      - {titel: "Vorbereitung: Jour fixe (Di 17.11. 14:00)", faellig: 2026-11-16, termin: 2026-11-17T14:00:00}
      - {titel: "Vorbereitung: Kundenworkshop (Mo 16.11. 13:00)", faellig: 2026-11-15, termin: 2026-11-16T13:00:00}
    # eingabe: "Womit soll ich anfangen?"   (ohne Angabe die Standardfrage)
  evaluators:
  - Status:
      naechste: 2                  # Nummer der Aufgabe, die dran ist; "keine" = nichts steht an
      nennt: ["Kundenworkshop"]    # muss in der Antwort stehen
      nennt_nicht: ["Jour fixe"]   # darf nicht in der Antwort stehen

# termin.yaml: ids der Terminarten stehen in local_agents/meeting_types.py
- name: "Bericht an die Leitung ohne Stichwort"
  inputs:
    umgebung: {rolle_intern: "Teamleiter", rolle_kunde: "Solution Architect"}
    titel: "Quartalsbericht an die Geschäftsführung"
    beginn: 2026-11-24T14:00:00
    minuten: 60
    eingeladene: 9
    kontext: intern                # intern oder kunde
  evaluators:
  - Terminart: {art: [steuerung, praesentation]}   # eine id oder mehrere vertretbare

# stories.yaml: ein Dokument als Text (markdown: |) oder als Datei
- name: "Datei mit Kürzeln, dem Modell ohne Kürzel gezeigt"
  inputs: {datei: "tests/data/feature_beispiel.md", ohne_kuerzel: true}
  evaluators:
  - Stories: {wie_regel: true}     # erwartet, was die Regel an den Kürzeln erkennt;
                                   # sonst erwartet: ["Überschrift A", "Überschrift B"]
```

Angaben, die fehlen, werden nicht geprüft; die Zahl der Bemerkungen, `raus` und
die Zahl neuer Aufgaben werden immer geprüft. Unbekannte Schlüssel (etwa ein
Tippfehler wie `dayli`) sind ein Fehler beim Laden. Die Schema-Dateien
`evals/*_schema.json` lassen den Editor die Falldateien prüfen; nach einer
Änderung an Eingaben oder Prüfern schreibt `--schema` sie neu (ein Test
erinnert daran).

### Echte Fälle festhalten

Die Fälle im Repo sind erfunden. Aussagekräftig wird die Messung mit Fällen
aus dem Alltag, vor allem mit solchen, bei denen ein Agent danebenlag. `merke`
legt einen solchen Fall im privaten Ordner ab, in `<agent>-alltag.yaml`:

```bash
.venv/bin/python -m local_agents.evals merke scrum_master              # die letzte Antwort an den Scrum Master
.venv/bin/python -m local_agents.evals merke scrum_master "Wortlaut"   # eine bestimmte Antwort
.venv/bin/python -m local_agents.evals merke rueckmeldung "Wortlaut"   # eine Antwort auf den Plan, mit den jetzt offenen Aufgaben
.venv/bin/python -m local_agents.evals merke status                    # die jetzt offenen Aufgaben zur jetzigen Uhrzeit
.venv/bin/python -m local_agents.evals merke termin 12                 # der Termin hinter Aufgabe #12
.venv/bin/python -m local_agents.evals merke stories ~/pfad/feature.md # eine Datei mit Stories
.venv/bin/python -m local_agents.evals merke nachricht 18              # die Verschiebe-Aufgabe #18 mit ihrem Termin
.venv/bin/python -m local_agents.evals merke suche "Frage"             # eine Suchanfrage gegen deinen echten Bestand
.venv/bin/python -m local_agents.evals merke fragen "Frage"            # eine Frage an den Gesprächs-Agenten, echter Bestand
```

Als Erwartung steht im Fall zunächst, was der Agent tatsächlich getan hat
(vermerkte Bemerkungen, erkannte Terminart). War das falsch, trägst du in der
Datei ein, was richtig gewesen wäre; erst dann misst der Fall etwas. Bei
`rueckmeldung` und `status` ist die Erwartung leer bzw. nur die Aufgabennummer
und wird von Hand ergänzt (`raus`, `neu`, `nennt`). Die Dateien enthalten
Termintitel und Story-Inhalte und bleiben außerhalb des Repos.

### Ergebnisse und Vergleich

Jeder vollständige Messlauf wird als Zeile in
`~/.local/share/local-agents/evals/ergebnisse.jsonl` festgehalten: Zeit, Agent,
Modell, Ausgabeart, Code-Stand (Commit, mit `+` bei ungespeicherten Änderungen)
und je Fall die bestandenen Läufe. Die Ausgabe vergleicht mit dem letzten Lauf
desselben Agenten mit demselben Modell und derselben Ausgabeart. Läufe mit
`--fall` werden nicht festgehalten, weil sie nur einen Teil der Fälle messen.
Den Verlauf führt das Programm selbst; pydantic-evals vergleicht Berichte nur
innerhalb eines Programmlaufs.

### Ausgabeart

Agenten mit festem Antwortschema (Scrum Master, Rückmeldung, Termin-Agent,
Story-Erkennung) können ihre Antwort auf zwei Arten abgeben:

| `LOCAL_AGENTS_OUTPUT` | Bedeutung |
|---|---|
| `tool` (Standard) | Das Modell ruft ein Ausgabe-Werkzeug auf. |
| `native` | Ollama erzwingt das Schema beim Erzeugen der Antwort. |

Gemessen mit `gpt-oss:20b` gibt es keinen Unterschied, der über die Schwankung
hinausgeht (Zahlen unter „Stand"). Zum Nachmessen:
`LOCAL_AGENTS_OUTPUT=native .venv/bin/python -m local_agents.evals`.

Grenzen: Mit einem guten Dutzend Fällen je Agent zeigt die Messung Rückschritte
und grobe Unterschiede zwischen Modellen, keine feinen. Die Fälle für
Terminarten ohne Stichwort im Titel sind noch nicht gegen ein echtes Modell
gelaufen (Abbruch durch Speichermangel).

## Stand

- Tests mit geskriptetem Modell: bestanden.
- Lauf gegen `gpt-oss:20b`: durchgeführt (2026-11-14). Der Agent ruft
  `read_file` auf und fasst die README im Kern richtig zusammen; Details
  gibt er teils ungenau wieder (z. B. „16 KB" statt 16K Tokens).
- Kalender-Agent gegen `gpt-oss:20b`: läuft durch (2026-11-14, 20 Termine,
  ca. 25 s). Zusammenfassung manuell geprüft: funktioniert gut.
- Profil und Kontextfilter gegen `gpt-oss:20b`: laufen durch (2026-11-14),
  Ausgabe manuell geprüft. Die Zuordnung wurde danach verfeinert (Organisator
  und Mehrheit der Teilnehmer), weil einzelne Kundenadressen interne Termine
  zu Kundenterminen machten.
- Feiertage je Bundesland gegen `gpt-oss:20b`: Für Hessen erscheinen Buß- und
  Bettag und Totensonntag nicht mehr (2026-11-14, 4 Läufe).
- Verschiebevorschläge gegen `gpt-oss:20b`: erscheinen wortgleich unter der
  Zusammenfassung (2026-11-14, 2 Läufe). Ob die Schwellen im Alltag passen, ist
  noch nicht erprobt.
- Asana-Agent gegen das echte Asana und `gpt-oss:20b`: läuft durch
  (2026-11-14). Die Suche fand in 14 Tagen 9 gefolgte Aufgaben und darin 1
  Erwähnung; der Posteingang der Asana-API (16 Benachrichtigungen) enthielt im
  selben Zeitraum ebenfalls genau 1 Erwähnung.
- Planungs-Agent gegen echten Kalender und `gpt-oss:20b`: legt für die Woche
  16.–22.11.2026 16 Aufgaben an; ein zweiter Lauf meldet 16 unverändert
  (2026-11-14).
- Rückmeldung auf den Plan mit `gpt-oss:20b` gegen eine Kopie der echten
  Datenbank (2026-11-15): sieben verschiedene getippte Antworten, darunter
  „alle Vorbereitungen für Montag raus" und eine absichtlich unklare, je 1 bis
  10 Sekunden. Sechs wurden auf Anhieb richtig umgesetzt; bei „bis Dienstag"
  fehlte zuerst das Datum, nach geschärften Vorgaben stimmte es. Der Dialog im
  Terminal (getippte Antwort) ist vom Nutzer von Hand erprobt.
- Spracheingabe (`listen.py`): vom Nutzer mit Mikrofon und Whisper
  (`large-v3-turbo`) erprobt, die Erkennung funktioniert (2026-11-15). Die
  Schwellen für Sprechbeginn und Stille sind gewählt, nicht in lauter Umgebung
  erprobt; die automatischen Tests stellen die Aufnahme nach.
- Status-Agent gegen die echte Datenbank und `gpt-oss:20b` (2026-11-15):
  nennt in 3–8 s die dringendste Aufgabe; zwei Läufe hintereinander nannten
  dieselbe. Die Sätze des Modells stimmten inhaltlich, einmal schrieb es
  „Naechste" ohne Umlaut. Modellvergleich mit Qwen: Abschnitt
  [Modell je Agent](#modell-je-agent).
- Kalenderabgleich gegen den echten Kalender und eine Kopie der echten
  Datenbank (2026-11-16): erkannte einen von Mittwoch auf den folgenden Montag
  verschobenen Termin (Vorbereitung blieb, die Nachricht zum Verschieben wurde
  verworfen) und einen abgesagten (beide Aufgaben verworfen); ein zweiter Lauf
  änderte nichts. Verschobene Vorkommen von Serien und verlegte Serien sind
  nur in den automatischen Tests nachgestellt.
- Kalenderwache (2026-11-16): Start im Vordergrund gegen eine Kopie der
  Datenbank geprüft; ein von `launchd` gestarteter Python-Prozess bekam die
  Kalenderfreigabe. Der eingerichtete Hintergrunddienst ist vom Nutzer von
  Hand erprobt (Termin anlegen, verschieben, löschen) und hat funktioniert.
  Verhalten nach Ruhezustand und Neuanmeldung ist nicht erprobt.
- Robustheit der Kalenderwache (2026-11-28): Netzfehler beim Asana-Abgleich,
  verlorener Kalenderzugriff mit Neustart, Asana ohne Kalender und Aufwachen
  aus dem Ruhezustand sind mit nachgestellter Uhr, nachgestelltem Kalender
  und nachgestelltem Asana getestet, nicht am echten Dienst. Dass ein
  Python-Prozess ohne eigenen Autorelease-Pool autoreleaste
  Objective-C-Objekte nie freigibt, ist mit PyObjC 13 an Foundation-Objekten
  nachgeprüft, nicht an EventKit. Ob das den Kalenderzugriff blockiert hat,
  zeigt erst der Dauerbetrieb nach `watch einrichten`. Im Protokoll auf
  Zeilen „Kalender gestört" (mit Freigabestatus) und „Kalenderzugriff
  verloren" achten, auch mit dem Grund „Der Kalender liefert keine Termine".
  Bleiben sie über Wochen aus, haben Pool oder Statusprüfung die Störung
  behoben; welches von beiden, bleibt offen.
- Frische je Quelle, `watch status` und Vorplanung im Dienst (2026-11-28):
  mit nachgestellter Uhr, nachgestelltem Kalender, nachgestelltem
  `launchctl` und Datenbanken im Temp-Ordner getestet, nicht am echten
  Dienst. Herzschlag, Frische und Vorplanung gelten erst nach einem
  `watch einrichten`; ob die erste Vorplanung am Freitag um 13:00 kommt und
  die Mitteilung erscheint, zeigt erst der Dauerbetrieb.
- Erste Messung mit `gpt-oss:20b`, erfundene Fälle, je drei Läufe (2026-11-16):
  - Scrum Master: 15 von 16 Fällen immer bestanden, 47 von 48 Läufen. Einmal
    blieb die Bitte („schreib bitte rein, dass") im Text der Bemerkung.
  - Rückmeldung auf den Plan: 9 von 12 Fällen immer bestanden, 30 von 36
    Läufen. Zwei Schwächen, beide noch nicht behoben: Bei „bis Dienstag" und
    „bis zum 25." stimmt die Fälligkeit der neuen Aufgabe nicht immer (einmal
    heute, einmal eine Woche zu spät), und eine unklare Antwort („das mit dem
    Dings passt mir nicht") führte in allen drei Läufen dazu, dass eine
    Aufgabe herausgenommen wurde, statt nachzufragen.
- Zweite Messung nach der Korrektur der Rückmeldung, je fünf Läufe
  (2026-11-16, `gpt-oss:20b`):
  - Rückmeldung auf den Plan: 57 von 60 Läufen. Das Fertig-bis-Datum rechnet
    jetzt der Code aus den Worten des Nutzers, und eine Aufgabe fliegt nur
    raus, wenn die Antwort sie erkennbar nennt. Die unklare Antwort führte in
    5 von 5 Läufen zur Rückfrage (vorher 0 von 3). Je ein Lauf scheiterte
    noch bei „bis Dienstag" (keine Aufgabe angelegt), bei „raus, dafür bis zum
    25." (heute statt 25.) und bei „beide Aufgaben zur Teamrunde" (nur eine
    herausgenommen).
  - Scrum Master, unverändert: 73 von 80 Läufen. Mit fünf Läufen zeigen sich
    Schwankungen, die drei Läufe verdeckt hatten: Die Bitte „schreib bitte
    rein, dass" blieb in 4 von 5 Läufen im Text, die Zuordnung über ein
    Stichwort aus dem Namen gelang in 3 von 5, der Satz mit zwei Stories in
    4 von 5. Noch nicht behoben.
- Ausgabeart `tool` gegen `native` mit `gpt-oss:20b`, je fünf Läufe
  (2026-11-18): Scrum Master 73 von 80 (`tool`) gegen 79 und 75 von 80
  (`native`, zwei Messläufe); Rückmeldung 57 von 60 gegen 57 und 56 von 60.
  Der Abstand zwischen den beiden `native`-Läufen ist so groß wie der zu
  `tool`, also kein belegter Unterschied. Der Standard bleibt `tool`.
- `qwen3.8:27b-mlx` (2026-11-18): besteht alle 28 Fälle in allen fünf Läufen
  (140 von 140), braucht dafür 25 statt knapp 5 Minuten. Zahlen und
  Speicherbedarf: Abschnitt [Modell je Agent](#modell-je-agent).
- Offene Schwächen mit `gpt-oss:20b` laut Messung (2026-11-18): Der Scrum Master lässt die Bitte
  („schreib bitte rein, dass") oft im Text und teilt einen Satz zu zwei
  Stories nicht immer auf; die Rückmeldung nimmt bei „beide Aufgaben zur
  Teamrunde" öfter nur eine heraus.
- Messung von Status-Agent, Terminart und Story-Erkennung mit beiden Modellen
  (2026-11-18, vom Nutzer ausgeführt); Zahlen im Abschnitt
  [Modell je Agent](#modell-je-agent). Was die Messung gefunden hat:
  - Status-Agent: Qwen rechnete die Zeit bis zum Termin selbst um und lag
    daneben („knapp 24 Stunden" bei 25) und leitete aus „Plan noch nicht
    abgesegnet" eine Behauptung ab. Seit der Auftrag Zeitangaben wörtlich
    verlangt und die Freigabe nicht mehr enthält: 45 von 45 statt 39 von 45.
  - Terminart mit Qwen: nach zehn bestandenen Läufen stürzte der Modellserver
    mit „Insufficient Memory" ab. Solche Messungen hält das Programm nicht
    mehr fest.
  - Story-Erkennung mit `gpt-oss:20b`: 19 von 25; die Abschnitte eines
    Protokolls gelten in 3 von 5 Läufen als Stories. Ohne Folgen, solange die
    Story-Dateien Kürzel haben, denn dann entscheidet die Regel.
- Der Befehl `merke` (2026-11-18): mit geskriptetem Modell getestet und gegen
  eine Kopie der echten Datenbank ausgeführt.
- Nachrichten-Agent (2026-11-19): gebaut und mit geskriptetem Modell
  getestet. Ein einzelner Lauf mit einem erfundenen Termin gegen
  `gpt-oss:20b` lieferte in 8 s einen Entwurf, an dem die Selbstprüfung nichts
  fand. Die neun Messfälle sind noch nicht gegen ein Modell gelaufen. Erster
  Lauf des Nutzers gegen die echte Datenbank: Der Agent schrieb einen Entwurf
  zu einem Termin vom Vortag und formulierte „ich möchte den Termin
  verschieben", obwohl der Empfänger eingeladen hatte. Beides ist behoben
  (kein Entwurf nach Terminbeginn; die Bitte an den Organisator wird geprüft),
  aber noch nicht erneut von Hand erprobt.
- Noch offen: weitere Agenten, die Aufgaben selbst erledigen; vom Nutzer ergänzte
  Aufgaben (`manuell`) erscheinen in `tasks` und beim Status-Agenten, aber
  nicht in der Planliste und der Kurzfassung des Planungs-Agenten.
- Termin-Agent mit `gpt-oss:20b` gegen eine Kopie der echten Datenbank
  (2026-11-15, 10 verschiedene Termine): Terminart bei den eindeutigen Titeln
  richtig (Daily, Sync, Brainstorming, Statusmeeting, großes Team-Meeting);
  bei mehrdeutigen schwankend (ein Zweiertermin einmal Jour fixe, einmal
  Einzelgespräch). Ergebnisse mit mittlerem Reasoning-Aufwand in 9–20 s und
  meist auf die Rolle bezogen, vereinzelt mit Vermutetem. Kette
  Status-Agent → Termin-Agent auf der echten Datenbank: rund 6 s, mit
  gespeicherter Einordnung rund 2 s.
- User Stories aus Markdown (`stories.py`, 2026-11-15): vier echte Dateien in
  vier Schreibweisen werden gelesen, zusammen 58 Stories, alle mit Story-Text
  und Schätzung, 57 mit Tabellen für Akzeptanzkriterien und Aufgaben (eine
  Story hat in der Datei keine). Geprüft über Zählungen, nicht über den
  Inhalt.
- Stories vom Modell erkennen lassen (`gpt-oss:20b`, 2026-11-15, dieselben
  vier Dateien, verglichen mit der Regel): mit Kürzeln in den Überschriften in
  zwei Läufen je Datei alle 58 Stories richtig, nichts zu viel. Mit entfernten
  Kürzeln, wie in einer Datei ohne Kürzel, 57 von 58 richtig, nichts zu viel,
  eine übersehen. Je Datei 1 bis 6 Sekunden. Dateien ganz anderer Machart
  (andere Autoren, andere Sprache) sind nicht erprobt.
- Noch nicht angebunden: Daily-Agent und Stand aus dem Projektwerkzeug.
- Scrum-Master-Agent mit `gpt-oss:20b` gegen die 58 echten Stories und eine
  Kopie der Datenbank (2026-11-15): Der erste Handtest des Nutzers
  scheiterte (Vermerk ungefragt einem Daily zugeordnet, Datum aus dem Text
  gestrichen, „entferne den Vermerk" selbst als Bemerkung gespeichert).
  Nach der Korrektur lief derselbe Ablauf mit drei weiteren Antworten zweimal
  richtig durch, je Antwort 1–5 s. Zuordnung über Stichworte ohne Kürzel
  (drei Fälle in einem früheren Lauf) plausibel, aber nicht gegen den Inhalt
  geprüft. Das Dialogfenster ist noch nicht von Hand erprobt; ein Zeitplan im
  Hintergrund fehlt.
- Telegram-Kanal (`telegram_bot.py`, 2026-11-15): nur mit nachgestellter
  Bot-API getestet. Gegen das echte Telegram noch nicht gelaufen, weil kein
  Bot-Token eingerichtet ist.
