# INVARIX Netcup-Starter-Kit — Installationsanleitung (Windows Server 2022)

Diese Anleitung beschreibt die saubere, vollständig isolierte Einrichtung eines eigenständigen INVARIX-Ausführungsservers (2-Säulen-Kern: **MFFU EOD Futures via NT8** + **FTMO Swing Forex via MT5**) auf einem Netcup Windows Server 2022 VPS.

---

## 1. Prop-Firm- & Sicherheits-Isolation

Für einen regelkonformen Prop-Firm-Betrieb muss jeder VPS technisch und organisatorisch vollständig getrennt sein:

1. **Eigene dedizierte IP-Adresse:** Ausschließlich den eigenen Netcup-VPS mit eigener IPv4-Adresse verwenden (kein Teilen von VPS, Browser-Profilen oder Zugangsdaten).
2. **Sauberer Browser:** Google Chrome lokal installieren und **ohne Google-Konto / ohne Cloud-Sync** verwenden.
3. **Eigene Telegram-Bots via `@BotFather` anlegen:**
   * **Haupt-Bot** (für Signale und Ausführungs-Meldungen) ➔ liefert `TELEGRAM_BOT_TOKEN`.
   * **Eigener Ops-Bot** (z. B. `@deinname_ops_control_bot` für `/status`, `/fleet`, `/kill`, `/unlock`, `/sim_semi` und 1-Tap-Freigaben) ➔ liefert `OPS_TELEGRAM_BOT_TOKEN`.
   * Beide Bots einmalig im eigenen Telegram-Chat mit `/start` aktivieren.
4. **Eigene `TELEGRAM_CHAT_ID` ermitteln:** Eine bereits aus `invarix.de` bekannte Chat-ID kann direkt weiterverwendet werden (alternativ über `@userinfobot` oder die Telegram-API `getUpdates` auslesen und notieren).
5. **Anbindung an `invarix.de` durch den INVARIX-Admin:** Der INVARIX-Admin hinterlegt auf `invarix.de` ein persönliches Mandanten-Telemetrie-Token und schaltet für den Benutzer unter **Konto/Lab ➔ Mandanten- & Benutzerverwaltung ➔ Befugnisse** die Bereiche **Prop-Desk** und **Flotten-Cockpit** frei.

---

## 2. Basis-Software & Repositories

1. Arbeitsverzeichnis anlegen:
   ```bat
   mkdir "C:\Project Code"
   ```
2. **Python 3.11.9 (64-Bit)** für Windows installieren — im Installer zwingend den Haken **`Add python.exe to PATH`** setzen.
3. **Git for Windows** mit Standardoptionen installieren.
4. Eingabeaufforderung (`cmd.exe`) öffnen, in `C:\Project Code` wechseln und beide Repositories auf dem Branch `main` klonen:
   ```bat
   cd /d "C:\Project Code"
   git clone -b main [https://github.com/DEIN_GITHUB_ORG/aegis-mind-dashboard.git](https://github.com/DEIN_GITHUB_ORG/aegis-mind-dashboard.git) "Trading Dashboard"
   git clone -b main [https://github.com/DEIN_GITHUB_ORG/rsi-alert-bot.git](https://github.com/DEIN_GITHUB_ORG/rsi-alert-bot.git) "RSI Bot"
   ```
5. Benötigte Python-Pakete installieren:
   ```bat
   pip install MetaTrader5 aiohttp yfinance pandas numpy pytz python-dotenv
   ```

---

## 3. Broker-Terminals & NT8-Gateway

### A) MetaTrader 5 (FTMO Portable)
1. Den vorbereiteten Portable-Ordner **`MT5_FTMO`** vom USB-Stick direkt nach `C:\Project Code\MT5_FTMO` kopieren (umgeht die Cloudflare-403-Datacenter-Blockade beim Download auf VPS-IPs).
2. Eine Desktop-Verknüpfung zu `C:\Project Code\MT5_FTMO\terminal64.exe` erstellen und unter **Eigenschaften ➔ Ziel** den Parameter `/portable` anhängen:
   ```bat
   "C:\Project Code\MT5_FTMO\terminal64.exe" /portable
   ```
3. MT5 über diese Verknüpfung starten, unter **Extras ➔ Optionen ➔ Expert Advisors** den Punkt **Algo-Trading zulassen** aktivieren und das eigene FTMO-Konto verbinden.

### B) NinjaTrader 8 & `InvarixGateway.cs`
1. **NinjaTrader 8 Desktop** installieren und einmalig starten.
2. Die Datei `InvarixGateway.cs` aus dem Repository in folgenden Ordner kopieren:
   ```text
   C:\Users\<WINDOWS_USER>\Documents\NinjaTrader 8\bin\Custom\AddOns\
   ```
3. In NinjaTrader 8 **Neu ➔ NinjaScript-Editor** öffnen und mit **`F5`** kompilieren (muss ohne Fehler durchlaufen).
4. Im **Control Center ➔ Log** prüfen, dass das Gateway auf **`127.0.0.1:50005`** lauscht.
5. **Kontrakt-Rollover durchführen:** Unter **Tools ➔ Datenbankverwaltung (Database Management) ➔ Rollover** die aktuellen Front-Monate für **`MNQ`**, **`M6E`**, **`MCL`** und **`MGC`** einrichten bzw. aktualisieren. Das `InvarixGateway` löst aktive Kontraktmonate anschließend dynamisch auf.
6. **Hinweis zur Kontogröße in `ticker_config.json`:**
   * Bei einer **14-Tage-NT8-Demo** (Standard 50k): `"capital": 50000.0` und `"max_trailing_dd": 1500.0` eintragen.
   * Bei einer **MFFU 100k EOD-Challenge**: `"capital": 100000.0` und `"max_trailing_dd": 3000.0` belassen.

---

## 4. Mandant `murli` & Startskripte einrichten

1. Mandanten- und Queue-Ordner anlegen:
   ```bat
   mkdir "C:\Project Code\Trading Dashboard\users\murli"
   mkdir "C:\Project Code\Trading Dashboard\signals"
   ```
2. Vorlagen aus `Trading Dashboard\starter_kit\` an ihre Zielorte kopieren:
   * `executor.env.template` ➔ `C:\Project Code\Trading Dashboard\.env`
   * `rsi_alerts.env.template` ➔ `C:\Project Code\RSI Bot\.env`
   * `ticker_config.template.json` ➔ `C:\Project Code\Trading Dashboard\users\murli\ticker_config.json`
3. Alle drei kopierten Dateien öffnen und sämtliche Platzhalter (`DEIN_...`) durch die eigenen Tokens, Chat-IDs und Kontonummern ersetzen.
   * **Telemetrie-Anbindung (`Trading Dashboard\.env`):** `TELEMETRY_ENDPOINT_URL` ist bereits auf `https://invarix.de/api/telemetry/fleet` eingetragen. Hier muss nur noch der persönliche `TELEMETRY_SECRET_TOKEN` vom INVARIX-Admin eingesetzt werden, damit das eigene Live-Flotten-Cockpit auf `invarix.de` aktualisiert wird.
4. Die drei Batch-Dateien (`run_executor.bat`, `run_rsi_alerts.bat`, `disconnect_keepalive.bat`) aus `Trading Dashboard\starter_kit\` nach `C:\Project Code\` kopieren.

---

## 5. Ersttest & 24/7-Betrieb

1. **Trocken-Check der Testbatterie (NUR vor dem Einloggen aktiver Trial-/Live-Konten!):**
   ```bat
   cd /d "C:\Project Code\Trading Dashboard"
   python executor_daemon.py --test
   ```
   Alle Tests müssen ohne Abbruch durchlaufen. **Niemals** `--test` gegen ein scharfes Live- oder Challenge-Konto ausführen.
2. **Produktive Terminals verbinden:** MT5 (`/portable`) und NinjaTrader 8 starten und mit den jeweiligen Zielkonten verbinden.
3. **Daemons starten:** In `C:\Project Code\` beide Startskripte per Doppelklick starten:
   * `run_executor.bat`
   * `run_rsi_alerts.bat`
4. **Smartphone-Verifikation am neuen Ops-Bot:**
   * `/status` ➔ prüft NT8-, MT5- und Kill-Switch-Status.
   * `/fleet` ➔ prüft Live-Equity, Puffer und offene Positionen.
   * `/sim_semi` ➔ testet den 1-Tap-Freigabe-Button für `SEMI_AUTO` ohne echte Broker-Order.
5. **RDP sauber trennen (24/7-Schutz):**
   * Die Remote-Desktop-Sitzung **niemals** über das rote `X` schließen (friert Windows-GUIs ein).
   * Stattdessen ausschließlich **`disconnect_keepalive.bat`** per Rechtsklick **„Als Administrator ausführen“** starten — die Sitzung wird sauber an Konsole 0 übergeben und MT5/NT8 laufen unterbrechungsfrei weiter.