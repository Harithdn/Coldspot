# ColdSpot — Wi-Fi Coverage & Dead-Zone Mapping (Phase 1 MVP)

ColdSpot is a local web application for mapping Wi-Fi signal strength inside a
building. You create a survey for an area (for example a computer lab), record
Wi-Fi measurements at grid cells while you walk around, and ColdSpot shows a
colour-coded heatmap together with a list of weak cells and dead zones.

It is designed for Windows laptops and desktop computers and was built as a
Computer Networks & Communications college project.

---

## 1. Features

| Area | What Phase 1 does |
| --- | --- |
| **Wi-Fi reader** | Reads the network the computer is connected to (SSID, BSSID, signal %, approximate dBm, channel, radio type, IP address, default gateway, timestamp). Every value is labelled **measured** or **estimated**. |
| **Surveys** | Create, list, select and delete surveys (name, building, floor, grid size). Deleting a survey asks for confirmation and also removes its measurements. |
| **Measurement recording** | Pick a survey, click a grid cell, check the live Wi-Fi reading and press **Record measurement**. Several measurements per cell are allowed. Nothing is stored if live Wi-Fi information is unavailable. |
| **Signal classification** | Central, configurable thresholds: Excellent, Good, Fair, Weak and Dead Zone. |
| **Heatmap** | Interactive SVG grid: one colour per cell based on the average signal, empty cells shown distinctly, click (or Tab + Enter) a cell to see every measurement taken there, legend included, survey switcher. |
| **Dead-zone detection** | Lists weak cells and dead-zone cells with coordinates and average signal. Dead cells that share an edge are grouped into a zone. |
| **Dashboard** | Current Wi-Fi network, signal strength and quality, number of surveys, total measurements, detected dead zones and recent surveys. |

ColdSpot runs entirely on your computer. It loads no external scripts or fonts,
sends nothing anywhere, and never stores Wi-Fi passwords.

---

## 2. Requirements

- **Python 3.9 or newer** (developed and tested with Python 3.11).
- **Windows 10 / 11** with a Wi-Fi adapter — the primary target.
  Linux (`nmcli`) and macOS (`airport`) are supported on a best-effort basis.
- A modern browser (Edge, Chrome or Firefox).

---

## 3. Installation

Open a terminal in the project folder (the one that contains `app.py`).

**Windows — PowerShell**

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

**Windows — Command Prompt**

```bat
python -m venv .venv
.venv\Scripts\activate.bat
pip install -r requirements.txt
```

**Linux / macOS**

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

If PowerShell refuses to run the activation script, run
`Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass` first.

---

## 4. Running the application

```powershell
python app.py
```

Then open <http://127.0.0.1:5000> in your browser. The SQLite database
(`data/coldspot.db`) and its tables are created automatically the first time
the application starts.

`flask --app app run` works as well.

### Optional settings

All settings are environment variables; none of them are required.

| Variable | Default | Purpose |
| --- | --- | --- |
| `COLDSPOT_HOST` | `127.0.0.1` | Address the server binds to. |
| `COLDSPOT_PORT` | `5000` | Port the server listens on. |
| `COLDSPOT_DATABASE` | `data/coldspot.db` | SQLite database URL, e.g. `sqlite:///C:/coldspot/demo.db`. |
| `COLDSPOT_SECRET_KEY` | development key | Flask secret used for flash messages. Set it if the app is ever shared. |
| `COLDSPOT_MAX_GRID_SIZE` | `25` | Largest width/height (in cells) a survey may use. |
| `COLDSPOT_WIFI_TIMEOUT` | `5` | Seconds to wait for a system Wi-Fi command. |
| `COLDSPOT_RECENT_LIMIT` | `8` | Rows shown in the dashboard's recent tables. |
| `COLDSPOT_CSRF_PROTECT` | `1` | Set to `0` to turn off the CSRF token check on forms (not recommended). |
| `COLDSPOT_EXCELLENT_MIN_DBM` | `-50` | Lower bound of the Excellent band. |
| `COLDSPOT_GOOD_MIN_DBM` | `-65` | Lower bound of the Good band. |
| `COLDSPOT_FAIR_MIN_DBM` | `-75` | Lower bound of the Fair band. |
| `COLDSPOT_WEAK_MIN_DBM` | `-85` | Lower bound of the Weak band; below it is a dead zone. |
| `FLASK_DEBUG` | `0` | Set to `1` for auto-reload while developing. |

Example (PowerShell):

```powershell
$env:COLDSPOT_PORT = "8080"
$env:COLDSPOT_WEAK_MIN_DBM = "-82"
python app.py
```

---

## 5. How to use ColdSpot

1. **Create a survey** — *Surveys → New survey*. Enter a name, building, floor
   number and the grid size (for example 5 × 5). A preview shows the grid.
2. **Record measurements** — *Record Measurement*. Choose the survey, stand in
   the cell you want to measure, click that cell in the grid (or type its X and
   Y coordinates), check the live Wi-Fi panel and press **Record measurement**.
   The reading is taken from the computer at the moment you press the button.
   You can record the same cell several times; ColdSpot averages the readings.
3. **View the heatmap** — *Coverage Heatmap*. Each measured cell is coloured by
   its average signal. Select a cell to see its category and the individual
   measurements. Use the survey selector to switch between surveys.
4. **Review dead zones** — the heatmap page lists every weak cell and every
   dead-zone area with coordinates and average signal. Select a row to
   highlight those cells on the grid.

### Grid coordinates

Coordinates are **1-based**: `x` is the column and `y` is the row, so a 5 × 5
grid contains cells `(1, 1)` to `(5, 5)`. On the heatmap, columns are labelled
`X1 … Xn` across the top and rows `Y1 … Yn` down the side. A coordinate outside
the grid is rejected with a clear message.

---

## 6. How signal strength is handled

### Measured vs estimated

- **Measured** — reported directly by the operating system (SSID, BSSID,
  channel, radio type, IP address, gateway and, on Windows, the signal
  percentage).
- **Estimated** — derived from another value. Windows only reports a signal
  percentage, so the dBm value shown next to it is an estimate and is labelled
  as such everywhere (Wi-Fi panel, measurement list, heatmap details).

### Percentage → dBm

Microsoft's WLAN API documents the signal-quality percentage as `0 %` =
`-100 dBm` and `100 %` = `-50 dBm`. ColdSpot uses that linear mapping:

```text
dBm = (percentage / 2) - 100        e.g. 72 % -> -64 dBm
```

The real RSSI can differ by a few dB because the percentage comes from the
wireless driver. On Linux, `iw` reports the RSSI directly; ColdSpot then uses
the measured value and marks the percentage as estimated.

### Categories

| Category | Default rule |
| --- | --- |
| Excellent | ≥ -50 dBm |
| Good | -65 to -50 dBm |
| Fair | -75 to -65 dBm |
| Weak | -85 to -75 dBm |
| Dead Zone | < -85 dBm |

A value exactly on a boundary belongs to the stronger band (-50 dBm is
Excellent, -65 dBm is Good, and so on). All thresholds live in
`services/signal_analyzer.py` (`SignalThresholds`) and can be changed with the
environment variables listed above — nothing else in the application
hard-codes them.

---

## 7. Dead-zone detection

- A cell is a **dead-zone cell** when the average of its measurements is below
  the dead-zone threshold (default `-85 dBm`).
- A cell is a **weak cell** when its average falls in the Weak band. Weak cells
  are always reported individually and never merged into a zone.
- Dead-zone cells that share an edge (up, down, left or right) form one
  **dead zone**. Diagonal neighbours are not merged, and a single dead cell is
  reported as an isolated one-cell zone, so a zone never claims more area than
  the measurements support.
- The dashboard and heatmap show the number of dead zones, the number of
  dead-zone cells and the number of weak cells, plus the coordinates and
  average signal of each area.

---

## 8. Wi-Fi reader

The reader runs only when you open a page that needs it or record a
measurement — there is no background scanning, and ColdSpot never scans for
other networks or devices.

| Platform | Commands used | Notes |
| --- | --- | --- |
| Windows | `netsh wlan show interfaces`, `ipconfig` | Primary implementation. `netsh` provides the connection details; `ipconfig` provides the IPv4 address and default gateway. |
| Linux | `nmcli`, `iw`, `ip` | `nmcli` provides the connection, `iw` adds a measured dBm value when installed, `ip` provides the address and gateway. |
| macOS | `airport -I`, `route`, `ipconfig` | Best effort; newer macOS versions no longer ship `airport`. |

Disconnected Wi-Fi, a missing adapter, a missing signal reading, a missing
system command, a timeout and an unsupported operating system are all reported
as a readable message instead of an error page.

**Non-English Windows:** `netsh` prints translated labels. The parser expects
the English labels (`State`, `SSID`, `BSSID`, `Signal`, `Channel`,
`Radio type`). If your Windows uses another language, add the matching labels
to `NETSH_LABELS` in `services/wifi_scanner.py`.

---

## 9. Project structure

```text
coldspot/
├── app.py                     # Application factory and entry point
├── requirements.txt           # Runtime dependencies
├── requirements-dev.txt       # Adds pytest
├── pytest.ini
├── README.md
├── config/
│   └── config.py              # Settings (environment variables)
├── services/
│   ├── wifi_scanner.py        # Wi-Fi reader (Windows / Linux / macOS)
│   ├── signal_analyzer.py     # Thresholds, classification, averaging, dead zones
│   ├── coverage.py            # Survey statistics and heatmap payload
│   ├── validators.py          # Survey and grid-coordinate validation
│   └── csrf.py                # CSRF token for the forms
├── models/
│   └── database.py            # SQLAlchemy models (Survey, Measurement)
├── routes/
│   ├── dashboard.py           # /
│   ├── survey.py              # /surveys/…
│   ├── measurement.py         # /measure, /wifi/panel
│   └── heatmap.py             # /heatmap, /api/surveys/<id>/heatmap
├── templates/                 # Jinja2 HTML templates
│   ├── base.html, dashboard.html, surveys.html, create_survey.html,
│   │   confirm_delete.html, measure.html, heatmap.html
│   ├── macros.html            # Shared badges, legend, stat cards
│   ├── partials/              # Wi-Fi panel
│   └── errors/                # 400, 404 and 500 pages
├── static/
│   ├── css/style.css          # Custom responsive styles (no frameworks)
│   └── js/                    # app.js, measure.js, heatmap.js
├── data/                      # SQLite database is created here
└── tests/                     # pytest suite
```

### Routes

| Method | URL | Purpose |
| --- | --- | --- |
| GET | `/` | Dashboard |
| GET | `/surveys/` | Survey list |
| GET, POST | `/surveys/new` | Create a survey |
| GET | `/surveys/<id>/delete` | Delete confirmation page |
| POST | `/surveys/<id>/delete` | Delete a survey and its measurements |
| GET | `/measure` | Measurement page (`?survey_id=`, `&x=`, `&y=`) |
| POST | `/measure` | Record a measurement |
| GET | `/wifi/panel` | HTML fragment used by the Refresh buttons |
| GET | `/heatmap` | Heatmap page (`?survey_id=`, `&cell=x,y`) |
| GET | `/api/surveys/<id>/heatmap` | Heatmap data as JSON |

### Database

Two tables, created automatically with SQLAlchemy:

- **surveys** — `id`, `name`, `building`, `floor`, `grid_width`, `grid_height`, `created_at`
- **measurements** — `id`, `survey_id`, `x`, `y`, `ssid`, `bssid`, `signal_dbm`,
  `signal_percent`, `signal_dbm_estimated`, `channel`, `ip_address`, `gateway`, `timestamp`

`measurements.survey_id` is a foreign key to `surveys.id`; deleting a survey
deletes its measurements. Timestamps are stored in the computer's local time.
To start over, stop the application and delete `data/coldspot.db`.

---

## 10. Testing

```powershell
pip install -r requirements-dev.txt
pytest
```

The suite (199 tests) uses a temporary SQLite database and recorded command
output, so it runs on any operating system and never touches a real network.
It covers:

- signal classification at every threshold boundary and with custom thresholds,
- signal averaging (including several measurements in one cell),
- percentage ↔ dBm conversion,
- the Windows `netsh` / `ipconfig` parsers and the Linux/macOS parsers,
- disconnected, unsupported, missing-signal, timeout and missing-tool cases,
- survey creation and validation, measurement storage, cascade delete,
- grid-coordinate validation,
- dead-zone detection and grouping, empty surveys,
- every route, including error handling for invalid input and database errors,
- CSRF protection of the forms.

---

## 11. Troubleshooting

| Symptom | What to do |
| --- | --- |
| "Wi-Fi is not connected" | Connect to a Wi-Fi network and press **Refresh**. |
| "the system did not report a signal strength" | Reconnect to the network or restart the Wi-Fi adapter; ColdSpot will not record a measurement without a signal value. |
| All Wi-Fi values show "Not available" on Windows | Make sure a wireless adapter is enabled. If Windows is not in English, see the note in section 8. |
| "'nmcli' was not found" (Linux) | Install NetworkManager (`nmcli`), or run ColdSpot on Windows. |
| "Port 5000 is already in use" | Start with another port: `$env:COLDSPOT_PORT = "8080"; python app.py`. |
| Database error | Check that the `data` folder is writable and that no other copy of ColdSpot is using the same database file. |
| `python` is not recognised | Install Python from python.org and tick "Add python.exe to PATH". |

---

## 12. Scope

This repository contains **Phase 1 only**. The following are intentionally not
implemented: floor-plan uploads, signal history graphs, coverage score,
multiple-network comparison, network diagnostics, internet-outage detection,
LAN device discovery, channel analysis, router placement recommendations or
simulation, traffic dashboards, PDF/CSV reports and demo modes.

ColdSpot only reads information about the network the computer is already
connected to. It does not scan other networks, probe other devices, intercept
traffic or store Wi-Fi passwords.

There is no login, because the application is meant to run on your own
machine. To stop another web page from sending forms to ColdSpot in your
browser's name, every form carries a CSRF token that is checked on submission
(`services/csrf.py`). The built-in Flask development server is intended for
local use; do not expose it to a network without a production WSGI server and
a proper `COLDSPOT_SECRET_KEY`.
