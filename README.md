# Earthquakes in the Eastern Mediterranean: an end-to-end data pipeline

DSC 620 – Data Engineering, Lebanese American University. Hanin Younis (202508475), working alone. Topic T3.

**Question.** How often do earthquakes of magnitude 4 or more occur each year around Lebanon, Turkey and Cyprus, where do they cluster, and which populated places are closest to them?

**Who would ask it.** A civil-protection or municipal analyst who wants to know how exposed Lebanese and neighbouring towns are to regional seismic activity.

**Report:** [docs/report.pdf](docs/report.pdf) · **Slides:** [docs/slides.pdf](docs/slides.pdf)

The answer is in a Dash dashboard. It shows a yearly count by magnitude class, a map of the events, a ranking of the towns with the most events within 50 km, and a comparison with historical earthquakes.

![Dashboard](docs/dashboard.png)

## Sources

| # | Source | Type | Access | Key | Updates | Terms |
|---|--------|------|--------|-----|---------|-------|
| 1 | [USGS Earthquake Catalog (FDSN Event API)](https://earthquake.usgs.gov/fdsnws/event/1/) | API (GeoJSON) | `/count` + `/query`, one window per year, `updatedafter` for incremental pulls | no | continuously; events are revised | U.S. public domain |
| 2 | [GeoNames country dumps](https://download.geonames.org/export/dump/) `LB.zip`, `TR.zip`, `CY.zip` | File (zipped TSV) | download with code | no | daily | CC BY 4.0 |
| 3 | [Wikipedia: List of earthquakes in Turkey](https://en.wikipedia.org/wiki/List_of_earthquakes_in_Turkey) | Web page (HTML tables) | one page, `pandas.read_html`, robots.txt checked, honest User-Agent | no | when editors change it | CC BY-SA 4.0 |

## How to run (from a fresh clone)

You need Python 3.11, 3.12 or 3.13 and an internet connection.

```bash
git clone https://github.com/<your-username>/eastmed-quakes.git
cd eastmed-quakes
python -m venv .venv
# Windows:      .venv\Scripts\activate
# macOS/Linux:  source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env          # Windows: copy .env.example .env   (then put your e-mail in USER_AGENT)

python run_pipeline.py        # extract -> stage -> test -> load   (first run: ~2-4 minutes)
python dashboard/app.py       # open http://127.0.0.1:8050
```

Other commands:

| Command | What it does |
|---|---|
| `python run_pipeline.py` | Full extraction the first time. After that it runs incrementally from the saved watermark. |
| `python run_pipeline.py --full` | Re-extract the whole USGS catalogue and ignore the watermark |
| `python run_pipeline.py --skip-extract` | Rebuild staging and the warehouse from `data/raw/` only (no network) |
| `python run_pipeline.py --fixtures` | Offline run on the small invented test fixtures (used by CI) |
| `pytest -q` | Unit tests (39 tests) |
| `python docs/make_diagrams.py` | Redraw the architecture and schema diagrams |

Each run writes `logs/pipeline_<run_id>.log`, a row in the `run_log` table, the results of every data test in `dq_result`, and `data/output/run_summary.json`. That file holds the row counts and a fingerprint (row count + SHA-256) of every warehouse table. **Running the pipeline twice gives the same fingerprints.**

## Architecture

![Architecture](docs/architecture.png)

```
run_pipeline.py            one command: extract, stage, test, join, load, log
src/config.py              every constant and business-rule parameter
src/extract/               http.py (retries, back-off, delay, User-Agent), raw_store.py (raw + manifest),
                           usgs.py, geonames.py, wikipedia.py, fixture_session.py (offline stand-in)
src/transform/             stage_usgs.py, stage_geonames.py, stage_wikipedia.py, enrich.py (joins + rules),
                           model.py (star schema tables), geo.py (haversine)
src/quality/checks.py      data tests with severities, quarantine, relationships, row counts
src/load/                  schema.sql, warehouse.py (idempotent upsert, fingerprints)
dashboard/app.py           the Dash application (+ assets/style.css)
tests/                     pytest unit tests and invented fixtures
docs/                      diagrams, screenshots, report.pdf, slides.pdf
.github/workflows/ci.yml   continuous integration (extension)
```

## Data model

![Star schema](docs/star_schema.png)

**Grain of the fact table:** one row per USGS earthquake event (`event_key` = USGS id), magnitude 4 or more, inside the bounding box 32.5–42.5°N, 25.5–45°E, from 2000 on. Dimensions: `dim_date`, `dim_place` (GeoNames, the nearest place) and `dim_magnitude_type`. `bridge_event_town` links each event to every town within 50 km. `hist_earthquake` holds the Wikipedia events and their USGS match.

The keys are the sources' own stable ids, so loading is an upsert. A revised USGS event updates its row and is never appended twice.

## Business rules

| Rule | Definition |
|---|---|
| BR1 nearest place | The closest GeoNames populated place (feature class P, not historical/abandoned/destroyed) in LB, TR or CY, by great-circle distance, **whether or not its population is known** (GeoNames knows it for only 1.1% of Lebanese places, against 21.8% in Turkey and 40.8% in Cyprus) |
| BR2 study area | An event is *in the study area* if its nearest place is ≤ 100 km away (the box also covers parts of Greece, Syria, Iraq, Iran) |
| BR3 magnitude class | Light 4.0–4.9, Moderate 5.0–5.9, Strong 6.0–6.9, Major 7.0+ |
| BR4 exposure | A town (population ≥ 10,000, not a section of a city, GeoNames code PPLX) is exposed to every event whose epicentre is ≤ 50 km away |
| BR5 Wikipedia ↔ USGS | Same UTC date ±1 day, epicentres ≤ 100 km apart **and** magnitudes within 1 unit. Among several candidates the closest magnitude wins, then the closest epicentre. One row per Wikipedia event, checked; a warn test flags two Wikipedia events matched to the same USGS event |

## Data tests (every run)

| Test | Kind | Severity |
|---|---|---|
| `usgs_event_id_not_null` | not null | quarantine |
| `usgs_event_id_unique` | unique | stop |
| `usgs_time_valid` | not null / range | quarantine |
| `usgs_magnitude_range` (4–10) | range | quarantine |
| `usgs_coordinates_in_bbox` | range | quarantine |
| `usgs_depth_range` (−5 to 700 km) | range | quarantine |
| `usgs_mag_type_accepted` | accepted values | warn |
| `usgs_status_accepted` | accepted values | warn |
| `geonames_id_unique` | unique | stop |
| `geonames_feature_class_p` | accepted values | stop |
| `geonames_country_accepted` | accepted values | stop |
| `geonames_coordinates_valid` | not null / range | quarantine |
| `geonames_name_not_null` | not null | quarantine |
| `wiki_parseable` (date and magnitude) | parse | quarantine |
| `wiki_magnitude_range`, `wiki_date_valid` | range | quarantine |
| `wiki_coordinates_in_region`, `wiki_scale_known` | range / accepted | warn |
| `hist_match_unique` | unique | warn |
| `rel_fact_date`, `rel_fact_place`, `rel_fact_magnitude_type`, `rel_bridge_place`, `rel_hist_fact` | relationships | stop |
| `rowcount_usgs`, `rowcount_geonames`, `rowcount_wikipedia` (entered = loaded + quarantined + documented drops) | row count | stop |
| every join: rows before = rows after | row count | stop |

Rows that fail a quarantine test go to the `quarantine` table with the test name, the reason and the full row. They are never deleted silently.

## How the instructor's feedback is handled

1. **Paging USGS.** The extraction runs one year at a time. Each window first asks `/count`, then `/query`, and checks that the number received equals the number announced. A mismatch is retried once and then stops the run. A window over the 20,000 limit is split in two.
2. **Wikipedia tables.** Every table of the page is listed in `meta_wiki_table`, with its columns, whether it is kept and why, and which columns were mapped. Rows with no parseable date or magnitude go to the quarantine with the reason. The magnitude scale (Mw, Ms, ML, mb) is kept, ranges like 7.2–7.3 are flagged as approximate, and BC/AD years are handled.
3. **Wikipedia ↔ USGS.** Matching rule BR5, with a row-count test on the join. On the real data 24 of the 25 Wikipedia events since 2000 match. The exception is the M6.9 Imbros earthquake of 24 May 2014: its epicentre (about 25.4°E) is just outside the bounding box.
4. **GeoNames.** Only feature class P is kept, and each file is read in chunks of 100,000 rows and filtered while reading.
5. **Magnitude types.** `mag_type_key` is a dimension. The dashboard shows which types are used each year and labels every magnitude with its type.

## Continuous integration (extension)

`.github/workflows/ci.yml` runs on every push. It runs the unit tests, then two end-to-end pipeline runs on the offline fixtures (to check that a re-run is idempotent), then loads the dashboard.

## Attribution

Earthquake data: U.S. Geological Survey. Places: GeoNames (CC BY 4.0). Historical list: Wikipedia contributors (CC BY-SA 4.0). The files in `tests/fixtures/` are **invented** test data, not real earthquakes.
