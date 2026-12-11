# Stand und Fahrplan

Stand: 2026-12-11. Diese Seite beschreibt, was die Agenten heute können, wo
ihre Grenzen liegen und woran als Nächstes zu arbeiten ist. Wie die Bausteine
bedient werden, steht in der [README](../README.md). Was die Messung der
Agenten ergeben hat, steht in [messung-erkenntnisse.md](messung-erkenntnisse.md).

Die Seite ist eine Momentaufnahme. Wer einen Baustein ändert, der hier
beschrieben ist, zieht die betroffene Zeile nach und setzt das Datum oben neu.

## Bestand

Sechsundzwanzig Agenten und Bausteine lesen Kalender, Asana und Story-Dateien,
machen daraus Aufgaben und Notizen und sprechen mit dem Nutzer. Einer davon
erledigt selbst eine Aufgabe: Der Nachrichten-Agent schreibt den Entwurf zu
einer Verschiebe-Aufgabe. Seit 2026-11-28 führt ein Einstieg („Mein Tag") durch
den Tag, ein Hintergrunddienst hält Kalender und Asana-Spiegel ohne Modell
aktuell, und einzelne Agenten dürfen nach Freigabe ein Modell außerhalb des
Rechners nutzen. Seit 2026-12-10 gibt es die ersten zwei Stufen des
Klarheitstools, beide ohne Modell und ohne Miro: den Methodik-Katalog als
Datendatei und das Transkript einer Gesprächsaufnahme. Was davon nur mit Tests
geprüft ist, steht in den Grenzen.

| Baustein | Modul | Kann | Grenzen |
|---|---|---|---|
| Einstieg „Mein Tag" | `__main__.py`, `day.py`, `session.py` | `python -m local_agents` zeigt die Tagesansicht, nur aus Code: Termine heute, was jetzt dran ist, wartende Entwürfe, fällige Asana-Aufgaben, Notizen fürs Daily, die Hinweise „Woche nicht geplant" oder „Plan wartet auf Freigabe", eine Zeile zum Stand der Daten aus der Frische und eine zum Modell je Agent. Danach Aufgabe für Aufgabe als Karte: Entwurf mit derselben Freigabe wie beim Nachrichten-Agenten, Vorbereitung mit Einordnung, sonst erledigt, später oder ablehnen. Dazu `/plan`, `/aufgaben`, `/erledigt`, `/notizen`, `/asana` (ausgeführt nur nach `j`) und `/modell`; freier Text ist eine Frage an den Gesprächs-Agenten, mit Verlauf. Ein Modell fragt die Sitzung nur auf einen Tastendruck, ohne Terminal gibt sie keine Freigabe. `heute` zeigt nur die Ansicht | Einfache Eingabeschleife im Klartext, noch keine Textual-Oberfläche. Freier Text geht immer an das Gespräch, eine Weiterleitung an andere Agenten fehlt. „Später" überdauert keinen Neustart. Den Suchindex gleicht sie einmal je Sitzung ab. Kein Tagesabschluss zur Uhrzeit. Unbekannte Fehler erscheinen nur als „Unerwarteter Fehler", ein Sitzungsprotokoll fehlt. Nach `/asana` gleicht sie den Spiegel selbst ab, ohne Frische-Eintrag und ohne Sperre gegen den Dienst. Nur mit nachgestelltem Kalender, Modell und Eingaben getestet. |
| Kalender-Agent | `calendar_agent.py` | Fasst die Woche zusammen, ordnet Termine nach Kontext (intern/Kunde), kennt Feiertage, schlägt Verschiebungen vor | Liest nur Titel, Ort und Mail-Domains, keine Beschreibungen oder Anhänge. Schreibt nichts in den Kalender. |
| Asana-Agent | `asana_agent.py` | Findet Erwähnungen und gefolgte Aufgaben der letzten Tage | Nur lesend, nur Kommentar-Auszüge. Nicht mit der Aufgaben-Datenbank verbunden. |
| Planungs-Agent | `planner_agent.py` | Legt je Termin Vorbereitungs- und Verschiebe-Aufgaben mit Fälligkeit an, liest eine Kurzfassung vor, nimmt Rückmeldung an. Ohne Frage wählt der Code den Zeitraum (freitags bis sonntags die nächste Woche, montags bis donnerstags den Rest der laufenden, solange sie nicht ganz geplant ist) und plant ohne Modell (`plan_range`). Absegnen geht getrennt davon (`settle`): gleich nach dem Planen, später mit `planner_agent absegnen` oder mit `/plan` in „Mein Tag"; ein Ja braucht kein Modell. Der Hintergrunddienst plant die Woche freitags vor | Regeln sind fest im Code. Manuell ergänzte Aufgaben fehlen in Planliste und Kurzfassung. Jede nicht leere Antwort gilt als Freigabe, auch eine unklare. Warten mehrere Pläne, zeigt `absegnen` nur den frühesten. Ohne Frage kommentiert kein Modell den Plan mehr. |
| Kalenderabgleich und Kalenderwache | `sync.py`, `watch.py` | Halten die Datenbank vor jedem Lesen und im Hintergrund aktuell, erkennen verschobene, abgesagte und neue Termine. Seit 2026-11-28 läuft jeder Kalenderzugriff in einem eigenen Autorelease-Pool, die Freigabe wird nur noch gelesen statt jedes Mal angefragt, ein gestörter Kalender heilt sich mit neuem Zugriff und, als Dienst, mit einem Neustart (höchstens 3 in 6 Std); nach dem Aufwachen wird sofort abgeglichen. Mitteilungen nennen nur Zahlen | Serienfälle sind nur in Tests nachgestellt. Ruhezustand, Selbstheilung und Neustart sind nur mit nachgestellter Uhr und nachgestelltem Kalender getestet, nicht am echten Dienst; Neuanmeldung ist nicht erprobt. Ob Pool oder Statusprüfung die 106 Meldungen „Kein Zugriff" vom 17. bis 27.11. beheben, zeigt erst der Dauerbetrieb nach `watch einrichten`; das Speicherleck ist nur an Foundation-Objekten nachgeprüft, nicht an EventKit. Löscht jemand wirklich alle künftigen Termine, startet die Wache einmal unnötig neu. |
| Hintergrunddienst und Frische | `watch.py`, `triggers.py`, `freshness.py`, `db.py` | Hält Kalender und Asana-Spiegel ohne Modell aktuell und plant die nächste Woche vor (freitags ab 13:00, nachgeholt bis Montag 10:00), nur in der lokalen Datenbank. Netzfehler, Drosselung und kaputte Antworten von Asana beenden ihn nicht mehr (neuer Versuch nach 5, 10, 20 Minuten); Asana läuft auch ohne Kalender. Jede Minute ein Herzschlag; je Quelle und Schreiber (Dienst oder Terminal) steht der Stand in der Tabelle `freshness`. `watch status` zeigt ihn mit Exit 0, 1 oder 2, „Mein Tag" in einer Fußzeile. Alle Datenbanken im WAL-Modus: Dienst und Terminal greifen gleichzeitig zu, ein zweiter Schreiber wartet bis zu 10 s | Nur mit nachgestellter Uhr, nachgestelltem Kalender, Asana und `launchctl` getestet, nicht am echten Dienst. Herzschlag, Frische, Vorplanung und Selbstheilung greifen erst nach `watch einrichten`, das noch aussteht; bis dahin läuft der alte Stand weiter, samt Mitteilungen mit Termintiteln. Neuen Code nimmt der Dienst nur nach erneutem `einrichten` auf (kein Code-Stempel). Den Suchindex pflegt er nicht. Keine Sperre gegen eine zweite Wache und keine gegen gleichzeitige Abgleiche desselben Spiegels; nach einer Asana-Aktion fehlt der Frische-Eintrag. Kurz nach dem Aufwachen und selten während eines langen Asana-Abgleichs meldet `watch status` kurz Exit 2. |
| Status-Agent | `status_agent.py` | Nennt die eine Aufgabe, die jetzt dran ist; die Überschrift sagt, wenn ein Plan auf Freigabe wartet. `plan_state` liefert ohne Modell, ob die Woche ungeplant ist, ein Plan wartet oder alles abgesegnet ist, mit Zeitraum und Zahl offener Aufgaben; daraus lesen „Mein Tag" und die Fußzeile der Frische | Reihenfolge nur nach Fälligkeit, ohne Aufwand, Wichtigkeit oder freie Zeit im Kalender. Eine ungeplante Woche nennt die Überschrift bewusst nicht. |
| Nachrichten-Agent | `message_agent.py` | Schreibt den Entwurf der Nachricht zu einer Verschiebe-Aufgabe, prüft ihn selbst, legt ihn zur Freigabe vor und merkt sich Korrekturen als Vorgaben | Sendet nichts und schlägt keinen Ersatztermin vor. Noch nicht gegen ein Modell gemessen, Freigabe-Dialog nicht von Hand erprobt. Vorgaben gelten für alle Empfänger. |
| Termin-Agent und Orchestrierung | `meeting_agent.py`, `orchestrator.py` | Erkennt die Terminart (14 Typen) und nennt Ergebnisse, die dem Nutzer in seiner Rolle helfen | Rät aus Titel und Organisator. Die Ergebnisse schwanken zwischen Läufen, und niemand erarbeitet sie. |
| Story-Leser | `stories.py` | Liest User Stories aus Markdown unabhängig vom Aufbau der Dateien | Nur Markdown im Ordner, kein Anschluss an das Projektwerkzeug. Erkennt keine Änderungen zwischen zwei Ständen. |
| Scrum Master | `scrum_master.py`, `telegram_bot.py` | Vermerkt Bemerkungen je Story, auf Wunsch fürs nächste Daily, per Terminal, Dialog oder Telegram | Beantwortet keine Fragen. Ein Satz zu mehreren Stories landet ganz bei jeder. Der Daily-Bezug hängt an Stichwörtern. |
| Sprache | `voice.py`, `listen.py` | Vorlesen (Piper) und Zuhören (Whisper), beides lokal. Aufnahmedateien: siehe Transkript | Kein durchgehendes Gespräch, nur Frage und Antwort an einer Stelle im Planungs-Agenten. |
| Klarheitstool: Läufe | `klarheit.py` | `klarheit transkript <datei>` legt je Gespräch einen Lauf an: Pflichtangabe Einwilligung (am, durch, Form; im Terminal immer mit `j` bestätigt, auch wenn sie als Optionen dastehen; ohne Terminal nur als Optionen), Kunde im Terminal erfragt, Ordner mit Zeitstempel statt Kundenname. Vor dem Verschieben prüft er, ob die Datei Ton enthält (`afinfo`) bzw. das WebVTT lesbar ist; dann wird sie hinein verschoben und ihr Ursprung vermerkt, Fristen für Aufnahme und Transkript aus `[klarheit]` im Profil. Danach Transkription, bei Fehler oder Strg+C Status `fehler` mit Grund und Fortsetzen über die Lauf-id; ein anderer Aufruf, der den Lauf inzwischen fertig hat, wird nicht überschrieben. Jeder Aufruf löscht, was über der Frist ist, mit einer Zeile ohne Inhalt in `protokoll.jsonl`; ebenso `loeschen` (ganzer Lauf oder nur die Aufnahme, nach Bestätigung). `liste` zeigt Läufe, Grund bei `fehler` und was nicht fertig ist, `einrichten` prüft Whisper, VAD, `afconvert` und Katalog. Kein Modell, kein Netz | Nur mit Tests und synthetischen `say`-Aufnahmen geprüft (zuletzt 135 s mit 40 s Pause, Whisper `large-v3-turbo` mit VAD, 4 s); Eine echte Aufnahme (Sprachmemo, 39 s, ein Sprecher, vorgelesener Text, 2026-12-11): alle vier Sätze erkannt, aber „IT-“ in „IT-Abteilung“ fehlte still; die Prüfung erkennt so etwas nicht. Kein echtes Gespräch mit mehreren Stimmen, Dauer und Fehler bei 60 bis 90 Minuten nicht gemessen. Die Fragen im Terminal (Einwilligung, Kunde, Bestätigung beim Löschen) sind nur mit nachgestellten Eingaben getestet, nicht von Hand erprobt; das Löschen nach Frist nur mit Tests. Die Einwilligung ist eine Selbstauskunft. Gelöscht wird nur bei einem Aufruf, noch nicht durch den Dienst; Kopien außerhalb des Lauf-Ordners und die Shell-History löscht der Agent nicht. Keine Sprecherzuordnung und keine Abfrage der eigenen Seite. Kein Befehl in „Mein Tag“; eine lange Transkription würde dort die Sitzung aufhalten. |
| Transkript | `transcript.py`, `listen.py` (`transcribe_file`) | Setzt eine Aufnahme lokal in Segmente mit fester Kennung und Zeitmarken um: Umwandlung mit `afconvert`, Whisper mit VAD (Silero, Prüfsumme geprüft), Fortschritt und Abbruch (Strg+C auch beim ersten Laden des Modells); liest WebVTT mit Sprechernamen. Markiert Wiederholungen (nur desselben Sprechers), Lücken über 30 s, bekannte Abspann-Floskeln und Segmente, die für ihre Wortzahl zu lange dauern (Stille im Segment, Zeitmarke unsicher), ohne etwas zu entfernen; legt die Segmente als JSONL und lesbar als Markdown ab | Whisper erkennt keine Sprecher. Rede, die Whisper still weglässt (in der Abnahme ohne Vorgabe 3 von 7 Zeilen einer schlecht erkannten synthetischen Stimme, darunter das Budget, mit Lücken unter 30 s; mit Vorgabe alle 7), wird nicht markiert. Gemessen nur an synthetischen `say`-Aufnahmen; ob die Floskelliste und die Schwelle für „Zeit unsicher“ (10 s, 1 Wort je Sekunde) an echten Gesprächen treffen oder zu viel markieren, ist offen. mp4 und Teams-.docx sind nicht erprobt. |
| Methodik-Katalog | `klarheit_catalog.py` | Liest den Katalog des Klarheitstools aus einer TOML-Datei außerhalb des Repos (Blöcke mit Farbe und Seite, Hilfsfragen, Nicht-tun-Listen, Facetten, Bezüge, Lückenregeln, Marken, Wörter) und prüft Form und Inhalt mit gesammelten Mängeln auf Deutsch. Katalogversion mit Prüfsumme; `klarheit_catalog` zeigt eine Übersicht nur mit Zahlen, ids und Farben, `--voll` dazu alle Texte. Im Repo liegt nur `klarheit.example.toml` mit Platzhaltern; `.gitignore` übergeht Kopien des echten Katalogs, und ein Test sucht in allen Dateien nach Board-Adressen und Item-ids | Abnahme durch die Methodik-Verantwortlichen steht aus. Facetten, Bezüge und Lückenregeln sind abgeleitet, die Kartengrenzen vorläufig; welche Lücken in der Vorqualifizierung entfallen, ist offen. Noch liest ihn kein Agent; das kommt mit dem Befund in Stufe 2. |
| Messung | `evals.py`, `eval_suites.py`, `eval_capture.py` | Lässt elf Suiten gegen feste Fälle laufen (auf Basis von pydantic-evals): Scrum Master, Rückmeldung, Status-Agent, Terminart, Story-Erkennung, Nachricht, Suche, Gesprächs-Agent, Asana-Aufgaben, Asana steuern, Beschreibung aus Dokument. Seit 2026-11-28 auch gegen Modelle außerhalb des Rechners (`--modell anbieter:modell`), dann nur mit den Fällen aus dem Repo. Mehrfach, mit Quote, Mitschnitt der Modellantwort und Vergleich zum letzten Lauf. `merke` hält echte Fälle fest. | Nur erfundene Fälle, noch keine echten. Noch keine Messung gegen Cloud-Modelle oder Abos. Nicht gemessen: Ergebnisliste des Termin-Agenten, freie Texte von Kalender- und Asana-Agent, Spracheingabe. |
| Gesprächs-Agent | `ask.py` | Beantwortet Fragen zum Inhalt der Stories im Gespräch: Der Code wählt die Einträge (Kürzel, Stelle im Feature, Anschlussfrage, Suche), das Modell antwortet daraus, der Code prüft Kürzel und Zahlen | Nur lesend. Regeln lesen Worte, nicht Absichten. Geprüft wird nicht der Sinn der Antwort. 12 erfundene Messfälle (60 von 60 Läufen mit `gpt-oss:20b`), keine echten. |
| Asana-Spiegel | `asana_mirror.py` | Hält einen lokalen, nur lesenden Abzug der eigenen und der gefolgten Asana-Aufgaben mit Kommentaren; Suche und Gesprächs-Agent lesen ihn mit. Der Hintergrunddienst gleicht ihn alle 30 Minuten ab und trägt den Stand in die Frische ein | Läuft im Hintergrund mit dem Dienst am echten Konto (belegt durch Protokoll der Wache und `asana.db`); bis 2026-11-28 hat ein Netzfehler dabei den ganzen Dienst beendet. Ohne laufenden Dienst nur auf Aufruf. Keine ganzen Projekte, Anhänge, Statusberichte. |
| Asana-Aufgaben abfragen | `asana_tasks.py` | Beantwortet Listenfragen aus dem Spiegel (fällig, überfällig, geändert, bei anderen, je Projekt oder Person): Das Modell macht aus der Frage einen Filter, der Code rechnet Zeitangaben, filtert und schreibt die Liste | Ein Filter, keine Auswertung über Projekte hinweg. 14 erfundene Messfälle (69 von 70 Läufen mit `gpt-oss:20b`), keine echten. |
| Asana steuern | `asana_actions.py` | Führt je Satz eine Aktion in einem freigegebenen Projekt aus (anlegen, abschließen, Fälligkeit, Abschnitt, umbenennen, Unteraufgabe, Beschreibung aus einem Dokument, passende Dateien als SharePoint-Link anhängen): Plan mit alt → neu, Freigabe, Grenzkontrolle vor jeder Anfrage, Kontrolle danach, Protokoll und Zurücknehmen | Genau ein Projekt. Keine Kommentare, Zuweisungen, Massenänderungen. Am echten Asana erprobt: anlegen, Abschnitt anlegen, Fälligkeit mit Uhrzeit. Auch Link-Anhänge sind am echten Asana erprobt; Messfälle gibt es dafür nur für das Übersetzen des Satzes, nicht für die Auswahl der Dateien. 24 erfundene Messfälle (119 von 120 Läufen mit `gpt-oss:20b`). |
| Beschreibung aus Dokument | `asana_describe.py` | Sucht zu einer Asana-Aufgabe das passende Dokument im Vault (Protokoll, Recap), lässt daraus eine Beschreibung entwerfen, prüft Zahlen, Kürzel und Form und legt sie über den Asana-Agenten zur Freigabe vor | Nur annehmen oder ablehnen, kein Änderungswunsch. Geprüft wird nicht der Sinn. Dichtet bei dünnen Dokumenten gelegentlich Schritte dazu; der Plan nennt deshalb Hauptworte, die im Dokument fehlen. 8 erfundene Messfälle (39 von 40 Läufen mit `gpt-oss:20b`), am echten Asana nicht erprobt. |
| Dokumentordner | `documents.py` | Liest Word, PowerPoint, PDF und Excel aus Ordnern des Profils (etwa eine lokal abgeglichene SharePoint-Bibliothek) abschnittsweise in den Suchindex | Nur Dateien, keine SharePoint-Seiten oder Listen. „Nur online" wird übersprungen. Wenig Text in Excel und PowerPoint. Keine Messfälle zur Trefferqualität in Office-Dateien. |
| Suche | `search.py` | Findet nach Worten und, mit Embedding-Modell, nach Bedeutung die passenden Stories, Abschnitte, Bemerkungen, Einordnungen und Nachrichten zu einer Frage; gleicht den Index bei jedem Aufruf ab | Bedeutungssuche nur mit Embedding-Modell im Profil, ihre Schwelle ist an erfundenen Fragen eingestellt. Fragen nach dem Aufbau („was kommt zuletzt?") beantwortet sie nicht. Der Kalender fehlt. 21 erfundene Messfälle, keine echten. |
| Kontextfenster | `context_window.py` | Zeigt je Modell, ob das Kontextfenster feststeht, und legt eine Variante mit 16K an | Die Variante muss von Hand ins Profil. Für das große Modell nicht erprobt. Kein Agent warnt, wenn ein Auftrag das Fenster sprengt. |
| Modellschicht | `llm.py`, `claude_abo.py`, `chatgpt_abo.py`, `keychain.py`, `errors.py` | Einzige Quelle für Modelle (`llm.model_for`): Der Eintrag unter `[models]` wählt je Agent lokales Ollama, Ollama Cloud, einen fremden Ollama-Host, OpenAI mit eigenem Schlüssel, das Claude-Abo über die eigene, unveränderte `claude`-CLI oder das ChatGPT-Abo über Sign in with ChatGPT. Außerhalb des Rechners nur mit Freigabe je Konto und Agent (`llm einrichten`: je Agent, was hinausgeht, dann ein getipptes „ja"), geprüft vor jeder Anfrage, sodass ein Widerruf auch laufende Dienste erreicht; ein Hinweis je Prozess und Konto, Protokoll `cloud.jsonl` ohne Inhalte, `LOCAL_AGENTS_NUR_LOKAL=1` als harter Schalter. Schlüssel und Anmeldungen liegen im Schlüsselbund. Fehler erscheinen als Hinweis mit Abhilfe statt als Traceback; Gespräch und Telegram-Dienst überstehen einen Modellausfall | Am echten Anbieter gelaufen ist nur das Claude-Abo, in einem Rauchtest mit erfundenen Fällen (5 Aufrufe mit `sonnet`, 1,3 bis 2,4 s je Anfrage), nicht mit den Messsuiten. Sign in with ChatGPT, Ollama Cloud, OpenAI und das Schreiben in den Schlüsselbund samt seinen Fehlerwegen sind nur gegen Nachbauten getestet. Gegen kein Cloud-Modell gemessen; `max_tokens` und `thinking` bei Anbietern ungeprüft. Keine Datengrenze je Kunde: Der Hinweis ist der einzige Schutz. Ollama Cloud erkennt der Code nur am Namen. `llm schluessel openai` schneidet Schlüssel über 128 Zeichen womöglich ab. |
| Profil und Datenbank | `profile.py`, `store.py` | Gemeinsames Gedächtnis: Kontexte, Rolle, Stresslevel, Modell je Agent (die Rückmeldung nimmt ohne eigenen Eintrag den des Planers), Aufgaben, Notizen, Laufprotokoll; dazu Frische je Quelle und Auslöser des Dienstes (Tabellen `freshness` und `triggers`). Die Vorplanung lässt sich im Profil abschalten oder verlegen (`auto`, `auto_at` unter `[planning]`). Freigaben und Protokoll der Cloud-Modelle liegen bewusst als Dateien neben der Datenbank | Kein Gedächtnis über Gespräche (der Verlauf gilt nur je Sitzung), keine gelernten Vorlieben. Keine Datengrenze je Kunde im Profil. Zurücksetzen nur bei gestopptem Dienst und samt `-wal` und `-shm`. |

## Zielbild (2026-11-28)

Am Ende gibt es einen Einstieg („Mein Tag", `python -m local_agents`), einen
Hintergrunddienst, der alle Datenbestände ohne Sprachmodell frisch hält und
seinen Stand zeigt, und eine Modellschicht, in der das lokale Modell der
Standard ist. Cloud, API-Schlüssel oder Abo gehen nur nach einer Freigabe, und
dabei steht ausdrücklich da, welche Inhalte den Rechner verlassen.

| Ziel | Gewählter Weg | Stand 2026-11-28 |
|---|---|---|
| G1 Modellschicht | Der Eintrag unter `[models]` entscheidet: ohne Vorsilbe ein Ollama-Name (außerhalb des Rechners, wenn es ein Cloud-Modell von Ollama ist oder der Ollama auf einem anderen Rechner läuft), mit Vorsilbe wie `openai:` oder `claude-abo:` ein Anbieter. Abos nur über erlaubte Wege: die eigene, unveränderte `claude`-CLI (nur für den eigenen Gebrauch) und Sign in with ChatGPT. Freigabe je Konto und Agent nach einem Hinweis, keine Sperre, nie ein stiller Wechsel zwischen lokal und Cloud | gebaut; am echten Anbieter nur das Claude-Abo in einem Rauchtest, alles andere nur mit Tests |
| G2 „Mein Tag" | Ein Sitzungskern, der über einen schmalen Kanal spricht (sagen, fragen, wählen, freigeben), darauf zuerst eine Eingabeschleife im Klartext. Der Code stellt den Tag zusammen, ein Modell kommt nur auf Tastendruck. Planen ohne Modell, Absegnen getrennt davon | Stufe 1 gebaut: Tagesansicht, Karten, Befehle, freie Fragen; nur mit Tests geprüft |
| G3 Hintergrunddienst | Die Kalenderwache wird zum Dienst für alle Quellen, ohne Modell: Frische je Quelle mit Herzschlag und `watch status`, Selbstheilung statt Absturz, WAL für gleichzeitigen Zugriff, Vorplanung der Woche | gebaut für Kalender, Asana und Vorplanung; nur mit Tests geprüft, greift erst nach `watch einrichten` |

„Mein Tag" verbindet die Kette Planen → Kurzfassung → Absegnen → Abarbeiten →
Freigeben, die vorher auf vier Befehle verteilt war, in fünf Teilen:
Tagesstart (die Ansicht, nie ein Modell), Jetzt dran (Karten auf Enter),
Fragen und Handeln (freier Text und Befehle), Wochenplan (`/plan`) und
Tagesabschluss (Nachfrage des Scrum Masters). Nur der Tagesabschluss fehlt
noch als eigener Teil; Bemerkungen gehen bis dahin von Hand mit `/notizen`.

Die drei Ziele teilen sich ihre Grundlagen, statt sie je Ziel zu bauen:

- ein Modul für Fehlertexte (`errors.py`) für alle Einstiege
- eine Modellquelle (`llm.model_for`); ob ein Modell lokal ist, sagt nur
  `llm.choose`
- eine Tabelle `freshness`, aus der `watch status` und die Fußzeile von „Mein
  Tag" lesen
- ein Planer ohne Modell (`plan_range`, `settle`, `plan_state`) für Dienst,
  „Mein Tag" und `planner_agent`
- WAL für alle Datenbanken

Die Regeln des Repos gelten unverändert: Der Code entscheidet, das Modell
formuliert. Was andere sehen, läuft über Plan → Freigabe → Kontrolle →
Protokoll. Fremder Text löst nie etwas aus. Ein neuer Modell-Agent kommt nur
mit Messfällen; deshalb kam keiner dazu, und Tagesansicht, Vorplanung und
Dienst laufen ohne Modell.

Offene Stufen, jeweils auf diesen Grundlagen:

| Stufe | Inhalt | Ziel |
|---|---|---|
| Textual-Oberfläche | Verlauf, Freigabe-Karten, Panel „Heute", Statuszeile und Palette auf demselben Sitzungskern (`textual` unter Version 9, als Extra `ui`). Dafür typisierte Freigaben, Vorbereiten und Ausführen getrennt in `asana_actions` und `message_agent` mit erneuter Prüfung vor dem Ausführen und Modellaufrufe, die sich mit Esc abbrechen lassen. Die alten Funktionen bleiben als Hüllen | G2 |
| Datengrenze je Kunde | `[[contexts]] cloud = false`: Inhalte dieses Kunden gehen nie an ein Modell außerhalb, im Code durchgesetzt und mit einem Test des Datenflusses. Gedacht, bevor das Paket „Wissen" (Dokumente, Asana-Inhalte, Stories) mit einem Modell außerhalb läuft; bis dahin schützt nur der Hinweis | G1 |
| Index und Vektoren im Dienst | Suchindex und Embeddings im Dienst, in einem eigenen Thread; Vektoren nur mit lokalem Embedding-Modell und mit Pause, solange ein großes Modell geladen ist. Dazu `watch jetzt`. Vorher: Ein nicht lesbarer Dokumentordner behält seine Einträge, ein neuerer Index wird nicht überschrieben, eine Sperre je Quelle (`source_lock`) | G3 |
| Morgen-Mitteilung und Nachfrage | Auslöser im Dienst wie die Vorplanung: an Werktagen morgens eine Mitteilung nur mit Zahlen (aus `day.counts`), zu den Uhrzeiten aus `ask_at` die Nachfrage des Scrum Masters per Mitteilung, solange Telegram aus ist | G3 |
| Weiterleitung | Freier Text in „Mein Tag" geht an den passenden Agenten: zuerst nach Regeln ohne Modell, mit Modell erst nach der Suite `weiterleitung` (etwa 34 erfundene Fälle, davon 3 mit zitiertem fremdem Text, der nie eine Asana-Aktion auslösen darf). Dazu Tagesabschluss und Wochenplan zur Uhrzeit | G2 |
| ACP-Adapter | dieselbe Sitzung in Toad oder Zed, optional | G2 |
| Frische-Vertrag je Agent | Jeder Agent legt fest, wie alt seine Quellen sein dürfen. Vor jedem Lauf zieht der Code billige Quellen nach und sagt bei den anderen, wie alt sie sind | G3 |
| Messung gegen Cloud-Modelle | die vorhandenen Suiten gegen Ollama Cloud, OpenAI und beide Abos, nur mit erfundenen Fällen; danach Einstellungen je Anbieter. Ein Anbieter wird für einen Agenten erst empfohlen, wenn er dort die Werte von `gpt-oss:20b` erreicht | G1 |

Nach dem Plan vom 2026-11-28 kommen zuerst die Messung gegen Cloud-Modelle,
die Weiterleitung nach Regeln und die Vorarbeiten für den Index, dann Textual
und der Index im Dienst, dann Datengrenze, Morgen-Mitteilung, Nachfrage und
Weiterleitung mit Modell; Frische-Vertrag und ACP später. Dazu kleinere
Punkte:

- `watch einrichten` einmal ausführen, damit der Dienst den neuen Stand lädt
  (Betrieb, kein Code)
- Code-Stempel, damit der Dienst neuen Code von selbst lädt; Sperre gegen eine
  zweite Wache
- Frische auch nach einer Asana-Aktion und nach `/asana` eintragen
- eine unklare Antwort auf den Plan nicht mehr als Freigabe werten
- ein Sitzungsprotokoll für unerwartete Fehler in „Mein Tag"
- in der Messung HTTP 503 und 529 als Ausfall zählen, nicht als Fehlschlag

## Fahrplan je Kategorie

Der Maßstab sind die Agentensysteme der großen Labs, mit der Einschränkung,
dass hier ein kleines lokales Modell läuft.

### 1. Ausführen statt auflisten

Die größte Lücke. Die Systeme der großen Labs erledigen Aufgaben in einer
Schleife aus Werkzeugaufruf, Prüfung und Korrektur. Hier endete die Kette bei
„das würde dir helfen".

Stand 2026-11-19: Der Nachrichten-Agent ist der erste, der ein Ergebnis
erstellt und in der Spalte `result` der Aufgabe ablegt. An ihm steht das
Muster für alle weiteren: ausführen, selbst prüfen, zur Freigabe vorlegen, aus
der Korrektur lernen. Als Nächstes:

- den Nachrichten-Agenten messen und im Alltag erproben
- Ersatztermin vorschlagen (braucht die freien Zeiten aus dem Kalender)
- Entwurf einer Agenda für einen Termin
- Zusammenfassung einer Story fürs Refinement (braucht Kategorie 2)

### 2. Wissen heranholen

Ein kleines Modell weiß wenig und hat 16K Kontext. Es braucht eine lokale Suche
über Stories, Notizen, frühere Ergebnisse und später Dokumente, die nur die
passenden Abschnitte in den Kontext legt. Das ist auch die Voraussetzung dafür,
dass der Scrum Master Fragen zu einem Ticket beantworten kann.

In drei Schritten:

- **2a, gebaut (2026-11-19):** Index und Wortsuche über Stories, Bemerkungen,
  Einordnungen und übernommene Nachrichten (`search.py`), mit eigenen
  Messfällen. Die Suche wird getrennt vom Text gemessen, den ein Modell später
  daraus schreibt: So ist erkennbar, ob ein Fehler beim Finden oder beim
  Formulieren liegt. Dazu der Befehl, der das Kontextfenster je Modell prüft
  und festlegt (`context_window.py`).
- **2b, gebaut (2026-11-20):** Bedeutungssuche mit dem Embedding-Modell
  `bge-m3`, zusammengeführt mit der Wortsuche; dazu die Suche nach Wortteilen.
  Auf den 21 erfundenen Fällen: Wortsuche 18, mit Bedeutungssuche 21. Schwelle
  und Gewichtung sind an diesen Fällen eingestellt; echte Fälle fehlen.
- **Gesprächs-Agent, gebaut (2026-11-20):** Fragen zum Inhalt der Stories im
  Gespräch (`ask.py`), vorgezogen vor 2c, weil die erste echte Suchanfrage
  eine Antwort erwartete und keine Fundstellen. Er nutzt die Suche und kennt
  dazu den Aufbau der Dateien (erste, letzte, nächste Story).
- **2c, offen:** Vorbereitungs-Agent. Er erledigt Vorbereitungs-Aufgaben aus
  den Treffern der Suche, nennt zu jeder Aussage die Quelle und legt den
  Entwurf zur Freigabe vor. Der Code wählt die Treffer aus und prüft, dass
  jede genannte Story und jede Zahl darin steht.

### 3. Messen

Die Labs verbessern Agenten über feste Testfälle mit Bewertung, nicht über
Eindrücke. Hier gibt es viele Code-Tests, aber kaum Messungen der
Modellantworten. Nötig ist je Agent ein kleiner Satz echter Fälle mit
erwarteter Antwort, gegen den jedes Modell und jede Prompt-Änderung läuft.

Stand 2026-11-16: Das Messprogramm steht (`evals.py`, README-Abschnitt
„Messen") mit erfundenen Fällen für Scrum Master und Rückmeldung. Die erste
Messung fand zwei Schwächen der Rückmeldung (Fälligkeit bei Wochentagen,
unklare Antworten nehmen eine Aufgabe heraus). Beide sind behoben und
nachgemessen (57 von 60 Läufen statt 30 von 36). Als Nächstes:

- Scrum Master: die Bitte („schreib bitte rein, dass") bleibt oft im Text,
  die Zuordnung über ein Stichwort aus dem Namen schwankt
- Rückmeldung: bei „beide Aufgaben zu einem Termin" wird öfter nur eine
  herausgenommen
- echte Fälle aus dem Alltag sammeln (`evals merke`)
- Regel: Jeder neue Agent bekommt seine Fälle gleich mit
- Unterschiede zwischen Einstellungen nur mit mehr Läufen beurteilen: Zwei
  Messläufe desselben Stands unterscheiden sich um einige Läufe

### 4. Verlässlichkeit des kleinen Modells

Das bisherige Muster trägt und bleibt Regel: Der Code entscheidet und rechnet,
das Modell formuliert und ordnet zu. Dazu kommen:

- strukturierte Ausgaben mit Prüfung
- eine zweite Prüfrunde bei wichtigen Antworten
- ein eigenes Modell je Aufgabe (`[models]` im Profil)

### 5. Gedächtnis und Lernen

Korrekturen des Nutzers sollen künftige Läufe ändern, zum Beispiel abgelehnte
Aufgaben („für diese Serie nie eine Vorbereitung"). Der Nachrichten-Agent
merkt sich Änderungswünsche auf Nachfrage als Vorgaben für alle künftigen
Entwürfe (Tabelle `preferences`). Überall sonst merkt sich das System nur den
Einzelfall.

### 6. Eigeninitiative

Was ansteht, soll von selbst kommen: Planung am Freitag, Status am Morgen,
Nachfrage des Scrum Masters. Bis 2026-11-19 lief nur die Kalenderwache von
selbst, alles andere auf Zuruf.

Stand 2026-11-28: Aus der Kalenderwache ist der Hintergrunddienst geworden. Er
plant die nächste Woche freitags ab 13:00 selbst vor, ohne Modell und nur in
der lokalen Datenbank; absegnen bleibt beim Nutzer, die Mitteilung nennt nur
Zahlen. Er übersteht Netzfehler, Ruhezustand und verlorenen Kalenderzugriff,
und Asana läuft auch ohne Kalender. „Mein Tag" zeigt beim Öffnen, wenn die
Woche ungeplant ist oder ein Plan wartet; solange die Sitzung offen ist, läuft
dort nichts von selbst. Das alles ist nur mit Tests geprüft und greift erst
nach `watch einrichten`. Status am Morgen und Nachfrage des Scrum Masters
laufen noch auf Zuruf. Als Nächstes:

- Morgen-Mitteilung nur mit Zahlen
- Nachfrage des Scrum Masters zu den Uhrzeiten aus `ask_at` als Auslöser im
  Dienst, per Mitteilung, solange Telegram aus ist
- Tagesabschluss und Wochenplan zur Uhrzeit in „Mein Tag"

### 7. Gespräch

Gebraucht wird ein Einstieg, über den der Nutzer frei spricht oder tippt und
der an den passenden Agenten weiterleitet, mit Gesprächsverlauf.

Stand 2026-11-28: Der Einstieg ist gebaut (`python -m local_agents`, „Mein
Tag"). Freier Text geht dort an den Gesprächs-Agenten, nur lesend und mit
Verlauf, solange die Sitzung läuft; gehandelt wird über Befehle (`/plan`,
`/notizen`, `/asana` nur nach `j`). Es fehlen die Weiterleitung an andere
Agenten und das Sprechen statt Tippen. Als Nächstes:

- Weiterleitung nach Regeln, ohne Modell
- Weiterleitung mit Modell erst nach der Suite `weiterleitung` (etwa 34
  erfundene Fälle, davon 3 mit zitiertem fremdem Text)
- die Textual-Oberfläche auf demselben Sitzungskern

## Einordnung

Das Niveau der großen Labs kommt zum größten Teil aus dem Modell selbst. Ein
Modell mit 20 Milliarden Parametern wird bei offenen, mehrstufigen Aufgaben
nicht gleichziehen, egal wie gut das Drumherum ist. Erreichbar ist dagegen,
dass es in eng umrissenen Abläufen ähnlich verlässlich wirkt, weil Code, Suche
und Prüfungen ihm die schweren Teile abnehmen.

## Asana steuern

Ziel ist ein Agent, der Asana nicht nur liest, sondern steuert. Er schreibt in
ein System, das Kollegen sehen; die Qualität hängt deshalb an dem, was der Code
erzwingt: ein fester Katalog von Aktionen statt freier API-Aufrufe, Namen löst
der Code auf, vor jedem Schreiben stehen Plan und Freigabe, danach Kontrolle
und Protokoll. Inhalte aus Asana sind fremder Text und lösen nie eine Aktion
aus.

| Etappe | Inhalt | Stand |
|---|---|---|
| A | Asana lokal spiegeln, in Suche und Gesprächs-Agent einbinden | gebaut (2026-11-20), am echten Konto erprobt (43 Aufgaben, 323 Kommentare) |
| B | Lesen auf hohem Niveau: fällig, geändert, wartet auf andere | gebaut und gemessen (2026-11-20) als Abfrage auf dem Spiegel; die Kalenderwache gleicht den Spiegel alle 30 Minuten ab |
| C | Eigene Aufgaben steuern: anlegen, abschließen, Fälligkeit, Abschnitt | gebaut (2026-11-20) über die eigene Schnittstelle, beschränkt auf ein Übungsprojekt; am echten Asana erprobt: anlegen, Abschnitt anlegen, Fälligkeit mit Uhrzeit (siehe Bestand). Der Versuch mit dem MCP-Server ist zurückgestellt. Ob automatisiertes Schreiben im Firmen-Workspace erlaubt ist, klärt der Nutzer. |
| D | Für andere Sichtbares: Kommentare, Zuweisungen, Statusberichte, immer als Entwurf mit Freigabe | offen |
| E | Struktur, Massenänderungen mit Probelauf, tägliche Sichtung | offen |

Gemessen wird gegen ein nachgebautes Asana, nie gegen das echte Konto, auch
mit Fällen, in denen Aufgaben und Kommentare eingeschleuste Anweisungen
enthalten.

## SharePoint

Angeschlossen über den lokalen Abgleich von OneDrive (2026-11-21): Der Nutzer
holt einen SharePoint-Bereich als Ordner auf den Rechner, die Suche liest die
Dateien darin. Der Weg über die Microsoft-Schnittstelle (Graph) ist
verworfen, weil er eine App-Registrierung im Firmen-Tenant braucht, die nicht
zu bekommen ist. Damit fehlen SharePoint-Seiten, Listen und die Suche von
SharePoint selbst. Schreiben nach SharePoint steht nicht an.

## Empfohlene Reihenfolge

1. Messen (Kategorie 3)
2. Wissen heranholen (Kategorie 2)
3. Der erste ausführende Agent (Kategorie 1)

Ohne Messung ist nicht zu erkennen, ob die anderen Schritte etwas verbessern.

Für Einstieg, Modellschicht und Hintergrunddienst gelten die offenen Stufen im
[Zielbild](#zielbild-2026-11-28).

## Entscheidungen

- 2026-11-16: Ein eigener Daily-Agent ist zurückgestellt. Der Scrum Master
  deckt die Vorbereitung des Dailys vorerst ab.
- 2026-11-18: Die Ausgabeart bleibt `tool`. Die Messung zeigte für `native`
  keinen Unterschied, der über die Schwankung hinausgeht.
- 2026-11-18: Das Modell wird im Profil gewählt (`[models] default`). Der
  Code-Standard bleibt `gpt-oss:20b`. `qwen3.8:27b-mlx` besteht alle Messfälle
  (140 von 140 Läufen gegen 130 bis 136), ist aber etwa fünfmal langsamer und
  belegt 21 bis 23 GB von 24 GB RAM.
- 2026-11-18: Modell je Agent nach den Messwerten: `qwen3.8:27b-mlx` für Scrum
  Master und Story-Erkennung, wo es klar besser ist; `gpt-oss:20b` für alles
  andere, weil es bei Status-Agent und Terminart gleich gut und fünf- bis
  zehnmal schneller ist. Eingestellt wird das im Profil, nicht im Repo.
- 2026-11-19: Reihenfolge geändert: erst der erste ausführende Agent
  (Nachrichten-Agent), dann „Wissen heranholen". Die Nachricht braucht keine
  Suche, und mit ihr steht das Freigabe-Muster, bevor die Inhalte schwieriger
  werden.
- 2026-11-28: Lokal bleibt der Standard. Ein Modell außerhalb des Rechners
  läuft nur nach Freigabe je Konto und Agent: `llm einrichten` zeigt je Agent,
  welche Inhalte hinausgehen und was der Anbieter laut eigener Angabe damit
  macht, erst ein getipptes „ja" gibt frei. Danach steht einmal je Prozess und
  Konto ein Hinweis da, und jede Anfrage kommt ohne Inhalte ins Protokoll. Ohne
  Freigabe bricht der Aufruf mit einem Hinweis ab, nie wechselt er still
  zwischen lokal und Cloud. Der Hinweis reicht: Eine Sperre für Agenten-Pakete
  oder Kundendaten gibt es bewusst nicht, die Datengrenze je Kunde ist eine
  spätere Stufe.
- 2026-11-28: Vorerst nutzt nur der Nutzer selbst das Repo, ein Ausbau für
  Kollegen kommt später. Das Claude-Abo ist deshalb zulässig, aber nur für den
  eigenen Gebrauch und nur über die eigene, unveränderte `claude`-CLI; das
  README kennzeichnet es so. Anderen einen claude.ai-Login anzubieten, ist
  nicht erlaubt.
- 2026-11-28: Das ChatGPT-Abo läuft über Sign in with ChatGPT, die Anmeldung
  liegt als ein Eintrag im Schlüsselbund. Geschrieben wird er über das
  Security-Framework, nicht über `security`: Dessen Nachfrage nimmt höchstens
  128 Zeichen, und ein Wert in den Argumenten stünde in der Prozessliste.
- 2026-11-28: Nicht gebaut werden Gemini mit Google-Login (abgeschaltet) sowie
  `openai-codex` und `github-copilot` (Grauzone: Sie melden sich als fremde
  Anwendung an).
- 2026-11-28: Der Hintergrunddienst bleibt ohne Sprachmodell, Cloud im
  Hintergrund ist aus. Auch „Mein Tag" fragt ein Modell nur auf einen
  Tastendruck.
- 2026-11-28: Ohne Frage wählt der Code den Zeitraum, und der Planer plant ohne
  Modell; einen Kommentar des Modells gibt es dann nicht mehr.
- 2026-11-28: Der Dienst plant die nächste Woche selbst vor (freitags ab 13:00,
  nachgeholt bis Montag 10:00) und setzt dabei `planned_days` schon vor dem
  Absegnen, damit der Kalenderabgleich in der neuen Woche Aufgaben anlegt.
  Absegnen bleibt beim Nutzer: in „Mein Tag" mit `/plan` oder mit
  `planner_agent absegnen`.
- 2026-11-28: Mitteilungen des Dienstes nennen nur Zahlen, keine Termintitel,
  auch die bei Kalenderänderungen, denn sie stehen auch auf dem
  Sperrbildschirm. Welcher Termin wohin verschoben wurde, steht nur im
  Protokoll.
- 2026-11-28: Verliert die Wache als Dienst den Kalenderzugriff, beendet sie
  sich mit Exit 75, und launchd startet sie neu (höchstens 3-mal in 6 Std):
  Im Protokoll hat ein Neustart jedes Mal geholfen.
- 2026-11-28: `python -m local_agents` ist der Einstieg „Mein Tag". Der
  Datei-Agent zieht nach `python -m local_agents.agent "Frage" [Verzeichnis]`;
  der alte Aufruf geht noch eine Version lang, mit Hinweis.
- 2026-11-28: Erst der Sitzungskern mit einer einfachen Oberfläche im
  Terminal, die Textual-Oberfläche danach auf demselben Kern. Der Kern spricht
  über einen schmalen Kanal (sagen, fragen, wählen, freigeben), damit eine neue
  Oberfläche nur ein weiterer Kanal ist.
- 2026-11-28: Tests bleiben bei `unittest`, nicht pytest.
- 2026-12-11: Klarheitstool S0 und S1 liegen auf `main`. Vor Stufe 2 wird
  angehalten: Sie erhöht `NOTICE_VERSION`, und damit verfallen alle
  Cloud-Freigaben. S2 muss jeden Satz des Entwurfs mit Segment und Zeitmarke
  belegen, weil Whisper kleine Wörter still weglässt.
- 2026-12-11: Der eigene llama-server (llama.cpp) ist ein zweiter lokaler Weg
  (`llamacpp:NAME` unter `[models]`, Adresse `LLAMACPP_BASE_URL`, Standard
  `http://127.0.0.1:9931/v1`). Er ist kein Konto in `llm.ACCOUNTS`: Der Weg
  bleibt auf diesem Rechner, braucht keine Freigabe, und `NOTICE_FINGERPRINT`
  bleibt gleich, damit keine Freigabe verfällt. Gebaut, mit Stubs getestet und
  am echten llama-server mit einem kleinen Modell (`bonsai-2`, 2,5 GB)
  erprobt: einfache Antwort, Werkzeugaufruf, Schemaantwort und der Hinweis bei
  abgeschaltetem Server. Qwen4-35B-A3B (`UD-IQ4_XS`, 32 GB) übersteigt die 24 GB RAM dieses Rechners: der
  einfache Start scheiterte am Grafikspeicher, mit `--load-mode mmap --lazy-mode on`,
  Token-Einbettung auf der CPU und einem Slot lief der Server (Befehl im README). Eine
  Agentenantwort über Qwen4 ist noch nicht gemessen (Dauer, Denk-Tokens).
