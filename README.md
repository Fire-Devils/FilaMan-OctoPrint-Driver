# OctoPrint FilaMan (FilaMan-Treiber)

[Deutsch](#deutsch) | [English](#english)

---

## Deutsch

### Was macht dieser Treiber?

Der Treiber zeigt die **Werkzeuge (Tools) eines OctoPrint-Druckers und die darin geladenen Spulen** in der Slot-Ansicht von FilaMan an. Pro OctoPrint-Tool gibt es einen Slot („Tool 0“, „Tool 1“, ...). Wählst du in FilaMan für einen Slot eine Spule, wird sie in OctoPrint für dieses Tool gesetzt, und umgekehrt zeigt FilaMan die in OctoPrint gewählten Spulen an.

Der Treiber spricht nur mit dem **OctoPrint-Plugin „FilaMan“** (Repository `filaman-octoprint-plugin`), nicht direkt mit FilaMan-Spulendaten.

> **Wichtig:** Der Treiber **verschiebt niemals Spulen zwischen Lagerorten** und **bucht niemals Verbrauch**. Beides erledigt bereits das OctoPrint-Plugin. Der Treiber spiegelt ausschließlich die Zuordnung Tool ↔ Spule.

- Plugin-Key / Treiber: `octoprint_filaman`, Name „OctoPrint FilaMan“, Version 0.1.0
- Lizenz: AGPL-3.0-or-later

### Installation Schritt für Schritt

**a) OctoPrint-Plugin „FilaMan“ installieren**

1. In OctoPrint: *Einstellungen* → *Plugin Manager* → *Get More...*
2. Unter „... from URL“ eintragen: `https://github.com/Fire-Devils/filaman-octoprint-plugin/archive/main.zip`
3. *Install* klicken und OctoPrint neu starten.

**b) OctoPrint-Plugin mit FilaMan verbinden**

1. In OctoPrint: *Einstellungen* → *FilaMan*.
2. FilaMan-Adresse und einen **FilaMan-API-Schlüssel** eintragen. Der Schlüssel braucht diese Rechte: Spulen lesen, Spulen-Ereignisse lesen, Verbrauchsereignisse anlegen, Lagerort von Spulen ändern, optional Lagerorte anlegen.
3. Verbindung testen, den **Lagerort** auswählen (dorthin verschiebt das OctoPrint-Plugin geladene Spulen) und speichern.

**c) OctoPrint-API-Schlüssel erstellen**

- *Benutzereinstellungen* → *Application Keys* (oder der API-Schlüssel eines Benutzers).
- Der Benutzer braucht die Berechtigungen **Status** (Tools lesen) und **Manage FilaMan** (Spulen aus FilaMan zuweisen). Ohne „Manage FilaMan“ funktioniert nur die Anzeige.

**d) Treiber in FilaMan installieren und Drucker anlegen**

1. In FilaMan unter *Admin* → *Plugins* → *Browse Plugins* den Treiber „OctoPrint FilaMan“ installieren. Alternativ das ZIP aus den [GitHub-Releases](https://github.com/Fire-Devils/FilaMan-OctoPrint-Driver/releases) über *Upload ZIP* hochladen.
2. Einen Drucker mit dem Treiber „OctoPrint FilaMan“ anlegen.
3. **OctoPrint-URL** (z. B. `http://192.168.1.30`) und den **OctoPrint-API-Schlüssel** eintragen. Optional: TLS-Prüfung, Abfrageintervall (Standard 10 s), Timeout (Standard 10 s).

**e) Was erscheint in der Slot-Ansicht?**

- Ein Slot pro OctoPrint-Tool, benannt „Tool 0“, „Tool 1“, ... (intern `slot_index` `0-<Tool-Nr.>`).
- Ist in OctoPrint eine Spule gewählt, ist der Slot belegt und mit der FilaMan-Spule verknüpft.
- Ändert sich die Zahl der Tools, werden Slots hinzugefügt bzw. deaktiviert.
- Eine Spule einem Slot zuweisen: in FilaMan bei der Spule „Slot zuweisen“ und das Tool wählen.

### Fehlerbehebung

| Meldung / Symptom | Ursache | Lösung |
|---|---|---|
| `OctoPrint is not reachable at ...` / Timeout | OctoPrint nicht erreichbar, falsche URL/Port, Firewall | URL und Port prüfen (im Browser öffnen), Erreichbarkeit vom FilaMan-Server aus testen |
| `OctoPrint rejected the request (HTTP 401/403)` | API-Schlüssel falsch oder Berechtigung fehlt | Schlüssel prüfen; Benutzer braucht **Status** (lesen) und **Manage FilaMan** (zuweisen) |
| `FilaMan plugin not installed in OctoPrint` | HTTP 404: OctoPrint-Plugin „FilaMan“ fehlt oder OctoPrint wurde nach der Installation nicht neu gestartet | Schritt a) durchführen, OctoPrint neu starten; bei Reverse-Proxy mit Pfad-Präfix die URL anpassen |
| `The FilaMan plugin in OctoPrint is installed but not configured` | Plugin ohne FilaMan-Adresse/-Schlüssel (`configured: false`) | Schritt b) durchführen |
| Slots sichtbar, aber `filaman_connected: false` in der Health-Ansicht | OctoPrint erreicht FilaMan nicht (Adresse/Schlüssel/Netz im OctoPrint-Plugin) | Verbindungstest in den OctoPrint-Plugin-Einstellungen |
| `TLS error ...` | Selbstsigniertes oder ungültiges Zertifikat | Zertifikat korrigieren oder „TLS-Zertifikat prüfen“ ausschalten |
| `answered with a redirect` | URL zeigt auf eine Weiterleitung (http ↔ https, Pfad) | Endgültige URL eintragen; Weiterleitungen werden aus Sicherheitsgründen nicht verfolgt |
| Zuweisung schlägt mit Fehlertext des Plugins fehl (z. B. unbekannte Spule, FilaMan nicht erreichbar) | Meldung kommt vom OctoPrint-Plugin | Meldung beachten, Verbindung OctoPrint ↔ FilaMan prüfen |

Der API-Schlüssel wird weder geloggt noch in Health-Ausgaben oder Fehlermeldungen angezeigt.

### Entwicklung

Tests (ohne Netzwerk, gegen eine lokale Fake-OctoPrint-API; benötigen `aiohttp`):

```
cd <FilaMan>/backend
PYTHONPATH=<dieses Repo>:. .venv/bin/python -m pytest -o asyncio_mode=auto <dieses Repo>/tests -q
```

---

## English

### What does this driver do?

The driver shows the **tools of an OctoPrint printer and the spools loaded into them** in FilaMan's slot view. Each OctoPrint tool becomes one slot ("Tool 0", "Tool 1", ...). If you assign a spool to a slot in FilaMan, it is selected for that tool in OctoPrint; conversely FilaMan shows the spools selected in OctoPrint.

The driver only talks to the **OctoPrint plugin "FilaMan"** (repository `filaman-octoprint-plugin`).

> **Important:** The driver **never moves spools between locations** and **never books consumption**. The OctoPrint plugin already does both. The driver only mirrors the tool-to-spool assignment.

- Plugin key / driver: `octoprint_filaman`, name "OctoPrint FilaMan", version 0.1.0
- License: AGPL-3.0-or-later

### Installation, step by step

**a) Install the OctoPrint plugin "FilaMan"**

1. In OctoPrint: *Settings* → *Plugin Manager* → *Get More...*
2. Under "... from URL" enter: `https://github.com/Fire-Devils/filaman-octoprint-plugin/archive/main.zip`
3. Click *Install* and restart OctoPrint.

**b) Connect the OctoPrint plugin to FilaMan**

1. In OctoPrint: *Settings* → *FilaMan*.
2. Enter the FilaMan address and a **FilaMan API key**. The key needs these permissions: read spools, read spool events, create consumption events, change the location of spools, optionally create locations.
3. Test the connection, pick the **location** (the OctoPrint plugin moves loaded spools there) and save.

**c) Create an OctoPrint API key**

- *User settings* → *Application Keys* (or the API key of a user).
- The user needs the permissions **Status** (read tools) and **Manage FilaMan** (assign spools from FilaMan). Without "Manage FilaMan" only the display works.

**d) Install the driver in FilaMan and add a printer**

1. In FilaMan open *Admin* → *Plugins* → *Browse Plugins* and install "OctoPrint FilaMan". Or upload the ZIP from the [GitHub releases](https://github.com/Fire-Devils/FilaMan-OctoPrint-Driver/releases) with *Upload ZIP*.
2. Add a printer with the driver "OctoPrint FilaMan".
3. Enter the **OctoPrint URL** (e.g. `http://192.168.1.30`) and the **OctoPrint API key**. Optional: TLS verification, poll interval (default 10 s), timeout (default 10 s).

**e) What appears in the slot view?**

- One slot per OctoPrint tool, named "Tool 0", "Tool 1", ... (internally `slot_index` `0-<tool number>`).
- If a spool is selected in OctoPrint, the slot is occupied and linked to that FilaMan spool.
- When the number of tools changes, slots are added or deactivated.
- To assign a spool to a slot: on the spool in FilaMan choose "assign to slot" and pick the tool.

### Troubleshooting

| Message / symptom | Cause | Fix |
|---|---|---|
| `OctoPrint is not reachable at ...` / timeout | OctoPrint is down, wrong URL/port, firewall | Check URL and port (open it in a browser), test reachability from the FilaMan server |
| `OctoPrint rejected the request (HTTP 401/403)` | Wrong API key or missing permission | Check the key; the user needs **Status** (read) and **Manage FilaMan** (assign) |
| `FilaMan plugin not installed in OctoPrint` | HTTP 404: the OctoPrint plugin "FilaMan" is missing, or OctoPrint was not restarted after installing it | Do step a) and restart OctoPrint; behind a reverse proxy with a path prefix, adjust the URL |
| `The FilaMan plugin in OctoPrint is installed but not configured` | Plugin has no FilaMan address/key (`configured: false`) | Do step b) |
| Slots visible but `filaman_connected: false` in the health view | OctoPrint cannot reach FilaMan (address/key/network in the OctoPrint plugin) | Run the connection test in the OctoPrint plugin settings |
| `TLS error ...` | Self-signed or invalid certificate | Fix the certificate or switch off "Verify TLS certificate" |
| `answered with a redirect` | The URL points to a redirect (http vs https, path) | Enter the final URL; redirects are not followed for security reasons |
| Assignment fails with a message from the plugin (e.g. unknown spool, FilaMan not reachable) | Message comes from the OctoPrint plugin | Read the message, check the OctoPrint-to-FilaMan connection |

The API key is never logged and never shown in health output or error messages.

### Development

Tests (no network, against a local fake OctoPrint API; require `aiohttp`):

```
cd <FilaMan>/backend
PYTHONPATH=<this repo>:. .venv/bin/python -m pytest -o asyncio_mode=auto <this repo>/tests -q
```
