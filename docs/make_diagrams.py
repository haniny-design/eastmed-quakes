"""Draw docs/architecture.png and docs/star_schema.png (python docs/make_diagrams.py)."""
from pathlib import Path

import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch

OUT = Path(__file__).parent
INK, MUTED, LINE = "#191919", "#666666", "#9a9a9a"
FILL = {"src": "#cce3fd", "raw": "#f1f1ef", "stg": "#fde3d4", "dq": "#fbe7b5",
        "wh": "#c9f0e5", "app": "#e4defb"}


def box(ax, x, y, w, h, title, lines=(), kind="raw", fs=10):
    ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0.02,rounding_size=0.08",
                                fc=FILL[kind], ec="#7a7a7a", lw=1))
    ax.text(x + w / 2, y + h - 0.18, title, ha="center", va="top", fontsize=fs,
            fontweight="bold", color=INK)
    for i, t in enumerate(lines):
        ax.text(x + w / 2, y + h - 0.5 - i * 0.27, t, ha="center", va="top", fontsize=fs - 2,
                color=MUTED)


def arrow(ax, x1, y1, x2, y2):
    ax.annotate("", (x2, y2), (x1, y1),
                arrowprops=dict(arrowstyle="-|>", color=LINE, lw=1.3, shrinkA=2, shrinkB=2))


def architecture():
    fig, ax = plt.subplots(figsize=(13, 6.2))
    ax.set_xlim(0, 13); ax.set_ylim(0, 6.2); ax.axis("off")
    cols = [0.2, 2.75, 5.3, 7.85, 10.6]
    heads = ["Sources", "Raw layer  data/raw/", "Staging", "Warehouse (SQLite)", "Serve"]
    for x, h in zip(cols, heads):
        ax.text(x + 1.1, 6.05, h, ha="center", fontsize=11, fontweight="bold", color=INK)
    srcs = [("USGS FDSN API", ["GeoJSON, year windows", "count check, watermark"]),
            ("GeoNames dumps", ["LB / TR / CY .zip", "tab-separated UTF-8"]),
            ("Wikipedia page", ["HTML tables", "robots.txt, User-Agent"])]
    raws = [("usgs/<run>/<year>.geojson", []), ("geonames/<cc>.zip", []),
            ("wikipedia/turkey.html", [])]
    stgs = [("stg_usgs_event", ["dedupe: latest revision"]),
            ("stg_geonames_place", ["class P, chunked read"]),
            ("stg_wiki_event", ["tables inventory", "scales kept"])]
    for i in range(3):
        y = 4.3 - i * 1.55
        box(ax, cols[0], y, 2.2, 1.25, *srcs[i], kind="src")
        box(ax, cols[1], y, 2.2, 1.25, raws[i][0], ["untouched + manifest.csv"], kind="raw", fs=8.5)
        box(ax, cols[2], y, 2.2, 1.25, *stgs[i], kind="stg")
        arrow(ax, cols[0] + 2.2, y + 0.62, cols[1], y + 0.62)
        arrow(ax, cols[1] + 2.2, y + 0.62, cols[2], y + 0.62)
        arrow(ax, cols[2] + 2.2, y + 0.62, cols[3], 3.4)
    box(ax, cols[3], 2.05, 2.4, 2.75, "Tests + joins", [
        "data tests (stop / quarantine / warn)", "nearest place (BR1-2)", "towns within 50 km (BR4)",
        "Wikipedia-USGS match (BR5)", "row-count checks", "", "star schema, upsert",
        "quarantine, run_log, dq_result"], kind="wh", fs=9.5)
    box(ax, cols[4], 2.6, 2.2, 1.6, "Dash dashboard", ["filters + 4 charts", "3 callbacks",
                                                       "dashboard/app.py"], kind="app")
    arrow(ax, cols[3] + 2.4, 3.4, cols[4], 3.4)
    ax.text(6.5, 0.15, "python run_pipeline.py  -  one command, logs/pipeline_<run_id>.log, "
            "idempotent re-runs", ha="center", fontsize=10, color=MUTED, style="italic")
    fig.savefig(OUT / "architecture.png", dpi=160, bbox_inches="tight")


def star():
    fig, ax = plt.subplots(figsize=(12, 7.2))
    ax.set_xlim(0, 12); ax.set_ylim(0, 7.2); ax.axis("off")

    def table(x, y, w, name, cols, kind):
        h = 0.42 + 0.27 * len(cols)
        ax.add_patch(FancyBboxPatch((x, y - h), w, h, boxstyle="round,pad=0.02,rounding_size=0.06",
                                    fc="white", ec="#7a7a7a", lw=1))
        ax.add_patch(FancyBboxPatch((x, y - 0.42), w, 0.42, boxstyle="round,pad=0.02,rounding_size=0.06",
                                    fc=FILL[kind], ec="#7a7a7a", lw=1))
        ax.text(x + 0.12, y - 0.21, name, va="center", fontsize=10, fontweight="bold", color=INK)
        for i, c in enumerate(cols):
            ax.text(x + 0.12, y - 0.6 - i * 0.27, c, va="center", fontsize=8.5,
                    color=INK if c.startswith(("PK", "FK")) else MUTED, family="monospace")
        return (x, y, w, h)

    table(4.1, 6.4, 3.6, "fact_earthquake  (grain: 1 USGS event)", [
        "PK event_key", "FK date_key", "FK place_key  (nearest)", "FK mag_type_key",
        "time_utc, latitude, longitude", "magnitude, depth_km", "mag_class          (BR3)",
        "distance_to_place_km (BR1)", "in_study_area      (BR2)", "review_status, updated_utc"], "wh")
    table(0.2, 6.4, 3.0, "dim_date", ["PK date_key (YYYYMMDD)", "full_date, year, quarter",
                                      "month, month_name, day", "day_of_week"], "stg")
    table(0.2, 3.3, 3.0, "dim_magnitude_type", ["PK mag_type_key (mb, mww...)",
                                                "description", "family (moment, body-wave...)"], "stg")
    table(8.6, 6.4, 3.2, "dim_place  (GeoNames)", ["PK place_key (geonameid)", "name, country_code",
                                                   "latitude, longitude", "population, is_town"], "stg")
    table(8.6, 3.3, 3.2, "bridge_event_town  (BR4)", ["PK,FK event_key", "PK,FK place_key",
                                                      "distance_km (<= 50)"], "dq")
    table(4.1, 2.6, 3.6, "hist_earthquake  (Wikipedia)", [
        "PK hist_key", "year, month, day, place_text", "magnitude, mag_scale", "FK matched_event_key (BR5)",
        "match_distance_km, usgs_magnitude"], "src")
    for (x1, y1, x2, y2) in [(4.1, 5.2, 3.2, 5.5), (4.1, 4.2, 3.2, 2.9), (7.7, 5.2, 8.6, 5.5),
                             (7.7, 4.2, 8.6, 2.9), (10.2, 3.3, 10.2, 5.05), (5.9, 2.6, 5.9, 3.42)]:
        ax.annotate("", (x2, y2), (x1, y1), arrowprops=dict(arrowstyle="-", color=LINE, lw=1.3))
    ax.text(6, 0.1, "Also loaded: quarantine, dq_result, run_log, meta_wiki_table, stg_* "
            "staging tables", ha="center", fontsize=9.5, color=MUTED, style="italic")
    fig.savefig(OUT / "star_schema.png", dpi=160, bbox_inches="tight")


if __name__ == "__main__":
    architecture()
    star()
    print("wrote docs/architecture.png and docs/star_schema.png")
