# ColdSpot — Wi-Fi Coverage & Dead-Zone Mapping (Phase 2)

ColdSpot is a local web application for mapping Wi-Fi signal strength inside a
building. You create a survey for an area (for example a computer lab), either
walk a reference grid or click positions on an uploaded floor plan, record
Wi-Fi measurements, and ColdSpot shows a colour-coded coverage map, historical
charts, a coverage score, network comparisons, analytics and exportable survey
reports.

Phase 1 (grid surveys, measurement recording, classification, dead zones,
heatmap) is still the foundation; Phase 2 adds floor-plan mapping, signal
history, the ColdSpot Coverage Score, network comparison, enhanced heatmaps,
analytics and PDF/CSV/JSON reports on top of it. Nothing from Phase 1 was
replaced or removed.

It is designed for Windows laptops and desktop computers and was built as a
Computer Networks & Communications college project.

---

## 1. Features

| Area | What ColdSpot does |
| --- | --- |
| **Wi-Fi reader** | Reads the network the computer is connected to (SSID, BSSID, signal %, approximate dBm, channel, frequency and security when the OS reports them, radio type, IP address, default gateway, timestamp). Every value is labelled **measured** or **estimated**. A nearby-network list (SSID, BSSID, signal, channel, frequency, security) is read from the operating system only when you ask for it. |
| **Surveys** | Create, edit, list, select and delete surveys (name, building, floor, reference grid, mapping mode, floor-plan image and dimensions). Deleting a survey asks for confirmation and also removes its measurements and floor-plan image. |
| **Measurement recording** | Pick a survey, click a grid cell (or a point on the floor plan), check the live Wi-Fi reading and press **Record measurement**. Several measurements per location are allowed and averaged. Nothing is stored if live Wi-Fi information is unavailable. |
| **Signal classification** | Central, configurable thresholds: Excellent, Good, Fair, Weak and Dead Zone. They can be changed on the *Settings* page or with environment variables. |
| **Floor-plan mapping** | Optional PNG/JPG/JPEG floor plan per survey, validated and re-encoded by Pillow. Click the plan to create measurement points stored as normalized 0–1 coordinates, place or move the router/access-point marker, show or hide the interpolated heat overlay, and record a live reading at any point. |
| **Heatmap** | Grid or floor-plan view. Grid cells show measured averages; empty cells stay clearly empty. On a floor plan, actual measurement dots are drawn over an optional inverse-distance-weighted (IDW) *estimate* that is always labelled as estimated. Legend, selected-point details, signal-threshold slider, survey switcher and router marker included. |
| **Dead-zone detection** | Lists weak cells and dead-zone cells with coordinates and average signal. Dead cells that share an edge are grouped into a zone. |
| **Signal history** | Filter by survey, location, SSID, BSSID, date and time. Shows minimum, maximum, average and variation (population standard deviation) and Chart.js charts for signal over time, variation at a selected location and a comparison of two chosen periods. |
| **ColdSpot Coverage Score** | An application-defined 0–100 score built from measured locations only, with an explainable formula, quality category, acceptable/weak/dead-zone percentages, average signal and an explicit unavailable/preliminary state. |
| **Network comparison** | Groups a survey's measurements by access point (BSSID first, SSID only when no BSSID exists), compares average/best/worst signal, weak and dead-zone locations, acceptable coverage and coverage score, and compares matched locations where the two networks were measured in the same place. |
| **Analytics** | Per-survey signal distribution, coverage-quality breakdown, signal statistics and dead-zone analysis (including the poorest measured locations). |
| **Reports** | Per-survey report preview and exports: a formatted **PDF** (survey details, coverage summary, heatmap image, weak areas, historical analysis, measurement-based recommendations), plus **CSV** and **JSON** exports of the measurements. |
| **Dashboard** | Current Wi-Fi network, signal strength and quality, number of surveys, total measurements, average coverage score, detected dead zones and recent surveys. |

ColdSpot runs entirely on your computer. It loads no external scripts or fonts
(Chart.js is bundled in `static/vendor/`), sends nothing anywhere, and never
stores Wi-Fi passwords.

---

## 2. Requirements

- **Python 3.9 or newer** (developed and tested with Python 3.11).
- **Windows 10 / 11** with a Wi-Fi adapter — the primary target.
  Linux (`nmcli`) and macOS (`airport`) are supported on a best-effort basis.
- A modern browser (Edge, Chrome or Firefox).

Python packages: Flask, Flask-SQLAlchemy, SQLAlchemy, Pillow (floor-plan
images and the report heatmap) and reportlab (PDF export). See
`requirements.txt`.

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

---

## 4. Running the application

```powershell
python app.py
```

Then open <http://127.0.0.1:5000> in your browser. The SQLite database
(`data/coldspot.db`) and its tables are created automatically the first time
the application starts.

`flask --app app run` works as well.

### Upgrading a Phase 1 database

Phase 2 only adds columns, tables and indexes. On start-up,
`services/migrations.py` inspects the existing SQLite file and runs additive
`ALTER TABLE ... ADD COLUMN` / `CREATE INDEX IF NOT EXISTS` statements for
anything that is missing (floor-plan fields on surveys, normalized coordinates
and network metadata on measurements, the `settings` table). Nothing is
dropped or renamed, existing rows keep their data, old surveys become
`mapping_mode = 'grid'` and old measurements keep their grid coordinates and
timestamps. The migration is idempotent, so it is safe to start the
application repeatedly, and a Phase 2 database needs no manual step.

### Floor-plan uploads

Uploaded images are stored outside `static/` in `data/uploads/floorplans/` and
served through a validating route. Every upload is checked by Pillow and
**re-encoded** to a new PNG/JPEG file with a random name, so a script renamed
to `.png` is rejected instead of stored. PNG, JPG and JPEG are the only
accepted formats; files larger than 8 MB or images wider/taller than 4000 px
are rejected or scaled down.

### Optional settings

All settings are environment variables; none of them are required.

| Variable | Default | Purpose |
| --- | --- | --- |
| `COLDSPOT_HOST` | `127.0.0.1` | Address the server binds to. |
| `COLDSPOT_PORT` | `5000` | Port the server listens on. |
| `COLDSPOT_DATABASE` | `data/coldspot.db` | SQLite database URL, e.g. `sqlite:///C:/coldspot/demo.db`. |
| `COLDSPOT_SECRET_KEY` | development key | Flask secret used for flash messages and the CSRF token. Set it if the app is ever shared. |
| `COLDSPOT_MAX_GRID_SIZE` | `25` | Largest width/height (in cells) a survey may use. |
| `COLDSPOT_WIFI_TIMEOUT` | `5` | Seconds to wait for a system Wi-Fi command. |
| `COLDSPOT_RECENT_LIMIT` | `8` | Rows shown in the dashboard's recent tables. |
| `COLDSPOT_CSRF_PROTECT` | `1` | Set to `0` to turn off the CSRF token check on forms (not recommended). |
| `COLDSPOT_UPLOAD_FOLDER` | `data/uploads/floorplans` | Where floor-plan images are stored. |
| `COLDSPOT_MAX_FLOORPLAN_BYTES` | `8388608` | Largest accepted floor-plan upload (8 MB). |
| `COLDSPOT_MAX_FLOORPLAN_DIMENSION` | `4000` | Images larger than this are scaled down. |
| `COLDSPOT_EXCELLENT_MIN_DBM` | `-50` | Lower bound of the Excellent band. |
| `COLDSPOT_GOOD_MIN_DBM` | `-65` | Lower bound of the Good band. |
| `COLDSPOT_FAIR_MIN_DBM` | `-75` | Lower bound of the Fair band. |
| `COLDSPOT_WEAK_MIN_DBM` | `-85` | Lower bound of the Weak band; below it is a dead zone. |
| `COLDSPOT_SCORE_WEIGHT_SIGNAL` | `0.45` | Coverage-score weight for signal quality. |
| `COLDSPOT_SCORE_WEIGHT_COVERAGE` | `0.35` | Coverage-score weight for acceptable coverage. |
| `COLDSPOT_SCORE_WEIGHT_WEAK` | `0.20` | Coverage-score weight for weak-signal concentration. |
| `COLDSPOT_SCORE_DEAD_PENALTY` | `0.5` | Strength of the dead-zone penalty multiplier. |
| `COLDSPOT_MIN_MEASUREMENTS_FOR_SCORE` | `3` | Below this the score is unavailable. |
| `COLDSPOT_MIN_LOCATIONS_FOR_SCORE` | `2` | Below this the score is unavailable. |
| `COLDSPOT_HISTORY_MAX_POINTS` | `1000` | Maximum points drawn in a history chart (statistics always use every measurement). |
| `FLASK_DEBUG` | `0` | Set to `1` for auto-reload while developing. |

Thresholds and coverage-score weights saved on the *Settings* page are stored
in the database and take precedence over the environment defaults. Settings are
never used to store Wi-Fi credentials.

Example (PowerShell):

```powershell
$env:COLDSPOT_PORT = "8080"
$env:COLDSPOT_WEAK_MIN_DBM = "-82"
python app.py
```

---

## 5. How to use ColdSpot

1. **Create a survey** — *Surveys → New survey*. Enter a name, building, floor
   number and the grid size (for example 5 × 5). Choose **Grid-based mapping**
   or **Floor-plan-based mapping**; in floor-plan mode you can upload a PNG,
   JPG or JPEG image and give the plan's width and height in metres (optional,
   used for readable coordinates). A preview shows the grid.
2. **Record measurements** — *Record Measurement*. Choose the survey, stand in
   the cell you want to measure, click that cell in the grid (or type its X and
   Y coordinates), check the live Wi-Fi panel and press **Record measurement**.
   The reading is taken from the computer at the moment you press the button.
   You can record the same cell several times; ColdSpot averages the readings.
3. **Map on a floor plan** — open *Coverage Map* for a floor-plan survey. Click
   an empty spot to choose a new measurement point, select an existing point to
   inspect it, press **Record live measurement** to take a reading there, or use
   **Place / move router** and click the plan to mark the access point. Toggle
   the heat overlay and point markers as needed. Points are stored as
   normalized coordinates, so they stay in place when the image is resized.
4. **View the heatmap** — *Coverage Map*. Each measured cell (or point) is
   coloured by its average signal, empty cells are shown distinctly, and the
   legend, the signal-threshold slider and the selected-point details make the
   map readable. Use the survey selector to switch between surveys.
5. **Review the score** — the same page shows the **ColdSpot Coverage Score**,
   its quality category, the acceptable/weak/dead-zone percentages, the average
   signal and an explanation of the formula. With too few measurements the
   score is reported as unavailable or preliminary instead of being invented.
6. **Look at history** — *Signal History* filters by location, SSID, BSSID,
   date and time, shows min/max/average/variation and draws signal-over-time,
   location-variation and period-comparison charts.
7. **Compare networks** — *Networks* lists the access points measured in a
   survey, lets you choose two, shows their coverage summaries side by side and
   compares the locations both were measured at. The nearby-network list is
   read from the OS only when you press **Scan nearby networks**; to record for
   another network you first connect to it, then use the **Record** link.
8. **Review dead zones and analytics** — the heatmap page lists every weak cell
   and dead-zone area; *Analytics* adds distribution, coverage-quality,
   statistics and dead-zone charts.
9. **Export a report** — *Reports* opens a preview and offers **PDF**, **CSV**
   and **JSON** downloads.

### Grid coordinates and floor-plan coordinates

Grid coordinates are **1-based**: `x` is the column and `y` is the row, so a
5 × 5 grid contains cells `(1, 1)` to `(5, 5)`. On the heatmap, columns are
labelled `X1 … Xn` across the top and rows `Y1 … Yn` down the side. A
coordinate outside the grid is rejected with a clear message.

Floor-plan coordinates are **normalized**: `(0, 0)` is the top-left corner and
`(1, 1)` the bottom-right, independent of the image's pixel size. When the plan
has real dimensions the position is also shown in metres. Every floor-plan
measurement still stores the matching reference-grid cell, so grid statistics,
history and exports keep working whichever mode you use. No GPS is required.

---

## 6. How signal strength is handled

### Measured vs estimated vs simulated

- **Measured** — reported directly by the operating system (SSID, BSSID,
  channel, frequency and security when available, radio type, IP address,
  gateway and, on Windows, the signal percentage), or the RSSI value the
  operating system reports on Linux.
- **Estimated** — derived from another value. Windows only reports a signal
  percentage, so the dBm value shown next to it is an estimate and is labelled
  as such everywhere (Wi-Fi panel, measurement list, heatmap details, CSV).
- **Interpolated** — the colour *between* floor-plan measurement points in the
  optional heat overlay is an inverse-distance-weighted estimate. It is drawn
  as a separate overlay, never stored in the database, never exported as a
  measurement and never counted as coverage. The dots are the measurements.
- **Nothing is simulated.** ColdSpot has no demo mode and never invents readings
  or history; when there is no data you get an explicit empty state.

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
`services/signal_analyzer.py` (`SignalThresholds`) and can be changed on the
*Settings* page or with the environment variables listed above — nothing else
in the application hard-codes them.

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
- A survey with no dead zones is reported as such ("No dead zones detected")
  instead of showing an empty table.

---

## 8. The ColdSpot Coverage Score

**The ColdSpot Coverage Score is an application-defined metric, not an
industry-standard Wi-Fi score.** It exists to summarise a survey's stored
measurements in one number, and its formula is shown in the application
(*Coverage Map → How the ColdSpot Coverage Score is calculated*, and the
*Settings* page, which also lets you change the weights).

How it is calculated — measurements only:

1. Every measurement is grouped into its physical location (the grid cell, or
   the normalized floor-plan point), and each location is represented by the
   **average** of its readings.
2. Three components are calculated in the range 0–1:
   - `signal_quality` — the mean location signal, normalized between the
     dead-zone threshold (0) and the excellent threshold (1):
     `(average_dbm - weak_min) / (excellent_min - weak_min)`, clamped to 0–1.
   - `acceptable_coverage` — the share of measured locations whose average is
     Fair or better.
   - `weak_concentration` — the share of measured locations in the Weak or
     Dead Zone bands; the score uses `1 - weak_concentration`.
3. They are combined with configurable weights and a dead-zone penalty:

```text
base  = (w_signal * signal_quality
         + w_coverage * acceptable_coverage
         + w_weak * (1 - weak_concentration)) / (w_signal + w_coverage + w_weak)
score = 100 * base * (1 - dead_penalty * dead_zone_share)
```

The result is clamped to 0–100 and mapped to a quality category: Excellent ≥ 85,
Good ≥ 70, Fair ≥ 55, Weak ≥ 40, otherwise Poor.

Rules that keep it honest:

- **Empty grid cells are never counted as strong coverage.** Percentages are
  shares of *measured* locations; `measured_area_percent` separately reports how
  much of the reference grid has been measured.
- With fewer than 3 measurements or fewer than 2 locations (configurable) the
  score is **unavailable** and the page says why.
- Small samples (fewer than 5 measurements or 3 locations) are marked
  **preliminary**.
- Interpolated values never enter the calculation.

---

## 9. Signal history

The history page reads the `measurements` table directly, in timestamp order.
Filters: survey, location (grid cell or floor-plan point), SSID, BSSID, start/end
date and start/end time. It shows the number of readings, minimum, maximum,
average, signal variation (population standard deviation) and the time range,
and draws three Chart.js charts:

1. signal strength over time (dBm),
2. variation at the selected location,
3. a comparison of two user-chosen periods, plotted against reading number so
   periods with different lengths remain comparable.

Charts use the real timestamps and measured values. Long series are evenly
down-sampled for drawing only (statistics always use every measurement), and a
caption states how many points of how many are shown. With no matching
measurements, or only one, the page says so instead of drawing an empty axis.

---

## 10. Network comparison

- Measurements are grouped by **BSSID** whenever the operating system reports
  one; the SSID alone is used only as a fallback, and those rows are tagged
  "SSID-level". Two networks with the same SSID are **not** assumed to be the
  same access point.
- For each network the page shows readings, locations, average/best/worst
  signal, weak and dead-zone locations, acceptable coverage, channels, security
  and the coverage score, plus a chart.
- Selecting *Network A* and *Network B* compares them. Locations measured on
  both networks are compared directly (difference in dBm per location). When the
  two networks were measured at different locations, that is stated plainly and
  the matched-location comparison is marked unavailable; partial overlap is
  labelled as partial.
- To measure another network, connect the computer to it first and use the
  **Record** link; the server verifies the current connection matches the
  selected SSID/BSSID before storing a reading, so a comparison cannot silently
  mix networks. ColdSpot never changes networks itself.
- **Channel utilisation is not measured.** ColdSpot reports the channel and
  frequency the OS provides; it does not claim to measure channel utilisation,
  interference or airtime.

---

## 11. Reports and exports

*Reports* → choose a survey:

- **Preview** — survey information (name, building, floor, date, networks,
  measurement count), coverage summary (score, average/best/worst signal,
  coverage and dead-zone percentages), the heatmap image, weak areas with their
  coordinates and category, historical statistics when there is enough data, and
  recommendations.
- **PDF** (`/reports/<id>/export.pdf`) — the same content as a formatted
  reportlab document, including the rendered heatmap image.
- **CSV** (`/reports/<id>/export.csv`) — one row per measurement with timestamp,
  grid and normalized coordinates, location label, SSID, BSSID, signal,
  measured/estimated flag, percentage, channel, frequency, security, IP and
  gateway.
- **JSON** (`/reports/<id>/export.json`) — survey, coverage score, statistics
  and every measurement, with a notice explaining that the score is an
  application metric and interpolated values are not included.

Recommendations are rule-based observations about the stored measurements (for
example "the poorest measured location is (4, 2) at -90.0 dBm" or "record more
locations before making placement decisions"). They are suggestions to test,
not guarantees, and the report says so.

---

## 12. Wi-Fi reader and nearby networks

The reader runs only when you open a page that needs it or record a
measurement — there is no background scanning. The nearby-network list is read
from the operating system's existing scan results only when you press **Scan
nearby networks** on the *Networks* page. ColdSpot never sends probe requests,
changes channels, deauthenticates clients, captures packets or asks for
passwords.

| Platform | Commands used | Notes |
| --- | --- | --- |
| Windows | `netsh wlan show interfaces`, `ipconfig`; `netsh wlan show networks mode=bssid` for the nearby list | Primary implementation. `netsh` provides the connection details; `ipconfig` provides the IPv4 address and default gateway. |
| Linux | `nmcli`, `iw`, `ip`; `nmcli` for the nearby list | `nmcli` provides the connection, `iw` adds a measured dBm value when installed, `ip` provides the address and gateway. |
| macOS | `airport -I`, `route`, `ipconfig` | Best effort; newer macOS versions no longer ship `airport`. |

Disconnected Wi-Fi, a missing adapter, a missing signal reading, a missing
system command, a timeout and an unsupported operating system are all reported
as a readable message instead of an error page.

**Non-English Windows:** `netsh` prints translated labels. The parser expects
the English labels (`State`, `SSID`, `BSSID`, `Signal`, `Channel`,
`Radio type`). If your Windows uses another language, add the matching labels
to `NETSH_LABELS` in `services/wifi_scanner.py`.

---

## 13. Project structure

```text
coldspot/
├── app.py                     # Application factory, blueprint and filter registration
├── requirements.txt           # Runtime dependencies
├── requirements-dev.txt       # Adds pytest
├── pytest.ini
├── README.md
├── config/
│   └── config.py              # Settings (environment variables)
├── services/
│   ├── wifi_scanner.py        # Wi-Fi reader (Windows / Linux / macOS) + nearby list
│   ├── signal_analyzer.py     # Thresholds, classification, averaging, dead zones
│   ├── coverage.py            # Survey statistics and grid heatmap payload
│   ├── floorplan.py           # Upload validation, normalized coordinates, file helpers
│   ├── floorplan_map.py       # Floor-plan map payload (points, router, legend)
│   ├── scoring.py             # ColdSpot Coverage Score (documented formula)
│   ├── history.py             # History filters, statistics, chart series
│   ├── networks.py            # Network identity, summaries and comparison
│   ├── analytics.py           # Per-survey distribution and dead-zone analytics
│   ├── heatmap_image.py       # Server-side heatmap image for reports
│   ├── reports.py             # CSV/JSON exports and the PDF report
│   ├── settings_store.py      # Persisted thresholds and score weights
│   ├── migrations.py          # Additive, idempotent schema upgrades
│   ├── validators.py          # Survey and grid-coordinate validation
│   └── csrf.py                # CSRF token for the forms
├── models/
│   └── database.py            # SQLAlchemy models (Survey, Measurement, Setting)
├── routes/
│   ├── dashboard.py           # /
│   ├── survey.py              # /surveys/… (create, edit, floor plan, router)
│   ├── measurement.py         # /measure, /measure/floorplan, /wifi/panel
│   ├── heatmap.py             # /heatmap, /api/surveys/<id>/…
│   ├── history.py             # /history, /api/history
│   ├── networks.py            # /networks, /api/networks…
│   ├── analytics.py           # /analytics, /api/surveys/<id>/analytics
│   ├── reports.py             # /reports/<id>, exports
│   └── settings.py            # /settings
├── templates/                 # Jinja2 HTML templates
│   ├── base.html, dashboard.html, surveys.html, create_survey.html,
│   │   edit_survey.html, confirm_delete.html, measure.html, heatmap.html,
│   │   history.html, networks.html, analytics.html, reports.html,
│   │   report_preview.html, settings.html
│   ├── macros.html            # Shared badges, legend, stat cards
│   ├── partials/              # Wi-Fi panel
│   └── errors/                # 400, 404 and 500 pages
├── static/
│   ├── css/style.css          # Custom responsive styles (no frameworks)
│   ├── js/                    # app.js, measure.js, heatmap.js, floorplan.js,
│   │                          # history.js, networks.js, analytics.js
│   └── vendor/chart.umd.js    # Bundled Chart.js (served locally, no CDN)
├── data/                      # SQLite database and uploaded floor plans
└── tests/                     # pytest suite
```

### Routes

| Method | URL | Purpose |
| --- | --- | --- |
| GET | `/` | Dashboard |
| GET | `/surveys/` | Survey list |
| GET, POST | `/surveys/new` | Create a survey (optionally with a floor plan) |
| GET, POST | `/surveys/<id>/edit` | Edit a survey, mapping mode and dimensions |
| POST | `/surveys/<id>/floorplan` | Upload or replace the floor-plan image |
| POST | `/surveys/<id>/floorplan/delete` | Remove the floor-plan image |
| POST | `/surveys/<id>/router` | Place, move or clear the router marker |
| GET | `/surveys/floorplans/<filename>` | Serve a validated floor-plan image |
| GET | `/surveys/<id>/delete` | Delete confirmation page |
| POST | `/surveys/<id>/delete` | Delete a survey, its measurements and its image |
| GET | `/measure` | Measurement page (`?survey_id=`, `&x=`, `&y=`) |
| POST | `/measure` | Record a grid measurement |
| POST | `/measure/floorplan` | Record a measurement at normalized coordinates |
| GET | `/wifi/panel` | HTML fragment used by the Refresh buttons |
| GET | `/heatmap` | Coverage map (`?survey_id=`, `&cell=x,y`, `&point=nx,ny`) |
| GET | `/api/surveys/<id>/heatmap` | Grid heatmap data as JSON |
| GET | `/api/surveys/<id>/floorplan` | Floor-plan points, router and legend as JSON |
| GET | `/api/surveys/<id>/score` | Coverage score and its explanation |
| GET | `/history` | Signal history page and its filters |
| GET | `/api/history` | Filtered history statistics and chart series |
| GET | `/networks` | Network comparison (`?survey_id=`, `first=`, `second=`, `scan=1`) |
| GET | `/api/networks` | Network summaries and comparison as JSON |
| GET | `/api/networks/nearby` | The OS's nearby-network list as JSON |
| GET | `/analytics` | Per-survey analytics |
| GET | `/api/surveys/<id>/analytics` | Analytics data as JSON |
| GET | `/reports` | Report list |
| GET | `/reports/<id>` | Report preview |
| GET | `/reports/<id>/heatmap.png` | Heatmap image used in the report |
| GET | `/reports/<id>/export.pdf` | PDF report |
| GET | `/reports/<id>/export.csv` | CSV measurement export |
| GET | `/reports/<id>/export.json` | JSON export |
| GET, POST | `/settings` | Signal thresholds and coverage-score weights |

### Database

Three tables, created automatically with SQLAlchemy and upgraded additively
for Phase 1 databases:

- **surveys** — `id`, `name`, `building`, `floor`, `grid_width`, `grid_height`,
  `created_at`, plus the Phase 2 fields `mapping_mode` (`grid`/`floorplan`),
  `floorplan_image`, `floorplan_original_name`, `floorplan_width_m`,
  `floorplan_height_m`, `router_x`, `router_y` (normalized 0–1).
- **measurements** — `id`, `survey_id`, `x`, `y`, `ssid`, `bssid`,
  `signal_dbm`, `signal_percent`, `signal_dbm_estimated`, `channel`,
  `ip_address`, `gateway`, `timestamp`, plus `norm_x`, `norm_y`,
  `frequency_mhz`, `security`.
- **settings** — `key`, `value` (JSON), `updated_at`; stores the signal
  thresholds and the coverage-score weights chosen on the Settings page.

`measurements.survey_id` is a foreign key to `surveys.id`; deleting a survey
deletes its measurements (and removes its floor-plan image from disk).
Indexes cover `(survey_id, x, y)`, `(survey_id, timestamp)`,
`(survey_id, ssid, bssid)` and `(survey_id, norm_x, norm_y)` so history,
network and floor-plan queries stay fast on large surveys. Timestamps are
stored in the computer's local time. To start over, stop the application and
delete `data/coldspot.db`.

---

## 14. Testing

```powershell
pip install -r requirements-dev.txt
pytest
```

The suite (379 tests) uses a temporary SQLite database, a temporary upload
folder and recorded command output, so it runs on any operating system and
never touches a real network. It covers:

Phase 1 — signal classification at every threshold boundary and with custom
thresholds, averaging, percentage ↔ dBm conversion, the `netsh` / `ipconfig` /
`nmcli` / `airport` parsers, disconnected/unsupported/missing-signal/timeout
cases, survey creation and validation, measurement storage, cascade delete,
grid-coordinate validation, dead-zone detection and grouping, every route,
CSRF protection, and database-error handling.

Phase 2 — floor-plan upload validation (formats, spoofed files, truncation,
size limits, path traversal), coordinate normalization and round-tripping,
floor-plan measurement storage and router placement, signal-history filters and
statistics, period comparison, the coverage score (including empty, single
measurement, preliminary and no-dead-zone surveys), network grouping by BSSID
and comparison (same, partial and different locations, missing metadata), the
grid and floor-plan heatmap payloads, analytics, threshold and weight settings,
CSV/JSON/PDF exports, and the additive migration of a real Phase 1 database
(including running every Phase 1 page against it afterwards).

---

## 15. Troubleshooting

| Symptom | What to do |
| --- | --- |
| "Wi-Fi is not connected" | Connect to a Wi-Fi network and press **Refresh**. |
| "the system did not report a signal strength" | Reconnect to the network or restart the Wi-Fi adapter; ColdSpot will not record a measurement without a signal value. |
| All Wi-Fi values show "Not available" on Windows | Make sure a wireless adapter is enabled. If Windows is not in English, see the note in section 12. |
| "'nmcli' was not found" (Linux) | Install NetworkManager (`nmcli`), or run ColdSpot on Windows. |
| "Floor-plan images must be PNG, JPG or JPEG files" | Convert the image first; a renamed file with another format is rejected on purpose. |
| "The image is too large" | Compress or resize the plan (limit is 8 MB; larger images are scaled to 4000 px). |
| "Upload a floor plan before recording floor-plan measurements" | Upload the image on *Surveys → Edit*, or switch the survey back to grid mapping. |
| Score shows "N/A" | Fewer than 3 measurements at 2 locations. Record more, or adjust the minimums on *Settings*. |
| No networks listed on *Networks* | The OS reported no scan results, or the command is unavailable; the page shows the reason. Press **Scan nearby networks**. |
| "Port 5000 is already in use" | Start with another port: `$env:COLDSPOT_PORT = "8080"; python app.py`. |
| Database error | Check that the `data` folder is writable and that no other copy of ColdSpot is using the same database file. |
| `python` is not recognised | Install Python from python.org and tick "Add python.exe to PATH". |

---

## 16. Scope and safety

Phase 2 implements: floor-plan upload and mapping, signal history, the ColdSpot
Coverage Score, multiple-network comparison, the enhanced heatmap, per-survey
analytics, and PDF/CSV/JSON reports — all integrated with the Phase 1 grid
surveys.

The following are **not** implemented (Phase 3/4 or out of scope): internet
outage detection, LAN device discovery, channel-utilisation or interference
measurement, traffic dashboards, automatic router-placement optimisation,
simulation, and demo/sample data.

ColdSpot only reads information the operating system already exposes about the
network the computer is connected to and, when asked, the nearby-network list.
It does not scan aggressively, probe other devices, intercept traffic,
deauthenticate clients, attempt unauthorised access or store Wi-Fi passwords.
Use it only on networks you are authorised to analyse. The ColdSpot Coverage
Score is an application-defined metric, and floor-plan heatmaps are based on
the measurements you collect — they are estimates of coverage, not a guarantee
of throughput or reliability.

There is no login, because the application is meant to run on your own
machine. To stop another web page from sending forms to ColdSpot in your
browser's name, every form carries a CSRF token that is checked on submission
(`services/csrf.py`). The built-in Flask development server is intended for
local use; do not expose it to a network without a production WSGI server and
a proper `COLDSPOT_SECRET_KEY`.
