"""Browse, map, and manage local cruise records in Dash."""
from functools import wraps
from hashlib import sha256
from math import floor
from html import escape
from threading import Lock
from uuid import uuid4
from secrets import compare_digest, token_hex
import base64
import io
import os
import re

import geopandas as gpd
import folium
from folium.plugins import Fullscreen
import pandas as pd
import plotly.express as px
import dash_ag_grid as dag
import dash_bootstrap_components as dbc
from dash import ALL, MATCH, Dash, Input, Output, Patch, State, ctx, dcc, html, no_update
from flask import session

from cruise_data import (
    BASE_LOG_FILE, DATA_DIR as DATA, MANAGED_LOG_FILE, METADATA_FILE, SHIP_FILE,
    initialize_data, read_ports, write_table, year_range,
)


MANAGE_PASSWORD = os.environ.get("CRUISE_MANAGE_PASSWORD", "")
initialize_data()
BASE_LOG_PATH = DATA / BASE_LOG_FILE
MANAGED_LOG_PATH = DATA / MANAGED_LOG_FILE
LOG_PATH = MANAGED_LOG_PATH if MANAGED_LOG_PATH.exists() else BASE_LOG_PATH
LOG = pd.read_parquet(LOG_PATH)
PORTS = read_ports()
SHIPS = pd.read_parquet(DATA / SHIP_FILE)
META = pd.read_parquet(DATA / METADATA_FILE)
if "Country" not in LOG.columns:
    # Support older exports created before port attributes were joined to the log.
    port_attributes = PORTS.drop(columns="geometry").drop_duplicates("Port")
    LOG = LOG.merge(port_attributes, on="Port", how="left", validate="many_to_one")
LOG["Date"] = pd.to_datetime(LOG["Date"], errors="coerce", utc=True).dt.tz_localize(None)
LOG["Year"] = pd.to_numeric(LOG["Year"], errors="coerce")
if "Entry_ID" not in LOG:
    LOG["Entry_ID"] = [f"base-{index:06d}" for index in range(1, len(LOG) + 1)]
MIN_YEAR, MAX_YEAR = year_range(LOG)


def choices(series):
    values = series.dropna().astype(str).unique()
    def sort_key(value):
        number = pd.to_numeric(value, errors="coerce")
        return (pd.isna(number), float(number) if pd.notna(number) else value.casefold())
    return [{"label": "ALL", "value": "ALL"}] + [
        {"label": value, "value": value}
        for value in sorted(values, key=sort_key)
        if str(value) != "At Sea"
    ]


def cruise_number_sort_key(value):
    number = pd.to_numeric(value, errors="coerce")
    return (pd.isna(number), float(number) if pd.notna(number) else str(value).casefold())


def cruise_label(number, ship):
    numeric = pd.to_numeric(number, errors="coerce")
    number_text = f"{numeric:g}" if pd.notna(numeric) else str(number)
    return f"{number_text} - {str(ship).strip()}" if pd.notna(ship) and str(ship).strip() else number_text


def cruise_choices(log):
    # Values remain the original cruise identifiers used by the existing filters.
    options = choices(log.Cruise_Number)
    ships = log.dropna(subset=["Cruise_Number", "Ship"]).copy()
    ships["key"] = ships.Cruise_Number.astype(str)
    by_number = ships.drop_duplicates("key").set_index("key").Ship
    return [options[0], *[
        {"label": cruise_label(option["value"], by_number.get(option["value"])),
         "value": option["value"]}
        for option in options[1:]
    ]]


PEOPLE = sorted({person.strip() for value in LOG["With"].dropna()
                 for person in str(value).split(",") if person.strip()})
VIEW_OPTIONS = [
    "Summary", "Detail_Log", "by Person", "by Line", "by Year", "by Ship",
    "by Country", "by Port", "by Cruise",
]
VIEW_LABELS = {value: value.replace("_", " ") for value in VIEW_OPTIONS}


def table(frame, page_size=20):
    frame = frame.copy()
    for col in frame.columns:
        if pd.api.types.is_datetime64_any_dtype(frame[col]):
            frame[col] = frame[col].dt.strftime("%Y-%m-%d")
    frame = frame.astype(object).where(pd.notna(frame), "")
    return dag.AgGrid(
        rowData=frame.to_dict("records"),
        columnDefs=[{"field": str(c), "headerName": str(c).replace("_", " "),
                     "filter": True, "sortable": True, "resizable": True}
                    for c in frame.columns],
        defaultColDef={"flex": 1, "minWidth": 120},
        dashGridOptions={"pagination": True, "paginationPageSize": page_size,
                         "animateRows": False},
        className="ag-theme-alpine",
        style={"height": "600px", "width": "100%"},
    )


def stacked_line_ship_chart(data, x, y, title, order=None, year_axis=False):
    """Build the common line-colored, ship-patterned stacked graph."""
    figure = px.bar(
        data, x=x, y=y, color="Line", pattern_shape="Ship", barmode="stack",
        title=title,
        labels={x: x.replace("_", " "), y: y.replace("_", " "),
                "Line": "Cruise Line", "Ship": "Ship"},
    )
    if year_axis:
        figure.update_xaxes(tickmode="linear", dtick=1)
    elif order is not None:
        figure.update_xaxes(categoryorder="array", categoryarray=order)
    figure.update_xaxes(tickangle=45, ticklabelposition="outside bottom")
    return figure


def ship_metadata_catalog():
    operators = META[META.Item == "Operator"].dropna(subset=["Value"]).copy()
    operators = operators[~operators.Value.astype(str).str.contains(
        r"19|20|out of service", case=False
    )]
    operators = operators.drop_duplicates("ship").rename(
        columns={"Value": "line"}
    )[["ship", "line"]]
    return operators, META.merge(operators, on="ship", how="inner")


def next_cruise_number():
    numbers = pd.to_numeric(LOG.Cruise_Number, errors="coerce").dropna()
    finite = numbers.loc[numbers.abs().lt(float("inf"))]
    return max(1, floor(finite.max()) + 1) if not finite.empty else 1


def format_time(value):
    """Normalize recognizable times while preserving notes or unknown times."""
    if not isinstance(value, str) or not value.strip():
        return value
    text = value.strip()
    match = re.fullmatch(r"(\d{1,2})(?::(\d{2}))?\s*([ap])\.?m\.?", text, re.IGNORECASE)
    if match:
        hour, minute, meridiem = match.groups()
        hour, minute = int(hour), int(minute or 0)
        if 1 <= hour <= 12 and minute < 60:
            return f"{hour}:{minute:02d} {meridiem.upper()}M"
    match = re.fullmatch(r"(\d{1,2}):(\d{2})", text)
    if match:
        hour, minute = map(int, match.groups())
        if hour < 24 and minute < 60:
            return f"{hour % 12 or 12}:{minute:02d} {'AM' if hour < 12 else 'PM'}"
    return text


def port_key(value):
    return re.sub(r"\s*,\s*", ", ", value.strip()).casefold() if isinstance(value, str) else ""


PORT_OPTIONS = sorted(PORTS.Port.dropna().unique(), key=str.casefold)
PORT_NAMES = {port_key(port): port for port in PORT_OPTIONS}
PORT_NAMES["at sea"] = "At Sea"


def canonical_port(value):
    return PORT_NAMES.get(port_key(value), value.strip())


def unknown_port(value):
    key = port_key(value)
    return bool(key and key not in PORT_NAMES)


ITINERARY_FIELDS = ("Day", "Arrive", "Depart", "Port", "Notes")


def itinerary_row(index, day, values=None):
    """Render editable inputs for one port stop on the itinerary."""
    values = values or {}
    cell_options = {
        "Day": {"type": "number", "min": 1, "step": 1, "value": day},
        "Arrive": {"placeholder": "8:00 AM", "value": format_time(values.get("Arrive"))},
        "Depart": {"placeholder": "5:00 PM", "value": format_time(values.get("Depart"))},
        "Port": {"placeholder": "Port, Country or At Sea", "value": values.get("Port"),
                 "list": "cruise-port-suggestions", "autoComplete": "off"},
        "Notes": {"value": values.get("Notes")},
    }
    cells = []
    for field, width in zip(ITINERARY_FIELDS, ("85px", "110px", "110px", "240px", "240px")):
        control = dbc.Input(
            id={"type": f"itinerary-{field.lower()}", "index": index}, **cell_options[field]
        )
        if field == "Port":
            warning = "Port not found in the local catalog. This stop will not appear on the map."
            icon = html.Span(
                "⚠", id={"type": "itinerary-port-warning", "index": index},
                hidden=not unknown_port(values.get("Port")), title=warning,
                role="img", className="text-warning fs-5", **{"aria-label": warning},
            )
            control = html.Div([control, icon], className="d-flex align-items-center gap-2")
        cells.append(html.Td(control, style={"minWidth": width}))
    return html.Tr(cells)


def manage_entries_panel():
    return html.Div(
        id="manage-entries-panel", style={"display": "none"},
        children=[
            html.H3("Manage Cruise Log Entries"),
            dbc.Row([
                dbc.Col([
                    html.Label("Cruise to edit", htmlFor="manage-cruise-to-edit"),
                    dcc.Dropdown(
                        id="manage-cruise-to-edit", options=cruise_choices(LOG)[1:],
                        placeholder="Choose a cruise",
                    ),
                ], md=6),
                dbc.Col(
                    dbc.Button("Load Cruise", id="manage-edit-selected", color="secondary", outline=True),
                    width="auto",
                ),
            ], className="g-2 align-items-end mb-4"),
            html.P("Enter the cruise details once, then add or edit its itinerary below."),
            dbc.Row([
                dbc.Col([html.Label("Cruise Number"), dbc.Input(id="manage-cruise-number", type="number", min=1, step=1, value=next_cruise_number())], md=3),
                dbc.Col([html.Label("Sail Date"), dcc.DatePickerSingle(id="manage-date", display_format="YYYY-MM-DD")], md=3),
                dbc.Col([html.Label("Cruise Line"), dbc.Input(id="manage-line", type="text")], md=3),
                dbc.Col([html.Label("Ship"), dbc.Input(id="manage-ship", type="text")], md=3),
            ], className="g-2 mb-3"),
            dbc.Row([
                dbc.Col([html.Label("Stateroom"), dbc.Input(id="manage-stateroom", type="text")], md=3),
                dbc.Col([html.Label("With"), dbc.Input(id="manage-with", type="text", placeholder="Names, separated by commas")], md=6),
            ], className="g-2 mb-3"),
            html.H4("Daily Itinerary"),
            html.Datalist(
                [html.Option(value=port) for port in ["At Sea", *PORT_OPTIONS]],
                id="cruise-port-suggestions",
            ),
            html.P("Day 1 is the sail date. Use At Sea for a sea day. Repeat a day number for multiple stops."),
            html.Div(
                dbc.Table([
                    html.Thead(html.Tr([html.Th(field, scope="col") for field in ITINERARY_FIELDS])),
                    html.Tbody([itinerary_row(0, 1)], id="manage-itinerary"),
                ], size="sm"),
                className="table-responsive",
            ),
            dbc.Button("Add Day", id="manage-add-day", color="secondary", outline=True, className="me-2 mb-3"),
            dbc.Button("Remove Last Row", id="manage-remove-day", color="secondary", outline=True, className="mb-3"),
            html.Br(),
            dbc.Button("Save Cruise", id="manage-save", color="primary", className="me-2"),
            dbc.Button("Cancel Edit", id="manage-cancel-edit", color="secondary", outline=True, className="me-2"),
            html.Span(id="manage-edit-mode", className="me-2 align-middle"),
            html.Span(id="manage-status", className="align-middle"),
            html.Hr(className="mt-4"),
            html.H4("Existing Log Entries"),
            html.P("Edit cells directly, then choose Save Changes. Select a row to remove it."),
            html.P("Import adds new rows from a CSV export and skips duplicate entries."),
            dbc.Button("Save Changes", id="manage-save-changes", color="success", className="me-2 mb-2"),
            html.Span(id="manage-edit-status", className="me-2 align-middle"),
            dbc.Button("Export Log (CSV)", id="manage-export", color="secondary", className="me-2 mb-2"),
            dcc.Upload(
                id="manage-import-upload",
                children=dbc.Button("Choose CSV to Import", color="secondary"),
                accept=".csv,text/csv", multiple=False,
                className="d-inline-block me-2 mb-2",
            ),
            dbc.Button("Import CSV", id="manage-import", color="secondary", className="me-2 mb-2"),
            dbc.Button("Remove Selected Entry", id="manage-remove", color="danger", className="mb-2"),
            dag.AgGrid(
                id="manage-grid", rowData=[],
                columnDefs=[
                    {"field": "Entry_ID", "hide": True},
                    {"field": "Entry #", "width": 90},
                    {"field": "Date", "editable": True},
                    {"field": "Cruise_Number", "headerName": "Cruise #", "editable": True},
                    *[{"field": field, "editable": True} for field in (
                        "Line", "Ship", "Stateroom", "Port", "With", "Arrive", "Depart", "Notes"
                    )],
                ],
                dashGridOptions={"rowSelection": {"mode": "singleRow"},
                                 "pagination": True, "paginationPageSize": 25,
                                 "getRowId": {"function": "params.data.Entry_ID"}},
                style={"height": "550px", "width": "100%"},
            ),
            dcc.ConfirmDialog(
                id="manage-remove-confirm",
                message="Remove the selected cruise log entry? This cannot be undone.",
            ),
        ],
    )


app = Dash(__name__, title="Cruise Log",
           external_stylesheets=[dbc.themes.FLATLY], suppress_callback_exceptions=True)
app.server.secret_key = os.environ.get("CRUISE_SESSION_SECRET") or token_hex(32)


def manage_authorized():
    return bool(MANAGE_PASSWORD and session.get("manage_authorized"))


def serve_layout():
    return dbc.Container([
        html.H2("Cruise Log", className="mt-3 mb-3"),
        dbc.Row([
            dbc.Col([html.Label("Year Range"),
                     dcc.RangeSlider(MIN_YEAR, MAX_YEAR, step=1, value=[MIN_YEAR, MAX_YEAR],
                         marks={year: str(year) for year in range(MIN_YEAR, MAX_YEAR + 1, 2)},
                         id="years")], md=12, className="mb-3"),
            *[dbc.Col([html.Label(label), dcc.Dropdown(id=ident, options=opts,
                         value="ALL", clearable=False)], md=4, className="mb-3")
              for label, ident, opts in [
                  ("Cruise Number", "cruise", cruise_choices(LOG)),
                  ("Cruise Line", "line", choices(LOG.Line)),
                  ("Ship", "ship", choices(LOG.Ship)),
                  ("Cruising With", "person", [{"label": "ALL", "value": "ALL"}] +
                   [{"label": p, "value": p} for p in PEOPLE]),
                  ("Country", "country", choices(LOG.Country)),
                  ("Port", "port", choices(LOG.Port)),
              ]],
        ], className="g-2", id="filter-row"),
        dbc.Row([dbc.Col([
            html.Label("View"),
            dcc.RadioItems(id="view", options=[{"label": VIEW_LABELS[v], "value": v}
                for v in VIEW_OPTIONS], value="Summary", inline=True,
                inputStyle={"marginRight": "6px"},
                labelStyle={"display": "inline-block", "marginRight": "16px"}),
        ])], className="mb-2"),
        html.Hr(),
        dcc.Tabs(id="tabs", value="tab-Table", children=[
            *[dcc.Tab(label=name, value=f"tab-{name}") for name in ["Table", "Graph", "Map"]],
            dcc.Tab(label="Ship Metadata", value="tab-Metadata"),
            dcc.Tab(label="Manage Entries", value="tab-Manage"),
        ]),
        dcc.Store(id="log-version", data=0),
        dcc.Store(id="manage-edit-data", data={}),
        dcc.Store(id="manage-editing-id", data=None),
        dcc.Store(id="manage-auth", storage_type="session", data=False),
        html.Div(id="tab-content", className="mt-3"),
        manage_entries_panel(),
        dcc.Download(id="log-download"),
        dbc.Modal([
            dbc.ModalHeader(dbc.ModalTitle("Password Required")),
            dbc.ModalBody([
                html.P("Enter the password to access cruise log management."),
                dbc.Input(id="manage-password", type="password", autoComplete="current-password",
                          placeholder="Password", n_submit=0),
                html.Div(id="manage-password-error", className="text-danger mt-2"),
            ]),
            dbc.ModalFooter(dbc.Button("Unlock", id="manage-password-submit", color="primary", n_clicks=0)),
        ], id="manage-password-modal", is_open=False, backdrop="static", keyboard=False),
        html.Small("The default port catalog comes from the World Port Index. Locally supplied catalogs may use other sources.",
                   className="d-block text-muted mt-4 mb-3"),
    ], fluid=True)


app.layout = serve_layout


def selected_data(years, cruise, line, ship, person, country, port):
    df = LOG[LOG.Year.between(years[0], years[1])].copy()
    for column, value in [("Cruise_Number", cruise), ("Line", line), ("Ship", ship),
                          ("Country", country), ("Port", port)]:
        if value != "ALL":
            df = df[df[column].astype(str) == value]
    if person != "ALL":
        df = df[df.With.fillna("").str.contains(person, regex=False)]
    return df.sort_values("Date")


def save_managed_log(frame):
    """Persist the editable log separately from the generated source export."""
    global LOG, PEOPLE, MIN_YEAR, MAX_YEAR
    updated = frame.copy()
    updated["Date"] = pd.to_datetime(updated["Date"], errors="coerce")
    updated["Year"] = updated.Date.dt.year.astype("Int64")
    write_table(updated, MANAGED_LOG_PATH, replace=True)
    LOG = updated
    PEOPLE = sorted({
        name.strip()
        for value in LOG["With"].dropna()
        for name in str(value).split(",")
        if name.strip()
    })
    MIN_YEAR, MAX_YEAR = year_range(LOG)


def make_log_entry(date, cruise_number, arrive, depart, line, ship,
                   stateroom, port, people, notes):
    date_value = pd.to_datetime(date, errors="coerce")
    if pd.isna(date_value):
        raise ValueError("Enter a valid date.")
    if cruise_number is None or str(cruise_number).strip() == "":
        raise ValueError("Enter a cruise number.")
    cruise_value = pd.to_numeric(cruise_number, errors="coerce")
    if pd.isna(cruise_value) or float(cruise_value) < 1 or not float(cruise_value).is_integer():
        raise ValueError("Cruise number must be a positive whole number.")
    if not line or not line.strip() or not ship or not ship.strip() or not port or not port.strip():
        raise ValueError("Cruise line, ship, and port are required.")

    row = {column: pd.NA for column in LOG.columns}
    row.update({
        "Entry_ID": f"entry-{uuid4().hex}",
        "Cruise_Number": int(cruise_value),
        "Date": date_value,
        "Year": date_value.year,
        "Arrive": format_time(arrive) if arrive else pd.NA,
        "Depart": format_time(depart) if depart else pd.NA,
        "Line": line.strip(),
        "Ship": ship.strip(),
        "ship": ship.strip(),
        "Stateroom": stateroom.strip() if stateroom else pd.NA,
        "Port": canonical_port(port),
        "With": people.strip() if people else pd.NA,
        "Notes": notes.strip() if notes else pd.NA,
    })
    port_match = PORTS[PORTS.Port == row["Port"]]
    if not port_match.empty:
        for column in ("PortName", "Country", "url", "WB_Type", "WB_ISO3", "WB_Region"):
            if column in row and column in port_match:
                row[column] = port_match.iloc[0][column]
    elif "," in row["Port"]:
        row["PortName"], row["Country"] = [part.strip() for part in row["Port"].split(",", 1)]
    return row


def apply_grid_edits(edits):
    updated = LOG.set_index("Entry_ID", drop=False).copy()
    for entry_id, values in edits.items():
        if entry_id not in updated.index:
            continue
        date_value = pd.to_datetime(values.get("Date"), errors="coerce")
        if pd.isna(date_value):
            raise ValueError("Every edited entry needs a valid date.")
        cruise_value = pd.to_numeric(values.get("Cruise_Number"), errors="coerce")
        if pd.isna(cruise_value) or float(cruise_value) < 1 or not float(cruise_value).is_integer():
            raise ValueError("Cruise number must be a positive whole number.")
        for column in ("Line", "Ship", "Port"):
            if not str(values.get(column, "")).strip():
                raise ValueError(f"{column} is required.")
        updated.at[entry_id, "Date"] = date_value
        updated.at[entry_id, "Year"] = date_value.year
        updated.at[entry_id, "Cruise_Number"] = int(cruise_value)
        for column in ("Line", "Ship", "Stateroom", "Port", "With", "Arrive", "Depart", "Notes"):
            value = values.get(column)
            if value not in (None, "") and column in ("Arrive", "Depart"):
                value = format_time(str(value))
            updated.at[entry_id, column] = str(value).strip() if value not in (None, "") else pd.NA
        updated.at[entry_id, "ship"] = str(values["Ship"]).strip()

        port_name = canonical_port(str(values["Port"]))
        updated.at[entry_id, "Port"] = port_name
        port_match = PORTS[PORTS.Port == port_name]
        for column in ("PortName", "Country", "url", "WB_Type", "WB_ISO3", "WB_Region"):
            if column in updated:
                updated.at[entry_id, column] = pd.NA
        if not port_match.empty:
            for column in ("PortName", "Country", "url", "WB_Type", "WB_ISO3", "WB_Region"):
                if column in updated and column in port_match:
                    updated.at[entry_id, column] = port_match.iloc[0][column]
        elif "," in port_name:
            updated.at[entry_id, "PortName"], updated.at[entry_id, "Country"] = [
                part.strip() for part in port_name.split(",", 1)
            ]
    return updated.reset_index(drop=True)


CSV_ENTRY_FIELDS = [
    "Cruise_Number", "Date", "Arrive", "Depart", "Line", "Ship",
    "Stateroom", "Port", "With", "Notes",
]


def log_entry_key(row):
    cruise = pd.to_numeric(row.get("Cruise_Number"), errors="coerce")
    date = pd.to_datetime(row.get("Date"), errors="coerce")
    values = [int(cruise) if pd.notna(cruise) else ""]
    values.append(date.strftime("%Y-%m-%d") if pd.notna(date) else "")
    for column in CSV_ENTRY_FIELDS[2:]:
        value = row.get(column)
        if pd.notna(value):
            if column in ("Arrive", "Depart"):
                value = format_time(str(value))
            elif column == "Port":
                value = canonical_port(str(value))
        values.append("" if pd.isna(value) else str(value).strip())
    return tuple(values)


SHARED_CRUISE_FIELDS = ("Line", "Ship", "Stateroom", "With")


def field_text(value):
    return "" if pd.isna(value) else str(value).strip()


def cruise_entries(number):
    return LOG.loc[LOG.Cruise_Number.astype(str).eq(number)].sort_values("Date", kind="stable")


def cruise_revision(entries):
    # Detect a change made after the editor loaded this cruise.
    values = [(row["Entry_ID"], log_entry_key(row)) for row in entries.to_dict("records")]
    return sha256(repr(values).encode()).hexdigest()


def make_itinerary_entries(sail_date, cruise_number, line, ship, stateroom, people,
                           itinerary, previous=None):
    """Validate and build every stop before publishing the edited itinerary."""
    sail_date = pd.to_datetime(sail_date, errors="coerce")
    if pd.isna(sail_date):
        raise ValueError("Enter a valid sail date.")
    if not itinerary:
        raise ValueError("Add at least one itinerary row.")

    originals = [] if previous is None else previous.to_dict("records")
    header = tuple(field_text(value) for value in (line, ship, stateroom, people))
    original_header = tuple(field_text(originals[0][field]) for field in SHARED_CRUISE_FIELDS) if originals else ()
    entries = []
    seen = set()
    has_sail_day = False
    for position, (day, arrive, depart, port, notes) in enumerate(itinerary, 1):
        try:
            number = pd.to_numeric(day, errors="coerce")
            if pd.isna(number) or number < 1 or not float(number).is_integer():
                raise ValueError("Day must be a positive whole number.")
            has_sail_day |= number == 1
            date = sail_date + pd.Timedelta(days=int(number) - 1)

            # Existing exports may have different companions or rooms by stop.
            # Keep those values unless the user changes the corresponding cruise field.
            original = originals[position - 1] if position <= len(originals) else None
            details = dict(zip(SHARED_CRUISE_FIELDS, header))
            if original:
                for field, initial, value in zip(SHARED_CRUISE_FIELDS, original_header, header):
                    if value == initial:
                        details[field] = field_text(original[field])

            row = make_log_entry(date, cruise_number, arrive, depart, details["Line"],
                                 details["Ship"], details["Stateroom"], port, details["With"], notes)
            if original:
                if field_text(original["Port"]) == row["Port"]:
                    for column in ("PortName", "Country", "url", "WB_Type", "WB_ISO3", "WB_Region"):
                        if column in original:
                            row[column] = original[column]
                row = {**original, **{field: row[field] for field in (
                    *CSV_ENTRY_FIELDS, "Year", "ship", "PortName", "Country", "url",
                    "WB_Type", "WB_ISO3", "WB_Region",
                ) if field in row}}
            key = log_entry_key(row)
            if key in seen:
                raise ValueError("This stop duplicates an earlier row in the itinerary.")
        except (ValueError, OverflowError) as error:
            raise ValueError(f"Itinerary row {position}: {error}") from error
        seen.add(key)
        entries.append(row)
    if not has_sail_day:
        raise ValueError("Include an itinerary row for Day 1, the sail date.")
    return entries


def import_log_csv(contents, filename):
    if not contents or not filename or not filename.lower().endswith(".csv"):
        raise ValueError("Choose a CSV file exported from this cruise log.")
    try:
        _, encoded = contents.split(",", 1)
        frame = pd.read_csv(io.BytesIO(base64.b64decode(encoded)), encoding="utf-8-sig")
    except Exception as exc:
        raise ValueError("The CSV file could not be read.") from exc
    missing = [column for column in CSV_ENTRY_FIELDS if column not in frame.columns]
    if missing:
        raise ValueError("CSV is missing required columns: " + ", ".join(missing))

    existing_keys = {log_entry_key(row) for row in LOG.to_dict("records")}
    incoming_keys = set()
    additions = []
    for record in frame.to_dict("records"):
        def clean(column):
            value = record.get(column)
            return None if pd.isna(value) else str(value).strip()

        row = make_log_entry(
            record.get("Date"), record.get("Cruise_Number"), clean("Arrive"),
            clean("Depart"), clean("Line"), clean("Ship"), clean("Stateroom"),
            clean("Port"), clean("With"), clean("Notes"),
        )
        key = log_entry_key(row)
        if key not in existing_keys and key not in incoming_keys:
            additions.append(row)
            incoming_keys.add(key)
    updated = pd.concat([LOG, pd.DataFrame(additions)], ignore_index=True) if additions else LOG.copy()
    return updated, len(additions), len(frame) - len(additions)


def people_summary(df, group):
    rows = []
    for key, part in df.groupby(group, dropna=True, sort=True):
        rows.append({group: key, "Days_Aboard": part.Date.nunique(),
                     "Nights_Aboard": part.Date.nunique() - part.Cruise_Number.nunique(),
                     "Sailings": part.Cruise_Number.nunique(),
                     "With": ", ".join(sorted({p.strip() for s in part.With.dropna()
                                                for p in str(s).split(",")})),
                     "Ships": ", ".join(part.Ship.dropna().astype(str).unique()),
                     "Countries": ", ".join(part.Country.dropna().astype(str).unique()),
                     "First_Onboard": part.Date.min(), "Last_Onboard": part.Date.max()})
    return pd.DataFrame(rows)


def cruise_map(df, cruise_number):
    """Build a Leaflet map with a light basemap and readable port popups."""
    stops = df[df.Port.notna() & (df.Port != "At Sea")].merge(
        PORTS[["Port", "geometry"]], on="Port", how="inner", validate="many_to_one"
    )
    if stops.empty:
        return html.P("No mapped port stops for this selection.")
    stops = gpd.GeoDataFrame(stops, geometry="geometry", crs=PORTS.crs)
    stops = stops.sort_values("Date")
    if cruise_number == "ALL":
        points = stops.groupby("Port", as_index=False).agg(
            Days_In_Port=("Date", "nunique"),
            Num_Visits=("Cruise_Number", "nunique"),
            First_Visit=("Date", "min"), Last_Visit=("Date", "max"),
            Ships=("Ship", lambda values: ", ".join(values.dropna().astype(str).unique())),
            With=("With", lambda values: ", ".join(values.dropna().astype(str).unique())),
        ).merge(PORTS[["Port", "geometry"]], on="Port", how="left")
        points = gpd.GeoDataFrame(points, geometry="geometry", crs=PORTS.crs)
        focus = points
    else:
        points = stops.drop_duplicates(["Date", "Port"], keep="first").copy()
        points["Cruise_Day"] = (points.Date - points.Date.min()).dt.days + 1
        focus = points

    locations = [(float(point.y), float(point.x)) for point in focus.geometry
                 if point is not None and not point.is_empty]
    center = [sum(p[0] for p in locations) / len(locations),
              sum(p[1] for p in locations) / len(locations)]
    m = folium.Map(location=center, zoom_start=3, tiles=None, control_scale=True,
                   prefer_canvas=True, scrollWheelZoom=True, touchZoom=True)
    folium.TileLayer(
        tiles="OpenStreetMap", name="OpenStreetMap", overlay=False,
        control=True, show=True,
    ).add_to(m)
    folium.TileLayer(
        tiles="https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
        attr="Sources: Esri, DigitalGlobe, GeoEye, i-cubed, USDA FSA, USGS, AEX, Getmapping, Aerogrid, IGN, IGP, swisstopo, and the GIS User Community",
        name="Satellite", overlay=False, control=True, show=False,
    ).add_to(m)
    folium.TileLayer(
        tiles="https://{s}.tile.opentopomap.org/{z}/{x}/{y}.png",
        attr="Map data: © OpenStreetMap contributors, SRTM | Map style: © OpenTopoMap",
        name="Topographic Map", overlay=False, control=True, show=False,
    ).add_to(m)
    Fullscreen(position="topright", title="Full screen", title_cancel="Exit full screen").add_to(m)

    if cruise_number != "ALL" and len(locations) > 1:
        folium.PolyLine(locations, color="#dc542f", weight=3.5, opacity=0.85,
                        tooltip=f"Cruise {escape(str(cruise_number))} itinerary").add_to(m)

    days = (points.Cruise_Day if cruise_number != "ALL" else points.Days_In_Port)
    min_days, max_days = int(days.min()), max(1, int(days.max()))

    def ski_marker_color(value):
        # Match the ski log's yellow-to-red ramp for logged locations.
        ratio = (float(value) - min_days) / max(max_days - min_days, 1)
        red, green, blue = 255, round(230 * (1 - ratio)), round(80 * (1 - ratio))
        return f"#{red:02x}{green:02x}{blue:02x}"

    for _, row in points.iterrows():
        point = row.geometry
        if point is None or point.is_empty:
            continue
        day_or_days = int(row.Cruise_Day if cruise_number != "ALL" else row.Days_In_Port)
        date = row.Date.strftime("%Y-%m-%d") if cruise_number != "ALL" else ""
        popup_fields = [f"<b>{escape(str(row.Port))}</b>"]
        if date:
            popup_fields.append(f"{date} · Day {day_or_days}")
        else:
            popup_fields.extend([
                f"{day_or_days} days in port · {int(row.Num_Visits)} cruises",
                f"First: {row.First_Visit:%Y-%m-%d} · Last: {row.Last_Visit:%Y-%m-%d}",
                f"Ships: {escape(str(row.Ships))}", f"With: {escape(str(row.With))}",
            ])
        folium.CircleMarker(
            location=[point.y, point.x], radius=max(4, min(3 + day_or_days * 2, 18)),
            color=ski_marker_color(day_or_days), weight=1, fill=True,
            fill_color=ski_marker_color(day_or_days),
            fill_opacity=0.92, tooltip=f"{row.Port}" + (f" · {date}" if date else ""),
            popup=folium.Popup("<br>".join(popup_fields), max_width=320),
        ).add_to(m)

    south, west, north, east = focus.total_bounds[1], focus.total_bounds[0], focus.total_bounds[3], focus.total_bounds[2]
    if abs(north - south) < 0.5:
        south, north = south - 0.5, north + 0.5
    if abs(east - west) < 0.5:
        west, east = west - 0.5, east + 0.5
    m.fit_bounds([[south, west], [north, east]], padding=(30, 30), max_zoom=7)
    folium.LayerControl(collapsed=True).add_to(m)
    m.get_root().header.add_child(folium.Element("""
    <style>
      html, body, #map { width: 100%; height: 100%; margin: 0; }
      #map { touch-action: none; -ms-touch-action: none; overscroll-behavior: contain; }
    </style>
    """))
    return html.Iframe(
        srcDoc=m.get_root().render(), title="Cruise port map",
        style={"width": "100%", "height": "74vh", "minHeight": "520px",
               "border": "0", "borderRadius": "8px", "touchAction": "none",
               "overscrollBehavior": "contain"},
    )


@app.callback(Output("tab-content", "children"), Input("tabs", "value"), Input("view", "value"),
              Input("years", "value"), Input("cruise", "value"), Input("line", "value"),
              Input("ship", "value"), Input("person", "value"), Input("country", "value"),
              Input("port", "value"), Input("log-version", "data"))
def render_tab(tab_name, view_name, years, cruise, line, ship, person, country, port, _log_version):
    df = selected_data(years, cruise, line, ship, person, country, port)
    if tab_name == "tab-Metadata":
        operators, data = ship_metadata_catalog()
        data = data[["line", "ship", "Item", "Value"]]
        return html.Div([
            dcc.Checklist(id="sailed-only", options=[{"label": " Restrict to only ships we have sailed on", "value": "yes"}], value=[]),
            html.Label("Cruise Line", htmlFor="meta-line"),
            dcc.Dropdown(id="meta-line", options=choices(operators.line), value="ALL", clearable=False),
            html.Label("Ship", htmlFor="meta-ship"),
            dcc.Dropdown(id="meta-ship", options=choices(data.ship), value="ALL", clearable=False),
            html.Label("Metadata Item", htmlFor="meta-item"),
            dcc.Dropdown(id="meta-item", options=choices(data.Item), value="ALL", clearable=False),
            html.P("Ship facts were scraped from Wikipedia; source values may use inconsistent units."),
            html.Div(id="meta-table"),
        ])
    if tab_name == "tab-Manage":
        return None
    if tab_name == "tab-Map":
        return cruise_map(df, cruise)
    if df.empty:
        return html.P("No cruise records for this selection.")
    if tab_name == "tab-Graph":
        if view_name == "by Line":
            cruise_starts = (
                df.dropna(subset=["Line", "Ship", "Cruise_Number", "Date"])
                .groupby(["Line", "Ship", "Cruise_Number"], as_index=False)
                .Date.min()
            )
            sail_dates = cruise_starts.groupby(["Line", "Ship"]).Date.agg(
                lambda dates: "<br>".join(
                    f"• {date}" for date in dates.dt.strftime("%Y-%m-%d").sort_values()
                )
            ).reset_index(name="Sail Dates")
            chart_data = (
                df.dropna(subset=["Line", "Ship", "Cruise_Number"])
                .groupby(["Line", "Ship"], as_index=False)
                .Date.nunique()
                .rename(columns={"Date": "Days Aboard"})
                .merge(sail_dates, on=["Line", "Ship"], how="left")
            )
            line_order = (
                chart_data.groupby("Line")["Days Aboard"]
                .sum()
                .sort_values(ascending=False)
                .index.tolist()
            )
            fig = px.bar(
                chart_data, x="Line", y="Days Aboard", color="Ship", barmode="stack",
                title="Days Aboard by Cruise Line and Ship",
                labels={"Line": "Cruise Line", "Days Aboard": "Days Aboard", "Ship": "Ship"},
                custom_data=["Sail Dates"],
            )
            for trace in fig.data:
                trace.hovertemplate = (
                    f"<b>{trace.name}</b><br>%{{customdata[0]}}<br>"
                    "Cruise line: %{x}<br>Days aboard: %{y}<extra></extra>"
                )
            fig.update_xaxes(categoryorder="array", categoryarray=line_order,
                             tickangle=45, ticklabelposition="outside bottom")
        elif view_name == "by Person":
            chart_data = (
                df.assign(Person=df.With.fillna("").str.split(","))
                .explode("Person")
            )
            chart_data["Person"] = chart_data.Person.str.strip()
            chart_data = (
                chart_data[chart_data.Person.ne("")]
                .dropna(subset=["Person", "Line", "Ship", "Date"])
                .groupby(["Person", "Line", "Ship"], as_index=False)
                .Date.nunique()
                .rename(columns={"Date": "Days Aboard"})
            )
            person_order = (
                chart_data.groupby("Person")["Days Aboard"]
                .sum().sort_values(ascending=False).index.tolist()
            )
            fig = stacked_line_ship_chart(
                chart_data, "Person", "Days Aboard",
                "Days Aboard by Person, Cruise Line, and Ship", person_order,
            )
        elif view_name == "by Ship":
            chart_data = (
                df.dropna(subset=["Line", "Ship", "Date"])
                .groupby(["Ship", "Line"], as_index=False)
                .Date.nunique()
                .rename(columns={"Date": "Days Aboard"})
            )
            ship_order = (
                chart_data.groupby("Ship")["Days Aboard"]
                .sum()
                .sort_values(ascending=False)
                .index.tolist()
            )
            fig = px.bar(
                chart_data, x="Ship", y="Days Aboard", color="Line",
                barmode="stack", title="Days Aboard by Ship and Cruise Line",
                labels={"Ship": "Ship", "Days Aboard": "Days Aboard", "Line": "Cruise Line"},
            )
            fig.update_xaxes(categoryorder="array", categoryarray=ship_order,
                             tickangle=45, ticklabelposition="outside bottom")
        elif view_name == "by Cruise":
            chart_data = (
                df.dropna(subset=["Cruise_Number", "Ship", "Line", "Date"])
                .groupby(["Cruise_Number", "Ship", "Line"], as_index=False)
                .agg(**{"Days Aboard": ("Date", "nunique"),
                        "Start Date": ("Date", "min")})
            )
            chart_data["Cruise"] = [
                cruise_label(number, ship)
                for number, ship in zip(chart_data.Cruise_Number, chart_data.Ship)
            ]
            cruise_order = chart_data.sort_values(
                "Cruise_Number", key=lambda values: values.map(cruise_number_sort_key)
            ).Cruise.drop_duplicates().tolist()
            fig = stacked_line_ship_chart(
                chart_data, "Cruise", "Days Aboard",
                "Days Aboard by Cruise, Cruise Line, and Ship", cruise_order,
            )
        elif view_name == "by Port":
            chart_data = (
                df[df.Port.notna() & (df.Port != "At Sea")]
                .dropna(subset=["Ship", "Line", "Date"])
                .groupby(["Port", "Line", "Ship"], as_index=False)
                .Date.nunique()
                .rename(columns={"Date": "Days In Port"})
            )
            port_order = (
                chart_data.groupby("Port")["Days In Port"]
                .sum().sort_values(ascending=False).index.tolist()
            )
            fig = stacked_line_ship_chart(
                chart_data, "Port", "Days In Port",
                "Days in Port by Cruise Line and Ship", port_order,
            )
        elif view_name == "by Country":
            chart_data = (
                df.dropna(subset=["Country", "Ship", "Line", "Date"])
                .groupby(["Country", "Line", "Ship"], as_index=False)
                .Date.nunique()
                .rename(columns={"Date": "Days in Country"})
            )
            country_order = (
                chart_data.groupby("Country")["Days in Country"]
                .sum().sort_values(ascending=False).index.tolist()
            )
            fig = stacked_line_ship_chart(
                chart_data, "Country", "Days in Country",
                "Days in Country by Cruise Line and Ship", country_order,
            )
        else:
            chart_data = (
                df.dropna(subset=["Year", "Ship", "Line", "Date"])
                .groupby(["Year", "Ship", "Line"], as_index=False)
                .Date.nunique()
                .rename(columns={"Date": "Days Aboard"})
            )
            chart_data["Year"] = chart_data.Year.astype(int)
            fig = stacked_line_ship_chart(
                chart_data, "Year", "Days Aboard",
                "Days Aboard by Year, Cruise Line, and Ship", year_axis=True,
            )
        fig.update_layout(height=620, margin={"l": 10, "r": 10, "t": 45, "b": 10},
                          legend_title_text="Ship" if view_name == "by Line" else "Cruise Line",
                          hovermode="closest")
        return dcc.Graph(figure=fig)
    if view_name == "Detail_Log":
        return table(df.drop(columns=[c for c in ["Year", "PortName", "Country", "url", "Entry_ID"]
                              if c in df], errors="ignore"))
    if view_name == "Summary":
        dates = df.Date.dropna()
        cruises = df.groupby("Cruise_Number").agg(start=("Date", "min"), end=("Date", "max"))
        totals = pd.DataFrame({"Statistic": ["Total Nights", "Total Days Cruising", "Sailings",
            "Cruise Lines", "Ships", "Ports Visited", "Countries Visited", "First", "Last"],
            "Value": [max(0, dates.nunique() - df.Cruise_Number.nunique()), dates.nunique(),
            df.Cruise_Number.nunique(), df.Line.nunique(), df.Ship.nunique(),
            df.loc[df.Port != "At Sea", "Port"].nunique(),
            df.loc[df.Port != "At Sea", "Country"].nunique(),
            dates.min().strftime("%Y-%m-%d") if len(dates) else "",
            dates.max().strftime("%Y-%m-%d") if len(dates) else ""]})
        # Keep the mixed count/date values as text so the grid does not infer a
        # numeric column type and discard the First/Last date strings.
        totals["Value"] = totals["Value"].astype(str)
        nights = (cruises.end - cruises.start).dt.days.dropna()
        cruise_stats = pd.DataFrame([
            {"Metric": label, "Max": int(series.max()) if len(series) else None,
             "Min": int(series.min()) if len(series) else None,
             "Avg": round(series.mean(), 2) if len(series) else None}
            for label, series in [("Nights per Cruise", nights), ("Days per Cruise", nights + 1)]
        ])
        return html.Div([html.H3("Totals for selected log"), table(totals),
            html.H4("Cruise lengths"), table(cruise_stats),
            html.P("An itinerary can include multiple port stops in one day.")])
    if view_name == "by Person":
        exploded = df.assign(People=df.With.fillna("").str.split(",")).explode("People")
        exploded["People"] = exploded.People.str.strip()
        return table(people_summary(exploded, "People"))
    if view_name in ("by Line", "by Year"):
        return table(people_summary(df.assign(Year=df.Year.astype("Int64")),
                                    "Line" if view_name == "by Line" else "Year"))
    if view_name == "by Ship":
        result = people_summary(df, "Ship")
        if "ship" in SHIPS:
            result = result.merge(SHIPS, left_on="Ship", right_on="ship", how="left")
            result = result.drop(columns=["ship"])
        return table(result)
    if view_name == "by Port":
        ports = df[df.Port.notna() & (df.Port != "At Sea")].groupby("Port").agg(
            Num_Visits=("Cruise_Number", "nunique"), Days_In_Port=("Date", "nunique"),
            Ships=("Ship", lambda s: ", ".join(s.dropna().astype(str).unique())),
            First_Visit=("Date", "min"), Last_Visit=("Date", "max")).reset_index()
        return table(ports)
    if view_name == "by Country":
        return table(people_summary(df[df.Country.notna()], "Country"))
    if view_name == "by Cruise":
        rows = []
        for number, part in df.groupby("Cruise_Number", sort=False):
            ports = part.loc[part.Port != "At Sea", "Port"].dropna().unique()
            rows.append({"Cruise_Number": number, "Cruise": cruise_label(number, part.Ship.iloc[-1]),
                "Line": part.Line.iloc[-1], "Ship": part.Ship.iloc[-1],
                "Nights_Aboard": (part.Date.max() - part.Date.min()).days,
                "Days_Aboard": part.Date.nunique(), "Ports": ", ".join(ports), "Num_Ports": len(ports),
                "Num_Sea_Days": part.loc[part.Port == "At Sea", "Date"].nunique(),
                "Countries": ", ".join(part.Country.dropna().unique()),
                "Start": part.Date.min(), "End": part.Date.max(),
                "Start_Port": part.Port.iloc[0], "End_Port": part.Port.iloc[-1]})
        rows.sort(key=lambda row: cruise_number_sort_key(row["Cruise_Number"]))
        return table(pd.DataFrame(rows))
    return html.P("Choose a tab")


@app.callback(
    Output("years", "min"), Output("years", "max"), Output("years", "marks"),
    Output("years", "value"),
    Output("cruise", "options"), Output("cruise", "value"),
    Output("line", "options"), Output("line", "value"),
    Output("ship", "options"), Output("ship", "value"),
    Output("person", "options"), Output("person", "value"),
    Output("country", "options"), Output("country", "value"),
    Output("port", "options"), Output("port", "value"),
    Output("manage-cruise-to-edit", "options"),
    Input("log-version", "data"), prevent_initial_call=True,
)
def refresh_log_filters(_version):
    low, high = year_range(LOG)
    marks = {year: str(year) for year in range(low, high + 1, 2)}
    marks.setdefault(high, str(high))
    people = sorted({
        name.strip()
        for value in LOG["With"].dropna()
        for name in str(value).split(",")
        if name.strip()
    })
    return (
        low, high, marks, [low, high],
        cruise_choices(LOG), "ALL",
        choices(LOG.Line), "ALL",
        choices(LOG.Ship), "ALL",
        [{"label": "ALL", "value": "ALL"}] + [{"label": name, "value": name} for name in people], "ALL",
        choices(LOG.Country), "ALL",
        choices(LOG.Port), "ALL",
        cruise_choices(LOG)[1:],
    )


@app.callback(
    Output("manage-entries-panel", "style"),
    Output("manage-password-modal", "is_open"),
    Output("manage-password-error", "children"),
    Output("manage-auth", "data"),
    Output("manage-password", "value"),
    Input("tabs", "value"), Input("manage-password-submit", "n_clicks"),
    State("manage-password", "value"), State("manage-auth", "data"),
    prevent_initial_call=True,
)
def gate_manage_access(tab_name, _clicks, password, authenticated):
    visible = {"display": "block"} if tab_name == "tab-Manage" else {"display": "none"}
    if tab_name == "tab-Manage" and not MANAGE_PASSWORD:
        return {"display": "none"}, True, "Set CRUISE_MANAGE_PASSWORD to enable editing.", False, ""
    if ctx.triggered_id == "manage-password-submit":
        valid = bool(isinstance(password, str) and MANAGE_PASSWORD
                     and compare_digest(password.encode(), MANAGE_PASSWORD.encode()))
        session["manage_authorized"] = valid
        if valid:
            return visible, False, "", True, ""
        return {"display": "none"}, True, "Incorrect password.", False, ""
    if manage_authorized():
        return visible, False, "", True, no_update
    if tab_name == "tab-Manage":
        return {"display": "none"}, True, "", False, no_update
    return {"display": "none"}, False, "", False, no_update


@app.callback(
    Output("manage-edit-data", "data"), Output("manage-edit-status", "children"),
    Input("manage-grid", "cellValueChanged"), Input("log-version", "data"),
    State("manage-edit-data", "data"), State("manage-auth", "data"),
    prevent_initial_call=True,
)
def track_grid_edits(change, _version, current, authenticated):
    if not manage_authorized():
        return {}, ""
    if ctx.triggered_id == "log-version":
        return {}, ""
    if not change:
        return no_update, no_update
    row = change.get("data") or {}
    entry_id = row.get("Entry_ID")
    if not entry_id:
        return no_update, no_update
    edits = dict(current or {})
    edits[str(entry_id)] = row
    return edits, f"{len(edits)} edited row(s) not saved"


@app.callback(Output("manage-grid", "rowData"), Input("log-version", "data"),
              Input("manage-auth", "data"))
def refresh_manage_grid(_version, authenticated):
    if not manage_authorized():
        return []
    entries = LOG.sort_values("Date", ascending=False, kind="stable").reset_index(drop=True).copy()
    entries.insert(0, "Entry #", range(1, len(entries) + 1))
    entries["Date"] = entries.Date.dt.strftime("%Y-%m-%d")
    entries = entries[[
        "Entry_ID", "Entry #", "Date", "Cruise_Number", "Line", "Ship",
        "Stateroom", "Port", "With", "Arrive", "Depart", "Notes",
    ]].astype(object)
    return entries.where(pd.notna(entries), "").to_dict("records")


@app.callback(
    Output("manage-remove-confirm", "displayed"),
    Input("manage-remove", "n_clicks"), State("manage-grid", "selectedRows"),
    State("manage-auth", "data"),
    prevent_initial_call=True,
)
def confirm_manage_remove(_clicks, selected_rows, authenticated):
    return bool(manage_authorized() and selected_rows)


@app.callback(
    Output({"type": "itinerary-port-warning", "index": MATCH}, "hidden"),
    Input({"type": "itinerary-port", "index": MATCH}, "value"),
)
def update_port_warning(value):
    return not unknown_port(value)


def format_time_on_blur(blur_count, value):
    formatted = format_time(value)
    return formatted if blur_count and formatted != value else no_update


for time_field in ("arrive", "depart"):
    time_input = {"type": f"itinerary-{time_field}", "index": MATCH}
    app.callback(
        Output(time_input, "value"), Input(time_input, "n_blur"),
        State(time_input, "value"), prevent_initial_call=True,
    )(format_time_on_blur)


def empty_cruise_form():
    return None, next_cruise_number(), None, None, None, None, [itinerary_row(0, 1)]


def serialize_log_changes(callback):
    """Keep concurrent submissions from overwriting each other's log changes."""
    lock = Lock()

    @wraps(callback)
    def run(*args, **kwargs):
        with lock:
            return callback(*args, **kwargs)

    return run


@app.callback(
    Output("manage-status", "children"), Output("log-version", "data"),
    Output("manage-grid", "selectedRows"),
    Output("manage-date", "date"), Output("manage-cruise-number", "value"),
    Output("manage-line", "value"), Output("manage-ship", "value"),
    Output("manage-stateroom", "value"), Output("manage-with", "value"),
    Output("manage-itinerary", "children"),
    Output("manage-editing-id", "data"), Output("manage-save", "children"),
    Output("manage-edit-mode", "children"),
    Input("manage-save", "n_clicks"), Input("manage-save-changes", "n_clicks"),
    Input("manage-import", "n_clicks"), Input("manage-remove-confirm", "submit_n_clicks"),
    Input("manage-edit-selected", "n_clicks"), Input("manage-cancel-edit", "n_clicks"),
    Input("manage-add-day", "n_clicks"), Input("manage-remove-day", "n_clicks"),
    State("manage-date", "date"), State("manage-cruise-number", "value"),
    State("manage-line", "value"), State("manage-ship", "value"),
    State("manage-stateroom", "value"), State("manage-with", "value"),
    *[State({"type": f"itinerary-{field.lower()}", "index": ALL}, "value")
      for field in ITINERARY_FIELDS],
    State("manage-grid", "selectedRows"), State("log-version", "data"),
    State("manage-edit-data", "data"), State("manage-import-upload", "contents"),
    State("manage-import-upload", "filename"), State("manage-auth", "data"),
    State("manage-editing-id", "data"), State("manage-cruise-to-edit", "value"),
    prevent_initial_call=True,
)
@serialize_log_changes
def manage_log_entries(_save, _save_changes, _import, _remove, _edit_selected, _cancel_edit,
                       _add_day, _remove_day, sail_date, cruise_number, line, ship,
                       stateroom, people, days, arrives, departs, ports, notes,
                       selected_rows, version, edits, import_contents, import_filename,
                       authenticated, editing_id, cruise_to_edit):
    keep_form = (no_update,) * 7
    clear_edit = (None, "Save Cruise", "")
    keep_edit = (no_update, no_update, no_update)
    edits = edits or {}
    starting_number = next_cruise_number()

    def keep_draft():
        number = next_cruise_number() if cruise_number in (None, starting_number) else no_update
        return no_update, number, *keep_form[2:]

    if not manage_authorized():
        return (dbc.Alert("Unlock Manage Entries before making changes.", color="danger", className="d-inline-block mb-0"),
                no_update, no_update, *keep_form, *keep_edit)

    if ctx.triggered_id in ("manage-add-day", "manage-remove-day"):
        rows = Patch()
        if ctx.triggered_id == "manage-add-day":
            numbers = [day for day in days if isinstance(day, (int, float)) and day >= 1]
            rows.append(itinerary_row(len(days), int(max(numbers, default=0)) + 1))
        elif len(days) > 1:
            del rows[len(days) - 1]
        else:
            return (no_update, no_update, no_update, *keep_form, *keep_edit)
        return (no_update, no_update, no_update, *keep_form[:-1], rows, *keep_edit)

    if ctx.triggered_id == "manage-edit-selected":
        if edits or editing_id:
            return (dbc.Alert("Save or cancel pending edits before loading a cruise.", color="warning", className="d-inline-block mb-0"),
                    no_update, no_update, *keep_form, *keep_edit)
        if not cruise_to_edit:
            return (dbc.Alert("Choose a cruise to edit.", color="warning", className="d-inline-block mb-0"),
                    no_update, no_update, *keep_form, *keep_edit)
        match = cruise_entries(cruise_to_edit)
        if match.empty:
            return (dbc.Alert("The selected cruise was not found.", color="warning", className="d-inline-block mb-0"),
                    no_update, no_update, *keep_form, *keep_edit)
        first = match.Date.min()
        date_value = first.strftime("%Y-%m-%d") if pd.notna(first) else None
        header = match.iloc[0]
        itinerary = [
            itinerary_row(
                index,
                (row["Date"].normalize() - first.normalize()).days + 1 if pd.notna(row["Date"]) else None,
                {field: field_text(row[field]) for field in ITINERARY_FIELDS[1:]},
            )
            for index, row in enumerate(match.to_dict("records"))
        ]
        form_values = (
            date_value,
            int(header.Cruise_Number),
            *(field_text(header[field]) for field in SHARED_CRUISE_FIELDS),
            itinerary,
        )
        label = cruise_label(header.Cruise_Number, header.Ship)
        editing = {"number": cruise_to_edit, "revision": cruise_revision(match)}
        return (dbc.Alert(f"Loaded {len(itinerary):,} itinerary row(s).", color="info", className="d-inline-block mb-0"),
                no_update, [], *form_values, editing, "Save Cruise Changes", f"Editing {label}")
    if ctx.triggered_id == "manage-cancel-edit":
        return (dbc.Alert("Edit canceled.", color="info", className="d-inline-block mb-0"),
                no_update, [], *empty_cruise_form(), *clear_edit)
    if ctx.triggered_id == "manage-save-changes":
        if editing_id:
            return (dbc.Alert("Save or cancel the form edit before saving table edits.", color="warning", className="d-inline-block mb-0"),
                    no_update, no_update, *keep_form, *keep_edit)
        if not edits:
            return (dbc.Alert("There are no unsaved edits.", color="info", className="d-inline-block mb-0"),
                    no_update, no_update, *keep_form, *keep_edit)
        try:
            updated = apply_grid_edits(edits)
            save_managed_log(updated)
            return (dbc.Alert("Changes saved.", color="success", className="d-inline-block mb-0"),
                    (version or 0) + 1, [], *keep_draft(), *keep_edit)
        except Exception as exc:
            return (dbc.Alert(str(exc), color="warning", className="d-inline-block mb-0"),
                    no_update, no_update, *keep_form, *keep_edit)

    if ctx.triggered_id == "manage-save":
        if edits:
            return (dbc.Alert("Save or discard the table edits before saving the cruise.", color="warning", className="d-inline-block mb-0"),
                    no_update, no_update, *keep_form, *keep_edit)
        try:
            previous = None
            base = LOG
            if editing_id:
                previous = cruise_entries(editing_id["number"])
                if previous.empty or cruise_revision(previous) != editing_id["revision"]:
                    raise ValueError("This cruise changed after you opened it. Cancel and load it again before saving.")
                base = LOG.loc[~LOG.Entry_ID.isin(previous.Entry_ID)]

            rows = make_itinerary_entries(
                sail_date, cruise_number, line, ship, stateroom, people,
                list(zip(days, arrives, departs, ports, notes, strict=True)), previous=previous,
            )
            if editing_id and pd.to_numeric(base.Cruise_Number, errors="coerce").eq(rows[0]["Cruise_Number"]).any():
                raise ValueError("That cruise number already belongs to another cruise.")
            existing = {log_entry_key(row) for row in base.to_dict("records")}
            if any(log_entry_key(row) in existing for row in rows):
                raise ValueError("An itinerary row already exists in the log. Review the cruise before saving.")
            message = (f"Cruise updated with {len(rows):,} itinerary row(s)." if editing_id
                       else f"Cruise saved with {len(rows):,} itinerary row(s).")
            updated = pd.concat([base, pd.DataFrame(rows)], ignore_index=True)
            save_managed_log(updated)
            return (dbc.Alert(message, color="success", className="d-inline-block mb-0"),
                    (version or 0) + 1, [], *empty_cruise_form(), *clear_edit)
        except Exception as exc:
            return (dbc.Alert(str(exc), color="warning", className="d-inline-block mb-0"),
                    no_update, no_update, *keep_form, *keep_edit)

    if ctx.triggered_id == "manage-import":
        if edits or editing_id:
            return (dbc.Alert("Save or cancel pending edits before importing a CSV.", color="warning", className="d-inline-block mb-0"),
                    no_update, no_update, *keep_form, *keep_edit)
        try:
            updated, added, skipped = import_log_csv(import_contents, import_filename)
            if not added:
                return (dbc.Alert(f"No new rows imported; skipped {skipped:,} duplicate entries.", color="info", className="d-inline-block mb-0"),
                        no_update, [], *keep_form, *keep_edit)
            save_managed_log(updated)
            return (dbc.Alert(f"Imported {added:,} rows; skipped {skipped:,} duplicates.", color="success", className="d-inline-block mb-0"),
                    (version or 0) + 1, [], *keep_draft(), *keep_edit)
        except Exception as exc:
            return (dbc.Alert(f"Import failed: {exc}", color="danger", className="d-inline-block mb-0"),
                    no_update, no_update, *keep_form, *keep_edit)

    if edits or editing_id:
        return (dbc.Alert("Save the table edits before removing an entry.", color="warning", className="d-inline-block mb-0"),
                no_update, no_update, *keep_form, *keep_edit)
    if not selected_rows:
        return (dbc.Alert("Select a log entry first.", color="warning", className="d-inline-block mb-0"),
                no_update, [], *keep_form, *keep_edit)
    entry_id = selected_rows[0].get("Entry_ID")
    updated = LOG[LOG.Entry_ID != entry_id].copy()
    if len(updated) == len(LOG):
        return (dbc.Alert("The selected entry was not found.", color="warning", className="d-inline-block mb-0"),
                no_update, [], *keep_form, *keep_edit)
    try:
        save_managed_log(updated)
        return (dbc.Alert("Entry removed.", color="success", className="d-inline-block mb-0"),
                (version or 0) + 1, [], *keep_draft(), *keep_edit)
    except Exception as exc:
        return (dbc.Alert(f"Remove failed: {exc}", color="danger", className="d-inline-block mb-0"),
                no_update, no_update, *keep_form, *keep_edit)


@app.callback(Output("log-download", "data"), Input("manage-export", "n_clicks"),
              State("manage-auth", "data"),
              prevent_initial_call=True)
def export_managed_log(_clicks, authenticated):
    if not manage_authorized():
        return no_update
    export = LOG.drop(columns=["Entry_ID"], errors="ignore").copy()
    export["Date"] = export.Date.dt.strftime("%Y-%m-%d")
    return dcc.send_string(export.to_csv(index=False), "cruise-log.csv", type="text/csv")


@app.callback(Output("meta-table", "children"), Input("tabs", "value"),
              Input("sailed-only", "value"), Input("meta-line", "value"),
              Input("meta-ship", "value"), Input("meta-item", "value"),
              Input("log-version", "data"))
def render_metadata(tab_name, sailed, line, ship, item, _log_version):
    if tab_name != "tab-Metadata":
        return None
    operators, data = ship_metadata_catalog()
    if sailed:
        data = data[data.ship.isin(LOG.ship.dropna().unique())]
    if line != "ALL": data = data[data.line == line]
    if ship != "ALL": data = data[data.ship == ship]
    if item != "ALL": data = data[data.Item == item]
    return table(data[["line", "ship", "Item", "Value"]].sort_values(["ship", "Item"]))


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "8050")), debug=False)
