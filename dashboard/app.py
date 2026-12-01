"""Dash dashboard: earthquakes of magnitude 4+ around Lebanon, Turkey and Cyprus.

    python dashboard/app.py            # then open http://127.0.0.1:8050

It reads only the warehouse (data/warehouse.db). Filters (one row, above the
charts) drive every chart through callbacks:
  callback 1  filters -> headline numbers, yearly counts, map, magnitude types
  callback 2  filters + country -> ranking of exposed towns
  callback 3  click on a map point -> event details
"""
from __future__ import annotations

import os
import sqlite3
import sys
from pathlib import Path

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
from dash import Dash, Input, Output, dcc, html

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src import config  # noqa: E402

DB = Path(os.getenv("WAREHOUSE_PATH", config.WAREHOUSE_PATH))

# Colours (validated reference palette). Magnitude class is ordered, so it uses
# one hue light -> dark; countries and magnitude families are identities, so
# they take categorical slots in fixed order.
MAG_ORDER = [c[2] for c in config.MAG_CLASSES]
MAG_COLORS = dict(zip(MAG_ORDER, ["#84b9f3", "#338ced", "#1b64be", "#0e3d7e"]))
COUNTRY_NAMES = {"LB": "Lebanon", "TR": "Turkey", "CY": "Cyprus"}
COUNTRY_COLORS = {"Lebanon": "#257de0", "Turkey": "#f47230", "Cyprus": "#00b894"}
FAMILY_ORDER = ["moment", "body-wave", "local", "other"]
FAMILY_COLORS = dict(zip(FAMILY_ORDER, ["#257de0", "#f47230", "#00b894", "#f2a600"]))
TEXT, TEXT2, GRID, SURFACE = "#191919", "#666666", "#e6e6e6", "#ffffff"
FONT = "Inter, Segoe UI, Helvetica, Arial, sans-serif"


def q(sql: str, params: tuple = ()) -> pd.DataFrame:
    with sqlite3.connect(f"file:{DB}?mode=ro", uri=True) as con:
        return pd.read_sql_query(sql, con, params=params)


def base_layout(fig: go.Figure, title: str, height: int = 360) -> go.Figure:
    fig.update_layout(
        title={"text": title, "x": 0, "font": {"size": 15, "color": TEXT}},
        height=height, margin={"l": 50, "r": 16, "t": 48, "b": 40},
        paper_bgcolor=SURFACE, plot_bgcolor=SURFACE, font={"family": FONT, "color": TEXT2},
        legend={"orientation": "h", "y": -0.18, "x": 0, "title": None},
        hoverlabel={"bgcolor": "white", "font": {"color": TEXT, "family": FONT}},
        bargap=0.25,
    )
    fig.update_xaxes(showgrid=False, linecolor=GRID, ticks="")
    fig.update_yaxes(gridcolor=GRID, zeroline=False, linecolor=GRID)
    return fig


def empty_fig(title: str, msg: str = "No events match the filters") -> go.Figure:
    fig = base_layout(go.Figure(), title)
    fig.add_annotation(text=msg, showarrow=False, font={"size": 14, "color": TEXT2})
    fig.update_xaxes(visible=False)
    fig.update_yaxes(visible=False)
    return fig


# ------------------------------------------------------------------ data
if not DB.exists():
    sys.exit(f"Warehouse not found at {DB}. Run `python run_pipeline.py` first.")

YEARS = q("SELECT MIN(d.year) lo, MAX(d.year) hi FROM fact_earthquake f "
          "JOIN dim_date d USING(date_key)").iloc[0]
Y_LO, Y_HI = int(YEARS["lo"] or config.START_YEAR), int(YEARS["hi"] or config.START_YEAR)
LAST_RUN = q("SELECT run_id, ended_utc, status, mode, rows_extracted, rows_loaded, "
             "rows_quarantined FROM run_log WHERE status='success' ORDER BY run_id DESC LIMIT 1")
QUAR = q("SELECT source, test_name, COUNT(*) n FROM quarantine GROUP BY 1,2 ORDER BY 1, 3 DESC")

EVENTS_SQL = """
SELECT f.event_key, f.time_utc, d.year, f.latitude, f.longitude, f.depth_km, f.magnitude,
       f.mag_class, f.mag_type_key AS mag_type, m.family, f.in_study_area,
       f.distance_to_place_km, p.name AS nearest_place, p.country_code, f.usgs_place_text, f.url
FROM fact_earthquake f
JOIN dim_date d USING(date_key)
JOIN dim_place p USING(place_key)
JOIN dim_magnitude_type m USING(mag_type_key)
WHERE d.year BETWEEN ? AND ? AND f.magnitude >= ? AND (? = 0 OR f.in_study_area = 1)
"""


def events(years, min_mag, study_only) -> pd.DataFrame:
    return q(EVENTS_SQL, (years[0], years[1], min_mag, 1 if study_only else 0))


# ---------------------------------------------------------------- layout
def card(label, value_id):
    return html.Div([html.Div(label, className="kpi-label"),
                     html.Div(id=value_id, className="kpi-value")], className="kpi")


app = Dash(__name__, title="East-Med earthquakes")
app.layout = html.Div(className="page", children=[
    html.Header([
        html.H1("Earthquakes of magnitude 4+ around Lebanon, Turkey and Cyprus"),
        html.P("How often do they occur each year, where do they cluster, and which towns "
               "are closest to them? Source: USGS catalogue (instrumental, since "
               f"{config.START_YEAR}), GeoNames places, Wikipedia historical list."),
    ]),
    html.Div(className="filters", children=[
        html.Div([html.Label("Years"),
                  dcc.RangeSlider(id="years", min=Y_LO, max=Y_HI, step=1, value=[Y_LO, Y_HI],
                                  marks={y: str(y) for y in range(Y_LO, Y_HI + 1, 5)},
                                  tooltip={"placement": "bottom"})], className="f-wide"),
        html.Div([html.Label("Minimum magnitude"),
                  dcc.Slider(id="minmag", min=4, max=7, step=0.5, value=4,
                             marks={m: f"{m:g}" for m in [4, 4.5, 5, 5.5, 6, 6.5, 7]})],
                 className="f-mid"),
        html.Div([html.Label("Area"),
                  dcc.Checklist(id="study", value=["study"], options=[
                      {"label": f" Only within {config.STUDY_AREA_MAX_KM:g} km of a town in "
                                "LB/TR/CY", "value": "study"}])], className="f-mid"),
    ]),
    html.Div(className="kpis", children=[
        card("Events", "k-events"), card("Per year (average)", "k-rate"),
        card("Magnitude 6+", "k-big"), card("Largest", "k-max"),
    ]),
    html.Div(className="grid", children=[
        html.Div(dcc.Graph(id="g-yearly", config={"displayModeBar": False}), className="panel"),
        html.Div(dcc.Graph(id="g-map", config={"displayModeBar": False}), className="panel"),
    ]),
    html.Div(className="grid", children=[
        html.Div([
            html.Div([html.Label("Towns in"),
                      dcc.RadioItems(id="country", value="LB", inline=True, options=[
                          {"label": " Lebanon ", "value": "LB"},
                          {"label": " Turkey ", "value": "TR"},
                          {"label": " Cyprus ", "value": "CY"},
                          {"label": " All three", "value": "ALL"}])], className="inline"),
            dcc.Graph(id="g-towns", config={"displayModeBar": False}),
        ], className="panel"),
        html.Div([dcc.Graph(id="g-magtype", config={"displayModeBar": False})], className="panel"),
    ]),
    html.Div(className="grid", children=[
        html.Div([html.H3("Selected event"), html.Div(id="event-detail",
                  children="Click a point on the map to see its details.")], className="panel"),
        html.Div([html.H3("Historical earthquakes (Wikipedia) matched to USGS"),
                  html.Div(id="hist-table")], className="panel"),
    ]),
    html.Footer([
        html.Div(id="run-info"),
        html.P("Magnitudes are as published by USGS and keep their type (mb, mwr, mww, ...): "
               "different types are not strictly comparable. Historical magnitudes use other "
               "scales and approximate locations. GeoNames data CC BY 4.0; Wikipedia CC BY-SA 4.0."),
    ]),
])


# ------------------------------------------------------------- callbacks
@app.callback(
    Output("k-events", "children"), Output("k-rate", "children"), Output("k-big", "children"),
    Output("k-max", "children"), Output("g-yearly", "figure"), Output("g-map", "figure"),
    Output("g-magtype", "figure"),
    Input("years", "value"), Input("minmag", "value"), Input("study", "value"),
)
def update_main(years, min_mag, study):
    df = events(years, min_mag, "study" in (study or []))
    n_years = years[1] - years[0] + 1
    if df.empty:
        e = "0"
        return (e, "0", e, "-", empty_fig("Events per year"), empty_fig("Where they occur"),
                empty_fig("Magnitude types used by USGS"))
    big = int((df["magnitude"] >= 6).sum())
    top = df.loc[df["magnitude"].idxmax()]
    kmax = f"M{top['magnitude']:.1f} ({top['mag_type']}), {top['time_utc'][:10]}"

    # 1. yearly counts, stacked by magnitude class (every year shown, zeros included)
    yearly = (df.groupby(["year", "mag_class"]).size().rename("events").reset_index())
    grid = pd.MultiIndex.from_product([range(years[0], years[1] + 1), MAG_ORDER],
                                      names=["year", "mag_class"]).to_frame(index=False)
    yearly = grid.merge(yearly, how="left").fillna({"events": 0})
    yearly = yearly[yearly["mag_class"].isin(df["mag_class"].unique())]
    fig_y = px.bar(yearly, x="year", y="events", color="mag_class",
                   category_orders={"mag_class": MAG_ORDER}, color_discrete_map=MAG_COLORS,
                   labels={"events": "Events", "year": "", "mag_class": "Magnitude"})
    fig_y.update_traces(marker_line_color=SURFACE, marker_line_width=1,
                        hovertemplate="%{x}: %{y} events<extra>%{fullData.name}</extra>")
    base_layout(fig_y, f"Events per year (M{min_mag:g}+)")

    # 2. map, sized and coloured by magnitude; largest drawn last (on top)
    d = df.sort_values("magnitude")
    fig_m = px.scatter_map(
        d, lat="latitude", lon="longitude", color="mag_class", size=(d["magnitude"] - 3.5) ** 2,
        size_max=18, category_orders={"mag_class": MAG_ORDER}, color_discrete_map=MAG_COLORS,
        custom_data=["event_key", "magnitude", "mag_type", "time_utc", "nearest_place",
                     "distance_to_place_km", "depth_km"],
        zoom=4.3, center={"lat": 37.5, "lon": 34.5}, map_style="carto-positron",
        labels={"mag_class": "Magnitude"})
    fig_m.update_traces(hovertemplate=(
        "<b>M%{customdata[1]:.1f} %{customdata[2]}</b><br>%{customdata[3]} UTC"
        "<br>Nearest: %{customdata[4]} (%{customdata[5]:.0f} km)"
        "<br>Depth %{customdata[6]:.0f} km<extra></extra>"))
    base_layout(fig_m, "Where they occur (click a point)", height=360)
    fig_m.update_layout(margin={"l": 0, "r": 0, "t": 48, "b": 0})

    # 3. magnitude types per year, grouped into families (Dr. Audi, point 5)
    mt = df.assign(family=df["family"].where(df["family"].isin(FAMILY_ORDER), "other"))
    mt = mt.groupby(["year", "family"]).size().rename("events").reset_index()
    fig_t = px.bar(mt, x="year", y="events", color="family",
                   category_orders={"family": FAMILY_ORDER}, color_discrete_map=FAMILY_COLORS,
                   labels={"events": "Events", "year": "", "family": "Magnitude family"})
    fig_t.update_traces(marker_line_color=SURFACE, marker_line_width=1,
                        hovertemplate="%{x}: %{y} events<extra>%{fullData.name}</extra>")
    types = ", ".join(f"{k} {v}" for k, v in df["mag_type"].value_counts().head(5).items())
    base_layout(fig_t, f"Magnitude types used (most common: {types})")
    return (f"{len(df):,}", f"{len(df) / n_years:,.1f}", f"{big:,}", kmax, fig_y, fig_m, fig_t)


@app.callback(Output("g-towns", "figure"),
              Input("years", "value"), Input("minmag", "value"), Input("country", "value"))
def update_towns(years, min_mag, country):
    sql = """
    SELECT p.name, p.country_code, p.population, COUNT(*) AS events,
           MIN(b.distance_km) AS closest_km, MAX(f.magnitude) AS max_mag
    FROM bridge_event_town b
    JOIN fact_earthquake f USING(event_key)
    JOIN dim_date d ON d.date_key = f.date_key
    JOIN dim_place p ON p.place_key = b.place_key
    WHERE d.year BETWEEN ? AND ? AND f.magnitude >= ? AND (? = 'ALL' OR p.country_code = ?)
    GROUP BY p.place_key ORDER BY events DESC, closest_km LIMIT 15"""
    df = q(sql, (years[0], years[1], min_mag, country, country))
    title = (f"Towns (10,000+ people) with the most M{min_mag:g}+ events within "
             f"{config.EXPOSURE_RADIUS_KM:g} km")
    if df.empty:
        return empty_fig(title, "No town has an event within 50 km for these filters")
    df["country"] = df["country_code"].map(COUNTRY_NAMES)
    df = df.iloc[::-1]
    fig = px.bar(df, x="events", y="name", orientation="h", color="country",
                 color_discrete_map=COUNTRY_COLORS,
                 category_orders={"country": list(COUNTRY_COLORS)},
                 custom_data=["population", "closest_km", "max_mag", "country"],
                 labels={"events": "Events within 50 km", "name": ""})
    fig.update_traces(marker_line_color=SURFACE, marker_line_width=1, hovertemplate=(
        "<b>%{y}</b> (%{customdata[3]})<br>%{x} events within 50 km"
        "<br>Closest epicentre %{customdata[1]:.0f} km, largest M%{customdata[2]:.1f}"
        "<br>Population %{customdata[0]:,}<extra></extra>"))
    base_layout(fig, title, height=420)
    fig.update_layout(showlegend=country == "ALL", yaxis={"categoryorder": "array",
                                                           "categoryarray": list(df["name"])})
    fig.update_xaxes(gridcolor=GRID, showgrid=True)
    fig.update_yaxes(showgrid=False)
    return fig


@app.callback(Output("event-detail", "children"), Input("g-map", "clickData"))
def show_event(click):
    if not click:
        return "Click a point on the map to see its details."
    key = click["points"][0]["customdata"][0]
    r = q("""SELECT f.*, p.name AS place, p.country_code, p.population, m.description
             FROM fact_earthquake f JOIN dim_place p USING(place_key)
             JOIN dim_magnitude_type m USING(mag_type_key) WHERE event_key = ?""", (key,))
    if r.empty:
        return "Event not found."
    r = r.iloc[0]
    rows = [("USGS id", r["event_key"]), ("Time (UTC)", r["time_utc"]),
            ("Magnitude", f"{r['magnitude']:.1f} {r['mag_type_key']} ({r['description']})"),
            ("Class", r["mag_class"]), ("Depth", f"{r['depth_km']:.1f} km"),
            ("Nearest place", f"{r['place']} ({COUNTRY_NAMES.get(r['country_code'])}), "
                             f"{r['distance_to_place_km']:.1f} km"),
            ("USGS description", r["usgs_place_text"] or "-"),
            ("Review status", r["review_status"] or "-")]
    out = [html.Tr([html.Th(k), html.Td(v)]) for k, v in rows]
    if r["url"]:
        out.append(html.Tr([html.Th("Link"), html.Td(html.A("USGS event page", href=r["url"],
                                                             target="_blank"))]))
    return html.Table(out, className="detail")


@app.callback(Output("hist-table", "children"), Output("run-info", "children"),
              Input("years", "value"))
def show_history(_years):
    h = q("""SELECT year, month, day, place_text, magnitude, mag_scale, deaths,
                    matched_event_key, usgs_magnitude, usgs_mag_type, match_distance_km
             FROM hist_earthquake ORDER BY magnitude DESC, year DESC LIMIT 12""")
    n = q("SELECT COUNT(*) n, SUM(matched_event_key IS NOT NULL) m, "
          f"SUM(year >= {config.START_YEAR}) recent FROM hist_earthquake").iloc[0]
    head = html.Tr([html.Th(c) for c in ["Date", "Place", "Wikipedia mag.", "Deaths",
                                         "USGS match"]])
    body = []
    for _, r in h.iterrows():
        parts = [int(x) for x in [r["year"], r["month"], r["day"]] if pd.notna(x)]
        date = "-".join([str(parts[0])] + [f"{x:02d}" for x in parts[1:]])
        match = (f"M{r['usgs_magnitude']:.1f} {r['usgs_mag_type']}, {r['match_distance_km']:.0f} km"
                 if pd.notna(r["matched_event_key"]) else "-")
        body.append(html.Tr([html.Td(date), html.Td(r["place_text"] or "-"),
                             html.Td(f"{r['magnitude']:.1f} {r['mag_scale']}"),
                             html.Td(f"{r['deaths']:,.0f}" if pd.notna(r["deaths"]) else "-"),
                             html.Td(match)]))
    note = html.P(f"{int(n['n'])} historical events parsed; {int(n['recent'] or 0)} since "
                  f"{config.START_YEAR}, of which {int(n['m'] or 0)} matched a USGS event "
                  f"(same date ±{config.MATCH_MAX_DAYS} day, within {config.MATCH_MAX_KM:g} km, "
                  f"magnitude within {config.MATCH_MAX_MAG_DIFF:g}).",
                  className="note")
    info = "No successful run recorded."
    if len(LAST_RUN):
        lr = LAST_RUN.iloc[0]
        qtxt = "; ".join(f"{r.source}/{r.test_name}: {r.n}" for r in QUAR.itertuples()) or "none"
        info = (f"Last pipeline run {lr['run_id']} ({lr['mode']}), {lr['rows_loaded']:,} rows "
                f"loaded, {lr['rows_quarantined']:,} quarantined ({qtxt}).")
    return [note, html.Table([head] + body, className="hist")], info


if __name__ == "__main__":
    app.run(debug=os.getenv("DASH_DEBUG", "0") == "1", port=int(os.getenv("PORT", "8050")))
