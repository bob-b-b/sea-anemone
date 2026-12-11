import sys, os, uuid
from tkinter import filedialog, Tk

fpath = os.path.dirname(os.path.abspath(__file__))
if fpath not in sys.path:
    sys.path.append(fpath)

# Report exports render through kaleido, which needs a Chrome/Chromium executable. The installer
# bundles a Chrome for Testing copy next to the exe (see build_nuitka_sea_anemone.bat); point
# choreographer at it via BROWSER_PATH when present (dev runs and user-set values are left alone).
from pathlib import Path as _Path
for _base in {_Path(sys.executable).resolve().parent, _Path(__file__).resolve().parent}:
    if (_base / 'chrome').is_dir():
        _hits = sorted((_base / 'chrome').glob('chrome-*/chrome.exe'))
        if _hits:
            os.environ.setdefault('BROWSER_PATH', str(_hits[0]))
            break

import session
global sesh
sesh =  None#session.Session.from_workbench("C:\\Users\\au646858\\Downloads\\tTEM_Aug_HM_MOD_inv.xyz")
#sesh.save("C:\\Users\\au646858\\Downloads\\tTEM_Aug_HM_MOD_inv_session\\")

if sesh is None:
    sesh = session.Session()

from tempfile import NamedTemporaryFile
with NamedTemporaryFile() as f:
    tempdir = os.path.dirname(f.name)
session_tracker = os.path.join(tempdir, 'anemone_projects.txt')


from panels import *
from inversion_panels import *
from dash import dcc
from dash import Dash, callback_context, ALL, Patch
from dash.exceptions import PreventUpdate
from dash import Input, Output, State, html, dcc, ctx
from dash_bootstrap_components import themes
import dash_bootstrap_components as dbc
from dash.dash import no_update
import numpy as np
import pandas as pd


import plotly.basedatatypes
plotly.basedatatypes.convert_to_base64 = lambda obj: None

import temframe


external_stylesheets = [themes.BOOTSTRAP]
app = Dash(__name__, suppress_callback_exceptions=True, assets_folder='assets',  external_stylesheets=external_stylesheets)
app.title = "Sea Anemone"

docs_root = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'docs', 'build', 'html'))


MAX_RECENT_SESSIONS = 10
if os.path.exists(session_tracker):
    with open(session_tracker, 'rt') as f:
        session_files = [x.strip() for x in f.readlines() if x.strip()]
    # most recent last in the file; keep the latest few that still exist (the list only ever grew)
    session_files = list(dict.fromkeys(reversed(session_files)))[:MAX_RECENT_SESSIONS * 3]
    session_files = [x for x in session_files if os.path.exists(x)][:MAX_RECENT_SESSIONS]
    session_files.reverse()

else:
    session_files = []

m1        = Map(data=sesh.overview)
dbdt1     = dbdtSounding(   dataframe=sesh.data)
dbdt2     = dbdtSection(    dataframe=sesh.data)
rhoa      = rhoaSounding(   dataframe=sesh.data)
mod1      = ModelGraph(     dataframe=sesh.models )
mod2      = ModelSection(   dataframe=sesh.models )
table_overview = TableOverview()
m1.res_panel = mod2
# window of sites the sections zoom to and the soundings show, plus the map selection; ordered along the tTEM section's x axis
buf = SiteBuffer(length=50)
buf.section = dbdt2
m1.buffer = dbdt2.buffer = mod2.buffer = buf
Simple_inv = SimpleInversion(dataframe=sesh.data)
Multi_inv = MultiInversion( dataframe=sesh.data )
Sing_inv  = Single_site(    dataframe=sesh.data, rho=10 )
u1        = Upload(session_files=session_files)

from model3d_panel import Model3D
from report_panel import ReportPanel, busy_overlay
mod3d = Model3D()
report_panel = ReportPanel()

hkr       = HotKeyReminder()

panels = [u1, m1, dbdt1, dbdt2, mod1, table_overview, mod2, mod3d, report_panel, Simple_inv, Multi_inv, Sing_inv, rhoa, hkr]
nodes = [node for panel in panels for node in panel.to_nodes()]


html_header = html.H1('Sea Anemone', style={'width': '100%'})

import layouts

flex_layout = dfl.FlexLayout(
            id="flex-layout",
            model=layouts.upload,
            children=nodes,
            useStateForModel=False,        
        )
app.layout = html.Div([
    dcc.Location(id='url', refresh='callback-nav'),
    dcc.Interval(id= "inv-log-poll", interval=1000, n_intervals=0, disabled=True),  # Poll every 2 seconds
    dcc.Store(id="session-save-complete"),
    dcc.Store(id="starting-model", data={"rho": 10.0,"depth": np.cumsum(np.logspace(0, 1.3, 31)).tolist()}),
    dcc.Store(id='starting-model-selected',data=[]),
    dcc.Store(id='data-buffer',data={"length": 50, "start_site":0}),
    dcc.Store(id='table-overview-refresh', data=None),
    dcc.Store(id='table-row-click', data=None),       # set by assets/table_overview.js on row clicks: {row, shift}
    dcc.Store(id='table-click-anchor', data=None),    # last ticked row, the anchor for shift-click ranges
    dcc.Store(id='map-hover-site', data=None),
    dcc.Store(id='model-3d-camera', data=None),   # last camera of the 3D view (report, export)
    dcc.Store(id='export-request', data=None),
    # Alt / Ctrl+Alt + click on the model section (compare_windows.py)
    dcc.Store(id='compare-click', data=None),
    dcc.Store(id='section-plain-click', data=None),
    dcc.Store(id='compare-state', data=None),
    html.Div(id='compare-window-container', children=[]),
    busy_overlay(),   # covers the app while the report is generated
    dbc.Modal([
        dbc.ModalHeader(dbc.ModalTitle(id='borehole-compare-title')),
        dbc.ModalBody(dcc.Graph(id='borehole-compare-graph', style={'height': '65vh'})),
    ], id='borehole-compare-modal', size='xl', is_open=False),
    html.Div([dbc.Toast(
                    "⛔ Please Zoom or Pan in the map.",
                    id="zoom-toast",
                    header="Map Not Ready",
                    is_open=False,
                    dismissable=True,
                    duration=4000, # Disappears after 4 seconds
                    icon="danger",
                    style={"position": "fixed", "top": "50%", "left": "50%", "transform": "translate(-50%, -50%)", "width": 350, "zIndex": 9999,"textAlign": "center"},
                ),
            ], id="toast-container"),
    html.Div([
        dbc.ButtonGroup([
            dbc.Button("1. Load Data",  id="upload_layout",    color="primary"),
            dbc.Button("2. Process",    id="process_layout",   disabled=False,  color="secondary"),
            dbc.Button("3. Invert",     id="invert_layout",    disabled=False,  color="secondary"),
            dbc.Button("4. QC",         id="review_layout",    disabled=False,  color="secondary"),
            dbc.Button("5. Interpret",  id="interpret_layout", disabled=False, color="secondary"),
        ], style={'width': '100%'})
    ], style={
        'position': 'fixed',
        'top': '0',
        'left': '0',
        'right': '0',
        'height': '60px',
        'width': '100%',
        'background': '#f8f9fa',
        'borderBottom': '1px solid #ddd',
        'zIndex': '1000',
        'display': 'flex',
        'alignItems': 'center',
        'padding': '0 10px'
    }),
    html.Div([flex_layout], style={'marginTop': '60px'}),  # Push content below fixed header
    html.Div(id='output-click'),
])

for panel in panels:
    panel.add_callbacks(app)

import compare_windows
compare_windows.add_callbacks(app, mod2)




def show_sites(site_ids):
    """the sounding panels and the 1D model graph show these sites"""
    if sesh.data is not None:
        dbdt1.dataframe = sesh.data[sesh.data['site_id'].isin(site_ids)].copy()
        rhoa.dataframe  = dbdt1.dataframe.copy()
    if sesh.models is not None:
        mod1.dataframe = sesh.models[sesh.models['site_id'].isin(site_ids)].copy()
        mod1.buffer_start, mod1.buffer_len = 0, max(len(site_ids), 1)


def select_sites(site_ids, move=True):
    """select sites everywhere: dotted boxes in the sections, highlight markers on the map, and the soundings / 1D model
    graph show them. A single site is also the highlighted site that Previous/Next step from. With move, the buffer
    window follows sites outside it (scrolling to a single site, centring on several)."""
    site_ids = list(site_ids)
    buf.selected = site_ids
    GATE_SELECTION.clear()   # new sites: no gates picked yet
    highlighted = site_ids[0] if len(site_ids) == 1 else None
    for panel in [m1, mod1, mod2, dbdt2]:
        panel.highlighted = highlighted
    if move and not set(site_ids) <= set(buf.window()):
        if len(site_ids) == 1:
            buf.scroll_to(site_ids[0])
        else:
            buf.center_on(site_ids)
    show_sites(site_ids)


def map_selection_patch():
    patch = Patch()
    for layer, site_ids in (('buffer', buf.window()), ('highlight', buf.selected)):
        trace_index = m1._layers.index(layer)
        sites = m1.dataframe.loc[m1.dataframe['site_id'].isin(site_ids)]
        patch['data'][trace_index]['lat'] = sites['latitude'].tolist()
        patch['data'][trace_index]['lon'] = sites['longitude'].tolist()
        patch['data'][trace_index]['customdata'] = [[site_id] for site_id in sites['site_id'].tolist()]
    return patch


def map_highlight_patch(site_ids):
    """only the map's highlight markers on site_ids (the selection and the buffer window are unchanged)"""
    patch = Patch()
    trace_index = m1._layers.index('highlight')
    sites = m1.dataframe.loc[m1.dataframe['site_id'].isin(site_ids)]
    patch['data'][trace_index]['lat'] = sites['latitude'].tolist()
    patch['data'][trace_index]['lon'] = sites['longitude'].tolist()
    patch['data'][trace_index]['customdata'] = [[site_id] for site_id in sites['site_id'].tolist()]
    return patch


def selected_gate_ids(selected):
    """data_ids of the gates in a plot's selectedData"""
    return {p['customdata'][1] for p in (selected or {}).get('points', [])
            if isinstance(p.get('customdata'), list) and len(p['customdata']) > 2 and p['customdata'][1] is not None}


@app.callback(
    m1.output, dbdt2.output, dbdt1.output, rhoa.output,
    Input('sounding', 'selectedData'),
    Input('rhoa', 'selectedData'),
    prevent_initial_call=True
)
def sync_selected_gates(sounding_selected, rhoa_selected):
    # gates picked in the sounding / apparent resistivity plot become the selection everywhere: highlighted in the
    # other plot and the transect (only patched in, so nothing is redrawn and the selection stays), their sites
    # marked on the map; Disable / Enable then act on exactly these gates
    GATE_SELECTION.clear()
    GATE_SELECTION.update(selected_gate_ids(ctx.triggered[0]['value']))
    source = ctx.triggered_id
    site_ids = sorted(sesh.data.loc[sesh.data['data_id'].isin(GATE_SELECTION), 'site_id'].unique()) if GATE_SELECTION else buf.selected
    map_patch = map_highlight_patch(site_ids) if m1.dataframe is not None and hasattr(m1, '_layers') else no_update
    return (map_patch, gate_selection_patch(dbdt2),
            gate_selection_patch(dbdt1) if source != 'sounding' else no_update,
            gate_selection_patch(rhoa) if source != 'rhoa' else no_update)


def section_selection_patch(panel):
    if not hasattr(panel, '_site_buffer_site_x'):
        return no_update
    selection = go.Figure()
    x_range = apply_site_buffer(selection, panel._site_buffer_site_x, panel.buffer, panel.buffer_zoom() if hasattr(panel, 'buffer_zoom') else True)
    patch = Patch()
    patch['layout']['shapes'] = (
        panel._site_buffer_static_shapes
        + [shape.to_plotly_json() for shape in selection.layout.shapes or ()]
    )
    # the highlighted gates follow the gate selection (cleared when sites are picked on the map)
    for i, ids in getattr(panel, '_marker_ids', None) or []:
        patch['data'][i]['selectedpoints'] = [j for j, v in enumerate(ids) if v in GATE_SELECTION] if GATE_SELECTION else None
    if x_range is not None:
        patch['layout']['xaxis']['range'] = x_range
        patch['layout']['xaxis']['autorange'] = False
    return patch


@app.callback(
    dbdt1.output, dbdt2.output, rhoa.output, mod1.output, mod2.output, m1.output,
    Output("data-buffer", "data", allow_duplicate=True),
    Input('map', 'selectedData'),
    prevent_initial_call=True
)
def handle_map_interactions(selected_data):
    if not selected_data or 'points' not in selected_data:
        raise PreventUpdate
    curve_number = m1._layers.index('sites')
    selected_sites = sorted({point['customdata'][0] for point in selected_data['points'] if point['curveNumber']==curve_number and 'customdata' in point})
    if not selected_sites:
        raise PreventUpdate

    # sites already in the buffer window are just outlined in the sections; otherwise the window moves to centre on them
    select_sites(selected_sites)
    return (dbdt1.render(), section_selection_patch(dbdt2), rhoa.render(), mod1.render(),
            section_selection_patch(mod2), map_selection_patch(), buf.store())

app.clientside_callback(
    hkr.javascript,
    Output("disableButton", "id"),
    Input("disableButton", "id")
)

# Hovering the data/model section moves the map's 'hover' marker to the nearest site, entirely in the browser
# (Plotly.restyle on one trace), so the map is never re-rendered. Sections carry a site/x lookup in layout.meta.
map_hover_js = """
function(hoverData) {
    const mapGd = document.querySelector('#map .js-plotly-plot');
    if (!mapGd || !mapGd.data) return window.dash_clientside.no_update;
    const iHover = mapGd.data.findIndex(t => t.name === 'hover');
    if (iHover < 0) return window.dash_clientside.no_update;

    const num = v => (typeof v === 'number') ? v : Date.parse(v);
    let site = null;
    if (hoverData && hoverData.points && hoverData.points.length) {
        const srcId = window.dash_clientside.callback_context.triggered[0].prop_id.split('.')[0];
        const src = document.querySelector('#' + srcId + ' .js-plotly-plot');
        const meta = src && src.layout && src.layout.meta;
        const x = num(hoverData.points[0].x);
        const y = num(hoverData.points[0].y);
        if (meta && meta.site_ux && !isNaN(x) && !isNaN(y)) {
            // 3D view: the site nearest to the hovered point (UTM easting / northing)
            let bestD = Infinity;
            for (let i = 0; i < meta.site_ux.length; i++) {
                const d = (meta.site_ux[i] - x) ** 2 + (meta.site_uy[i] - y) ** 2;
                if (d < bestD) { bestD = d; site = meta.site_id[i]; }
            }
        } else if (meta && meta.site_x && !isNaN(x)) {
            let bestD = Infinity;
            for (let i = 0; i < meta.site_x.length; i++) {
                const d = Math.abs(num(meta.site_x[i]) - x);
                if (d < bestD) { bestD = d; site = meta.site_id[i]; }
            }
        }
    }
    // skip if unchanged; the length check catches the server re-rendering the map (which empties the trace)
    const shown = (mapGd.data[iHover].lat || []).length > 0;
    if (mapGd._hoverSite === site && shown === (site !== null)) return window.dash_clientside.no_update;
    mapGd._hoverSite = site;

    let lat = [], lon = [];
    if (site !== null) {
        for (const t of mapGd.data) {
            if (t.name === 'hover' || !t.customdata) continue;
            const j = t.customdata.findIndex(c => (Array.isArray(c) ? c[0] : c) === site);
            if (j >= 0) { lat = [t.lat[j]]; lon = [t.lon[j]]; break; }
        }
    }
    Plotly.restyle(mapGd, {lat: [lat], lon: [lon]}, [iHover]);
    return site;
}
"""
# one callback per section, since each section panel is only in some of the layouts (and the 3D view)
for section_id in [dbdt2.id, mod2.id, mod3d.id]:
    app.clientside_callback(
        map_hover_js,
        Output('map-hover-site', 'data', allow_duplicate=True),
        Input(section_id, 'hoverData'),
        prevent_initial_call=True
    )

@app.callback(
    dbdt1.output, dbdt2.output, rhoa.output,
    Output('table-overview-refresh', 'data', allow_duplicate=True),
    Input("disableButton", "n_clicks"),
    Input("enableButton", "n_clicks"),
    State('interpret_layout','color'),
    prevent_initial_call=True,
)
def show_value(n1, n2, interpret_layout_color):
    if interpret_layout_color == 'primary':
        raise PreventUpdate
    if str(ctx.triggered_id) == 'disableButton':
        inuse = False
    elif str(ctx.triggered_id) == 'enableButton':
        inuse = True

    # the gates last selected in any of the three plots (they're highlighted in all of them); taking whichever plot
    # had a selection, in a fixed order, could act on an old selection left in another plot
    data_ids = list(GATE_SELECTION)
    if not data_ids:
        raise PreventUpdate

    for df_data in [sesh.data, dbdt1.dataframe, dbdt2.dataframe, rhoa.dataframe]:
        df_data.loc[df_data['data_id'].isin(data_ids), 'inuse_manual'] = inuse
        df_data['include'] = temframe.include_mask(df_data)

    return dbdt1.render(), dbdt2.render(), rhoa.render(), uuid.uuid4().hex

@app.callback(
    dbdt1.output, rhoa.output, m1.output, mod1.output, mod2.output, dbdt2.output,
    Input(dbdt2.id, 'selectedData'),
    prevent_initial_call=True,
)
def update_selection_from_section(selected_data):
    if not selected_data or 'points' not in selected_data or len(selected_data['points']) == 0:
        raise PreventUpdate

    site_ids = sorted({point['customdata'][2] for point in selected_data['points'] if 'customdata' in point} - {-1})
    if not site_ids:
        raise PreventUpdate
    select_sites(site_ids, move=False)
    GATE_SELECTION.update(selected_gate_ids(selected_data))   # highlighted in the sounding plots rendered below too
    return (dbdt1.render(), rhoa.render(), map_selection_patch(), mod1.render(),
            section_selection_patch(mod2), section_selection_patch(dbdt2))

@app.callback(
    m1.output, dbdt1.output, dbdt2.output, rhoa.output, mod1.output, mod2.output,
    Output('data-buffer', 'data', allow_duplicate=True),
    Input('beginning-buffer', 'n_clicks'),
    Input('prev-buffer', 'n_clicks'),
    Input('next-buffer', 'n_clicks'),
    Input('buffer-length-input', 'value'),
    prevent_initial_call=True
)
def move_buffer(beginning_clicks, prev_clicks, next_clicks, length):
    trigger = ctx.triggered_id
    if trigger == 'buffer-length-input':
        if not length or int(length) < 1:
            raise PreventUpdate
        # same start, new length; keeps the selection
        buf.length = int(length)
        buf.window()
        return (map_selection_patch(), no_update, section_selection_patch(dbdt2), no_update,
                no_update, section_selection_patch(mod2), buf.store())

    if trigger == 'beginning-buffer':
        buf.start = 0
    else:
        buf.step(-1 if trigger == 'prev-buffer' else 1)
    window = buf.window()
    buf.selected = []
    GATE_SELECTION.clear()
    for panel in [m1, mod1, mod2, dbdt2]:
        panel.highlighted = None
    show_sites(window)
    return (map_selection_patch(), dbdt1.render(), section_selection_patch(dbdt2), rhoa.render(),
            mod1.render(), section_selection_patch(mod2), buf.store())

@app.callback(
    m1.output,
    Input("invert_layout", "n_clicks"),
    Input("review_layout", "n_clicks"),
    prevent_initial_call=True
)
def refresh_map_sites(*_):
    # gates disabled in Process since the map was drawn (grey sites have nothing left to invert)
    if sesh.data is None:
        raise PreventUpdate
    m1.dataframe = sesh.overview.copy()
    return m1.render()

@app.callback(
    Output("model_section", "figure", allow_duplicate=True),
    Output("model_graph", "figure", allow_duplicate=True),
    Input("review_layout", "n_clicks"),
    State("invert_layout", "color"),
    prevent_initial_call=True
)
def update_model_on_review(_, invert_color):
    mod2.zoom_to_buffer = True
    mod2.dataframe = sesh.models.copy() if sesh.models is not None else None
    mod1.dataframe = sesh.models.copy() if sesh.models is not None else None
    return mod2.render(), mod1.render()

@app.callback(
    Output("model_section", "figure", allow_duplicate=True),
    Input("interpret_layout", "n_clicks"),
    State("invert_layout", "color"),
    prevent_initial_call=True
)
def update_model_on_interpret(_, invert_color):
    mod2.zoom_to_buffer = False   # a line in full (ModelSection.buffer_zoom)
    mod2.dataframe = sesh.models.copy() if sesh.models is not None else None
    return mod2.render()


@app.callback(
    mod3d.output,
    Input("interpret_layout", "n_clicks"),
    prevent_initial_call=True
)
def update_3d_on_interpret(_):
    mod3d.dataframe = sesh.models.copy() if sesh.models is not None else None
    mod3d.selected = list(buf.selected)
    return mod3d.render()


SECTION_COLOUR_KEYS = ['vmin', 'vmax', 'reverse_colorscale', 'log_colorbar', 'quantity']


@app.callback(
    mod3d.output,
    *[Input({'type': f'settings-{mod2.id}', 'key': key}, 'value') for key in SECTION_COLOUR_KEYS],
    prevent_initial_call=True
)
def update_3d_colours(*values):
    # the 3D view takes its colours from the model section: redrawn when those change (applied here as well, since
    # the section's own settings callback may run after this one)
    for key, value in zip(SECTION_COLOUR_KEYS, values):
        if value is None or value == '':
            continue
        if key in ('vmin', 'vmax'):
            try:
                value = float(value)
            except (TypeError, ValueError):
                continue
            if value <= 0:
                continue
        elif key in ('reverse_colorscale', 'log_colorbar'):
            value = value is True or value == 'true'
        setattr(mod2.settings, key, value)
    if mod3d.dataframe is None:
        raise PreventUpdate
    return mod3d.render()


@app.callback(
    Output('model-3d-camera', 'data'),
    Input('model_3d', 'relayoutData'),
    State('model-3d-camera', 'data'),
    prevent_initial_call=True,
)
def remember_3d_camera(relayout, camera):
    # relayoutData holds only the last event (a resize replaces it); keep the last camera seen, whole or in parts
    if not relayout:
        raise PreventUpdate
    camera, changed = dict(camera or {}), False
    for key, value in relayout.items():
        if key == 'scene.camera' and isinstance(value, dict):
            camera.update(value)
            changed = True
        elif key.startswith('scene.camera.'):
            camera[key[len('scene.camera.'):]] = value
            changed = True
    if not changed:
        raise PreventUpdate
    return camera


# which Interpret view is on screen (section or 3D) is read in the browser at click time, before the export runs
app.clientside_callback(
    """
    function(n_clicks) {
        if (!n_clicks) { return window.dash_clientside.no_update; }
        const el = document.getElementById('model_3d');
        const r = el ? el.getBoundingClientRect() : null;
        return {n_clicks: n_clicks, export_3d: !!(el && el.offsetParent !== null && r.width > 0 && r.height > 0)};
    }
    """,
    Output('export-request', 'data'),
    Input('exportViewButton', 'n_clicks'),
    prevent_initial_call=True,
)


def export_toast(lines, icon='success'):
    from exports import output_folder
    children = [html.Div(line) for line in lines]
    children.append(html.Div(f"in {output_folder()}", style={"fontSize": "0.85rem", "color": "#6c757d"}))
    return True, html.Div(children), icon


@app.callback(
    Output('export-toast', 'is_open'),
    Output('export-toast', 'children'),
    Output('export-toast', 'icon'),
    Input('export-request', 'data'),
    State('model-3d-camera', 'data'),
    running=[(Output('exportViewButton', 'disabled'), True, False)],
    prevent_initial_call=True,
)
def export_view_callback(request, camera):
    from exports import export_view
    if not request or sesh.data is None:
        raise PreventUpdate
    export_3d = bool(request.get('export_3d')) and sesh.models is not None
    try:
        png, kmz, dropped = export_view(export_3d=export_3d, camera=camera if export_3d else None)
    except Exception as e:
        print(f'Export failed: {e}')
        return True, f'Export failed: {e}', 'danger'
    lines = [f'Saved {os.path.basename(p)}' for p in (png, kmz) if p]
    if dropped:
        lines.append("The satellite background couldn't be downloaded, so the map is without it.")
    return export_toast(lines, 'warning' if dropped else 'success')


@app.callback(
    Output('export-toast', 'is_open', allow_duplicate=True),
    Output('export-toast', 'children', allow_duplicate=True),
    Output('export-toast', 'icon', allow_duplicate=True),
    Input('exportShpButton', 'n_clicks'),
    running=[(Output('exportShpButton', 'disabled'), True, False)],
    prevent_initial_call=True,
)
def export_shapefile_callback(n_clicks):
    from exports import export_shapefiles
    if not n_clicks:
        raise PreventUpdate
    if sesh.data is None:
        return True, "No data loaded to export.", "warning"
    try:
        written, skipped = export_shapefiles()
    except Exception as e:
        print(f'Shapefile export failed: {e}')
        return True, f'Shapefile export failed: {e}', 'danger'
    lines = [f'Saved {os.path.basename(p)}' for p in written] + [f'Not written: {s}' for s in skipped]
    return export_toast(lines)


# ---------------------------------------------------------------- boreholes

@app.callback(
    Output('borehole-upload-container', 'style'),
    Input('use-borehole', 'value'),
)
def toggle_borehole_upload(use_borehole):
    return {'display': 'block' if use_borehole else 'none', 'marginTop': '10px'}


@app.callback(
    Output('output-borehole-upload', 'children'),
    m1.output, mod2.output,
    Input('upload-borehole', 'contents'),
    Input('use-borehole', 'value'),
    State('upload-borehole', 'filename'),
    prevent_initial_call=True,
)
def upload_borehole(contents, use_borehole, filename):
    import base64, boreholes
    if ctx.triggered_id == 'use-borehole':
        if use_borehole or getattr(sesh, 'boreholes', None) is None:
            raise PreventUpdate
        sesh.boreholes = None   # unticked: boreholes off
        message = 'Boreholes removed.'
    else:
        if not contents:
            raise PreventUpdate
        text = base64.b64decode(contents.split(',')[-1]).decode('utf-8', errors='replace')
        try:
            sesh.boreholes = boreholes.read_bor(text)
        except Exception as e:
            return html.Div(f'Could not read {filename}: {e}', style={'color': '#b02a37'}), no_update, no_update
        ids = boreholes.borehole_sites(sesh.boreholes)['bh_id'].tolist()
        message = f"{len(ids)} borehole(s) loaded from {filename}: {', '.join(map(str, ids[:20]))}{' ...' if len(ids) > 20 else ''}"
        # where they are, and a warning (with the likely right UTM zone) when they are far from the soundings
        site = sesh.site if sesh.data is not None and sesh.site is not None else None
        where, far = boreholes.location_check(sesh.boreholes, None if site is None else site['latitude'].values,
                                              None if site is None else site['longitude'].values)
        message = html.Div([html.Div(message), html.Div(where, style={'color': '#b02a37' if far else '#555',
                                                                       'fontWeight': 600 if far else 'normal'})])
    # without soundings the map shows the boreholes on their own
    return (message if isinstance(message, html.Div) else html.Div(message), m1.render(),
            mod2.render() if mod2.dataframe is not None else no_update)


@app.callback(
    Output('borehole-compare-modal', 'is_open'),
    Output('borehole-compare-title', 'children'),
    Output('borehole-compare-graph', 'figure'),
    Input('map', 'clickData'),
    Input('section-plain-click', 'data'),
    prevent_initial_call=True,
)
def compare_borehole(map_click, section_click):
    # a click on a borehole (map marker or section column; their customdata is 'BH:<id>') opens the comparison;
    # section clicks come without Alt (Alt / Ctrl+Alt clicks open the floating windows instead, compare_windows.py)
    import boreholes
    click = ctx.triggered[0]['value']
    if not click or not click.get('points') or getattr(sesh, 'boreholes', None) is None:
        raise PreventUpdate
    custom = click['points'][0].get('customdata')
    custom = custom[0] if isinstance(custom, list) and custom else custom
    if not (isinstance(custom, str) and custom.startswith('BH:')):
        raise PreventUpdate
    bh_id = custom[3:]
    match = sesh.boreholes['bh_id'].astype(str) == bh_id
    if not match.any():
        raise PreventUpdate
    bh_id = sesh.boreholes.loc[match, 'bh_id'].iloc[0]
    fig, near = boreholes.comparison_figure(sesh.boreholes, boreholes.rock_colors(sesh.boreholes), bh_id, sesh.models,
                                            float(mod2.settings.borehole_radius or 100), mod2.settings)
    title = f'Borehole {bh_id}' + (f' and the nearest TEM model(s): ' + ', '.join(f'site {s} ({d:.0f} m)' for s, d in near) if near
                                   else f' (no TEM model within {mod2.settings.borehole_radius:g} m)')
    return True, title, fig


@app.callback(
    [Output('output-click', 'children', allow_duplicate=True),
    Output('session-save-complete', 'data', allow_duplicate=True),],
    Input('saveButton', 'n_clicks'),
    prevent_initial_call=True,
    allow_duplicate=True
)
def save_session(n1):
    if sesh.save_dir is None:
        root = Tk()
        root.withdraw()  # Hide the root window
        root.attributes('-topmost', True)
        root.lift()
        root.focus_force()
        root.update()
        folder_path = filedialog.askdirectory(title="Select Save Directory", parent=root)
        print(folder_path)
        root.destroy()  # Destroy the root window after selection
        if not folder_path:
            raise PreventUpdate
        sesh.save_dir = folder_path + '/' if not folder_path.endswith('/') else folder_path
    if sesh.save_dir not in u1.session_files:
        u1.session_files.append(sesh.save_dir)
        with open(session_tracker, 'w') as f:
            for item in u1.session_files:
                f.write(f"{item}\n")

    sesh.save(folder=sesh.save_dir)
    print(f'Session saved to {sesh.save_dir}')
    message = f"Session saved to {sesh.save_dir}"
    return message, {"dir": sesh.save_dir}

@app.callback(
    Output("output-click", "children", allow_duplicate=True),
    m1.output, mod1.output, dbdt1.output, Multi_inv.output, mod2.output, dbdt2.output, rhoa.output,
    Output("data-buffer", "data", allow_duplicate=True),
    Input('highlight_prev', 'n_clicks'),
    Input('highlight_next', 'n_clicks'),
    State('invert_layout',  'color'),
    State('flex-layout', 'model'),
    prevent_initial_call=True,
)
def highlight_change(n1, n2, invert_layout_color, model):
    if not ctx.triggered:
        raise PreventUpdate
    trigger_id = ctx.triggered[0]['prop_id'].split('.')[0]

    highlighted = m1.highlighted
    if trigger_id == 'highlight_prev':
        step = -1
    elif trigger_id == 'highlight_next':
        step = 1
    else:
        raise PreventUpdate

    if highlighted is None:
        # with several sites selected, step from the first / last of them
        if not buf.selected:
            raise PreventUpdate
        order = [site for site in buf.sites() if site in buf.selected]
        highlighted = (order or buf.selected)[0 if step == -1 else -1]

    # step to the neighbouring site along the section x axis
    sites = buf.sites()
    idx = np.flatnonzero(sites == highlighted)
    if len(idx) == 0:
        highlighted = highlighted + step
    else:
        highlighted = sites[int(np.clip(idx[0] + step, 0, len(sites) - 1))]

    select_sites([highlighted])
    # slide the buffer window along when the highlight nears its edge
    buf.scroll_to(highlighted)
    m1.is_last_tab = False
    return (
        ctx.triggered_id,
        map_selection_patch(),
        mod1.render(),
        dbdt1.render(),
        Multi_inv.render(),
        section_selection_patch(mod2),
        section_selection_patch(dbdt2),
        rhoa.render(),
        buf.store(),
    )

from map import cdist

@app.callback(
    m1.output, mod1.output, dbdt1.output, mod2.output, dbdt2.output, rhoa.output,
    Output('data-buffer', 'data', allow_duplicate=True),
    Input('model_section', 'clickData'),
    Input('tTEM', 'clickData'),
    Input('map', 'clickData'),
    State('invert_layout',  'color'),
    State('review_layout', 'color'),
    State('interpret_layout', 'color'),
    prevent_initial_call=True
)
def cross_panel_click(model_click, ttem_click, map_click, invert_layout_color, review_layout_color, interpret_layout_color):
    if not ctx.triggered:
        raise PreventUpdate
    trigger_id = ctx.triggered[0]['prop_id'].split('.')[0]
    click_data = ctx.triggered[0]['value']
    site_id = None

    if not click_data or 'points' not in click_data:
        raise PreventUpdate
    custom = click_data['points'][0].get('customdata')
    if isinstance(custom, str) and custom.startswith('BH:'):
        raise PreventUpdate   # a borehole: opens the comparison instead (compare_borehole)
    if trigger_id in ('tTEM', 'model_section'):
        # the site nearest to the click (a model cell's x is its centre, not the site's position)
        site_x = getattr(dbdt2 if trigger_id == 'tTEM' else mod2, '_site_buffer_site_x', None)
        x_value = click_data['points'][0].get('x')
        if site_x is None or len(site_x) == 0 or x_value is None:
            raise PreventUpdate
        site_id = (site_x.astype(float) - float(x_value)).abs().idxmin()
    elif trigger_id == 'map':
        if m1._layers[click_data['points'][0]['curveNumber']] in ('buffer', 'sites', 'nodata', 'highlight'):
            x_value,y_value = click_data['points'][0]['lon'],click_data['points'][0]['lat']
            all_dist = cdist(m1.dataframe.latitude, m1.dataframe.longitude, y_value+0.00000002, x_value+0.000000002)
            site_id = m1.dataframe.loc[np.argmin(all_dist), 'site_id']
    if site_id is None:
        raise PreventUpdate

    # a site clicked on the map may be outside the buffer window
    select_sites([site_id])
    return (map_selection_patch(), mod1.render(), dbdt1.render(), section_selection_patch(mod2),
            section_selection_patch(dbdt2), rhoa.render(), buf.store())

@app.callback(
    m1.output, mod1.output, dbdt1.output, mod2.output, dbdt2.output, rhoa.output,
    Output('data-buffer', 'data', allow_duplicate=True),
    Input('table-overview-data', 'active_cell'),
    State('table-overview-data', 'derived_viewport_data'),
    prevent_initial_call=True
)
def table_row_click(cell, rows):
    # a click on a row of the table (any tab: sites, measurements, models) selects its sounding everywhere, as a
    # click on the map does; active_cell's row counts within the page as shown (sorted / filtered)
    if not cell or not rows or cell.get('row') is None or cell['row'] >= len(rows):
        raise PreventUpdate
    site_id = rows[cell['row']].get('site_id')
    if site_id is None or sesh.data is None:
        raise PreventUpdate
    known = sesh.data['site_id'].unique()
    match = [s for s in known if str(s) == str(site_id) or (isinstance(site_id, (int, float)) and s == site_id)]
    if not match:
        raise PreventUpdate
    select_sites([match[0]])
    return (map_selection_patch(), mod1.render(), dbdt1.render(), section_selection_patch(mod2),
            section_selection_patch(dbdt2), rhoa.render(), buf.store())


# The ticked rows are managed entirely in the browser: assets/table_overview.js reports every row click
# (row index + shift flag) through 'table-row-click', and this callback keeps selected_row_ids up to date.
# Clicking a row ticks/unticks it; shift-click ticks the range from the last clicked row; the toolbar buttons
# tick every row that passes the filter (every page) or none. The checkbox column itself is hidden (CSS).
table_selection_js = """
function(click, _all, _none, selected, virtualIds, pageCurrent, pageSize, anchor) {
    const trig = window.dash_clientside.callback_context.triggered[0].prop_id.split('.')[0];
    const same = (a, b) => String(a) === String(b);
    // publish the ticked ids so assets/table_overview.js can highlight the rows itself (the hidden
    // checkboxes do not reliably reflect an externally set selected_row_ids)
    const publish = (sel, anch) => {
        window.__qcSelectedIds = (sel || []).map(String);
        if (window.anemoneQcApply) window.anemoneQcApply();
        return [sel, anch];
    };
    if (trig === 'table-select-none') return publish([], null);
    if (trig === 'table-select-all') return publish((virtualIds || []).slice(), null);
    // two outputs, so no_update must be returned per output: a bare no_update makes the renderer's
    // zip() do Array(NaN) -> "RangeError: Invalid array length", which kills all further callbacks
    const skip = [window.dash_clientside.no_update, window.dash_clientside.no_update];
    if (!click || click.row === null || click.row === undefined) return skip;
    const ids = virtualIds || [];
    const size = (typeof pageSize === 'number' && pageSize > 0) ? pageSize : ids.length;
    const vi = (pageCurrent || 0) * size + click.row;   // data-dash-row counts within the shown page
    if (vi < 0 || vi >= ids.length) return skip;
    const rowId = ids[vi];
    const sel = (selected || []).slice();
    if (click.shift && anchor !== null && anchor !== undefined && ids.some(id => same(id, anchor))) {
        const ai = ids.findIndex(id => same(id, anchor));
        const lo = Math.min(ai, vi), hi = Math.max(ai, vi);
        for (let i = lo; i <= hi; i++) if (!sel.some(s => same(s, ids[i]))) sel.push(ids[i]);
        return publish(sel, anchor);
    }
    const j = sel.findIndex(s => same(s, rowId));
    if (j >= 0) sel.splice(j, 1); else sel.push(rowId);
    return publish(sel, rowId);
}
"""
app.clientside_callback(
    table_selection_js,
    [Output('table-overview-data', 'selected_row_ids'),
     Output('table-click-anchor', 'data')],
    [Input('table-row-click', 'data'),
     Input('table-select-all', 'n_clicks'),
     Input('table-select-none', 'n_clicks')],
    [State('table-overview-data', 'selected_row_ids'),
     State('table-overview-data', 'derived_virtual_row_ids'),
     State('table-overview-data', 'page_current'),
     State('table-overview-data', 'page_size'),
     State('table-click-anchor', 'data')],
    prevent_initial_call=True
)


def table_site_ids(row_ids):
    """the session's site ids of table row ids (they come back from the browser as plain numbers)"""
    if not row_ids or sesh.data is None:
        return []
    wanted = {str(r) for r in row_ids}
    return [s for s in sesh.data['site_id'].unique() if str(s) in wanted]


@app.callback(
    m1.output, mod1.output, dbdt1.output, mod2.output, dbdt2.output, rhoa.output,
    Output('data-buffer', 'data', allow_duplicate=True),
    Output('table-selection-count', 'children'),
    Input('table-overview-data', 'selected_row_ids'),
    prevent_initial_call=True
)
def table_selection_changed(row_ids):
    # the ticked soundings are selected everywhere (map, sections, sounding plots), as a selection on the map;
    # an empty tick list clears the selection everywhere (e.g. after the Clear button)
    sites = table_site_ids(row_ids)
    count = f'{len(sites)} sounding(s) ticked' if sites else ''
    select_sites(sites)
    return (map_selection_patch(), mod1.render(), dbdt1.render(), section_selection_patch(mod2),
            section_selection_patch(dbdt2), rhoa.render(), buf.store(), count)


@app.callback(
    Output('table-disable-confirm', 'displayed'),
    Output('table-disable-confirm', 'message'),
    Input('table-disable-selected', 'n_clicks'),
    State('table-overview-data', 'selected_row_ids'),
    prevent_initial_call=True
)
def ask_disable_selected(_, row_ids):
    sites = table_site_ids(row_ids)
    if not sites:
        raise PreventUpdate
    shown = ', '.join(str(s) for s in sites[:15]) + (' ...' if len(sites) > 15 else '')
    return True, (f'Disable all gates of {len(sites)} sounding(s)?\n\n{shown}\n\n'
                  'They can be brought back with "Enable".')


@app.callback(
    m1.output, dbdt1.output, dbdt2.output, rhoa.output,
    Output('table-overview-refresh', 'data', allow_duplicate=True),
    Input('table-disable-confirm', 'submit_n_clicks'),
    Input('table-enable-selected', 'n_clicks'),
    State('table-overview-data', 'selected_row_ids'),
    prevent_initial_call=True
)
def set_selected_soundings(_disable, _enable, row_ids):
    # disable: every gate of the ticked soundings off; enable: their manual changes undone, so the gates are as the
    # automatic processing left them
    sites = table_site_ids(row_ids)
    if not sites:
        raise PreventUpdate
    value = False if ctx.triggered_id == 'table-disable-confirm' else pd.NA
    for df in {id(d): d for d in [sesh.data, dbdt1.dataframe, dbdt2.dataframe, rhoa.dataframe] if d is not None}.values():
        df.loc[df['site_id'].isin(sites), 'inuse_manual'] = value
        df['inuse_manual'] = df['inuse_manual'].astype('boolean')
        df['include'] = temframe.include_mask(df)
    m1.dataframe = sesh.overview.copy()   # gates_used: soundings without gates turn grey
    return m1.render(), dbdt1.render(), dbdt2.render(), rhoa.render(), uuid.uuid4().hex


@app.callback(
    Output("inv-log-poll", "n_intervals"),
    Input("invert_all_button", "n_clicks"),
    Input("invert_default_button", "n_clicks"),
    prevent_initial_call=True,
)
def reset_polling(*_):
    return 0


def section_axis_options():
    """x-axis options of the sections: the session's lines, then site id and time"""
    options = ['site_id', 'daytime']
    if sesh.lines is not None and len(sesh.lines):
        options = [f'line {line_id:0.0f}' for line_id in sesh.lines['line'].unique()] + options
    return options


def reset_panels():
    """forget what the panels show of the previous data / session: lines, selection, models, inversion results"""
    m1.lines = sesh.lines.copy() if sesh.lines is not None else None
    m1.settings.view = None   # centre the map on the new data
    m1.drawing = False
    for panel in [m1, mod1, mod2, dbdt2]:
        panel.highlighted = None
    if mod2.settings.x_axis.startswith('_line'):
        mod2.settings.x_axis = 'site_id'
    if dbdt2.settings.x_axis.startswith('_line'):
        dbdt2.settings.x_axis = 'site_id'
    mod2.mean_res_interval = None
    buf.reset()
    for panel in (Simple_inv, Multi_inv):
        panel.show_starting_model()
    Sing_inv.curves = None
    m1.grid = None


section_axis_outputs = [
    Output('model_section_axis', 'options', allow_duplicate=True),
    Output({'type': 'settings-model_section', 'key': 'x_axis'}, 'options', allow_duplicate=True),
    Output('model_section_axis', 'value', allow_duplicate=True),
]


@app.callback(
    [Output('output-data-upload', 'children'),

     m1.output, dbdt1.output, dbdt2.output, rhoa.output,
     Simple_inv.output, Multi_inv.output, Sing_inv.output,

     Output('output-data-summary', 'children', allow_duplicate=True),
     Output('upload-toast', 'is_open'),
     Output('upload-toast', 'children'),
     Output('process_layout', 'disabled', allow_duplicate=True),
     Output('invert_layout', 'disabled', allow_duplicate=True),
     Output('review_layout', 'disabled', allow_duplicate=True),
     Output('interpret_layout', 'disabled', allow_duplicate=True),
     *section_axis_outputs,
    ],
    Input('upload-data', 'contents'),
    State('upload-data', 'filename'),
    State('upload-append', 'value'),
     running=[
         (Output("upload-data", "disabled"), True, False),
         (Output("data-loading-overlay", "style"), {
             'position': 'absolute', 'inset': 0, 'zIndex': 2000, 'display': 'flex',
             'alignItems': 'center', 'justifyContent': 'center', 'flexDirection': 'column',
             'backgroundColor': 'rgba(255, 255, 255, 0.45)',
         }, {
             'position': 'absolute', 'inset': 0, 'zIndex': 2000, 'display': 'none',
             'alignItems': 'center', 'justifyContent': 'center', 'flexDirection': 'column',
             'backgroundColor': 'rgba(255, 255, 255, 0.45)',
         }),
     ],
    prevent_initial_call=True
)
def upload_file(contents, filenames, append):
    global sesh
    import base64, io, zipfile, tem2go
    if not contents:
        raise PreventUpdate
    n_outputs = 15 + len(section_axis_outputs)
    filenames = filenames or [''] * len(contents)
    # TEM2Go: .xyz/.gex files, dropped as they are or inside zips; everything else zipped USF data
    tem2go_files, zips = {}, []
    for name, c in zip(filenames, contents):
        name = name or ''
        raw = base64.b64decode(c.split(',')[-1])
        if name.lower().endswith(('.xyz', '.gex')):
            tem2go_files[name] = raw.decode('utf-8', errors='replace')
        elif name.lower().endswith('.zip') or 'zip' in c[:60]:
            with zipfile.ZipFile(io.BytesIO(raw)) as z:
                members = [m for m in z.namelist() if m.lower().endswith(('.xyz', '.gex'))]
                if members and not any(m.lower().endswith('.usf') for m in z.namelist()):
                    tem2go_files.update({m: z.read(m).decode('utf-8', errors='replace') for m in members})
                else:
                    zips.append((name, c))
    if not zips and not tem2go_files:
        print('data upload failed: no data file in', filenames)
        return [html.Div("Upload failed: drop .zip files of USF data, or TEM2Go .xyz + .gex files.")] + [no_update] * (n_outputs - 1)

    # each dropped zip is read on its own (one per day, loop size...) and they are merged into one survey; without
    # 'add to the loaded data' this starts a new project, so nothing of the previous data (lines, models) is kept
    if not append or sesh.data is None:
        # boreholes loaded before any data belong to this project; with earlier data, they belonged to that one
        keep = getattr(sesh, 'boreholes', None) if sesh.data is None else None
        sesh = session.Session(save_dir=sesh.save_dir, boreholes=keep)
    failed = []
    for name, content in zips:
        try:
            sesh.merge_upload(*temframe.from_zip_content(content))
        except Exception as e:
            print(f'could not read {name}: {e}')
            failed.append(name)
    if tem2go_files:
        try:
            sesh.merge_upload(*tem2go.from_files(tem2go_files))   # tem2go.DEFAULTS processing
            zips.append(('TEM2Go', None))
        except Exception as e:
            print(f'could not read the TEM2Go files: {e}')
            failed.append(f'TEM2Go files ({e})')
    if sesh.data is None:
        return [html.Div(f"Upload failed: no low + high moment soundings found in {', '.join(failed)}.")] + [no_update] * (n_outputs - 1)

    reset_panels()
    sesh.data['include'] = temframe.include_mask(sesh.data)
    m1.dataframe    = sesh.overview.copy()
    mod1.dataframe  = None
    mod2.dataframe  = None
    dbdt2.dataframe = sesh.data.copy()          # keep full section view
    show_sites(buf.window())
    for panel in (Simple_inv, Multi_inv, Sing_inv):
        panel.dataframe = sesh.data.copy()

    n_sites = int(sesh.data.loc[sesh.data['site_id'] != -1, 'site_id'].nunique())
    instruments = [i for i in sesh.instruments if i is not None]
    toast_msg = f"Uploaded {n_sites} sites" + (f" from {len(instruments)} instruments ({'; '.join(instruments)})" if len(instruments) > 1 else '') + '.'
    upload_msg = f"{len(zips) - len(failed)} file(s) loaded: {n_sites} sites."
    if len(instruments) > 1:
        upload_msg += f" Instruments: {'; '.join(instruments)}."
    if failed:
        upload_msg += f" Not readable: {', '.join(failed)}."
    if sesh.save_dir is None:
        upload_msg += " No working directory selected. You can still explore data; choose Save to set one."
    options = section_axis_options()

    return (html.Div(upload_msg), m1.render(), dbdt1.render(), dbdt2.render(), rhoa.render(), Simple_inv.render(),
            Multi_inv.render(), Sing_inv.render(), 'data uploaded', True, toast_msg, False, False, True, True,
            options, options, 'site_id')


# @app.callback(
#     Output('map', 'figure', allow_duplicate=True),
#     Input('flex-layout', 'model'),
#     prevent_initial_call=True

# )
# def print_flex_layout_model(model):
#     print(f"Flex layout model: {model}")
#     return m1.render()
@app.callback(
    Output({'type': f'settings-{dbdt2.id}', 'key': 'x_axis'}, 'value'),
    Input({'type': f'settings-{mod2.id}', 'key': 'x_axis'}, 'value'),
    prevent_initial_call=True
)
def sync_x_axis(x_axis):
    return x_axis

@app.callback(
    Output({'type': f'settings-{dbdt2.id}', 'key': 'radius'}, 'value'),
    Input({'type': f'settings-{mod2.id}', 'key': 'radius'}, 'value'),
    prevent_initial_call=True
)
def sync_radius(radius):
    return radius

@app.callback(
    m1.output,
    Input({'type': f'settings-{mod2.id}', 'key': 'vmin'}, 'value'),
    Input({'type': f'settings-{mod2.id}', 'key': 'vmax'}, 'value'),
    Input({'type': f'settings-{mod2.id}', 'key': 'quantity'}, 'value'),
    Input({'type': f'settings-{mod2.id}', 'key': 'reverse_colorscale'}, 'value'),
    prevent_initial_call=True
)
def sync_mean_res_range(vmin, vmax, quantity, reverse):
    # the mean-res map uses the model section's colours (m1.res_panel); set them here too, as this may run before mod2's own settings callback
    if m1.settings.plot_by != 'mean-res' or vmin in (None, '') or vmax in (None, ''):
        raise PreventUpdate
    mod2.settings.vmin, mod2.settings.vmax = float(vmin), float(vmax)
    mod2.settings.quantity = quantity
    mod2.settings.reverse_colorscale = reverse is True or reverse == 'true'
    return m1.render()


# the quantity the section's colour min/max boxes are currently expressed in (Ω·m or mS/m)
_LIMITS_QUANTITY = {'quantity': getattr(mod2.settings, 'quantity', 'resistivity')}


@app.callback(
    Output({'type': f'settings-{mod2.id}', 'key': 'vmin'}, 'value'),
    Output({'type': f'settings-{mod2.id}', 'key': 'vmax'}, 'value'),
    Input({'type': f'settings-{mod2.id}', 'key': 'quantity'}, 'value'),
    State({'type': f'settings-{mod2.id}', 'key': 'vmin'}, 'value'),
    State({'type': f'settings-{mod2.id}', 'key': 'vmax'}, 'value'),
    prevent_initial_call=True
)
def convert_colour_limits(quantity, vmin, vmax):
    # colour min/max are in the units shown: switching resistivity <-> conductivity converts them (1000 / value, min and
    # max swapped), so the colours stay where they were and the boxes always mean what the colour bar shows
    from model import convert_limits
    previous = _LIMITS_QUANTITY['quantity']
    if quantity not in ('resistivity', 'conductivity') or quantity == previous:
        raise PreventUpdate
    _LIMITS_QUANTITY['quantity'] = quantity
    try:
        if float(vmin) <= 0 or float(vmax) <= 0:
            raise ValueError
        new_min, new_max = convert_limits(vmin, vmax)
    except (TypeError, ValueError):
        raise PreventUpdate
    # set them here too: the section, map and 3D callbacks may already have run with the old numbers
    mod2.settings.vmin, mod2.settings.vmax = new_min, new_max
    return new_min, new_max



@app.callback(
    [
        Output('flex-layout', 'model'),
        Output('upload_layout', 'color'),
        Output('process_layout', 'color'),
        Output('invert_layout', 'color'),
        Output('review_layout', 'color'),
        Output('interpret_layout', 'color'),
    ],
    [
        State('flex-layout', 'model'),
        Input("upload_layout", 'n_clicks'),
        Input("process_layout", 'n_clicks'),
        Input("invert_layout", 'n_clicks'),
        Input("review_layout", 'n_clicks'),
        Input("interpret_layout", 'n_clicks'),
    ],
    prevent_initial_call=True
)
def update_layout(model,
                  load_clicks, process_clicks,
                  invert_clicks, review_clicks, interpret_clicks):

    ctx = callback_context
    if not ctx.triggered:
        raise PreventUpdate

    button_id = ctx.triggered[0]['prop_id'].split('.')[0]
    is_interpret = (button_id == 'interpret_layout')
    mod2.zoom_to_buffer = not is_interpret

    colors = {
        "upload_layout":    'secondary',
        "process_layout":   'secondary',
        "invert_layout":    'secondary',
        "review_layout":    'secondary',
        "interpret_layout": 'secondary'
    }
    colors[button_id] = 'primary'

    if button_id == "upload_layout":
        return layouts.upload, *colors.values()

    elif button_id == "process_layout":
        return layouts.data, *colors.values()

    elif button_id == "invert_layout":
        return layouts.invert, *colors.values()

    elif button_id == "review_layout":
        return layouts.review, *colors.values()

    elif button_id == "interpret_layout":
        # the legend follows the map settings (it was forced on here)
        m1.settings.dragmode='pan'
        return layouts.interpret, *colors.values()


layout_output_list = [
        m1.output, dbdt1.output, dbdt2.output, rhoa.output, Multi_inv.output, Sing_inv.output, mod2.output,
        
        Output('flex-layout',    'model', allow_duplicate=True),

        Output('upload_layout',  'color',  allow_duplicate=True),
        Output('process_layout', 'color', allow_duplicate=True),
        Output('invert_layout',  'color', allow_duplicate=True),
        Output('review_layout',  'color', allow_duplicate=True), #Output('review_layout', 'disabled', allow_duplicate=True)
        Output('interpret_layout',  'color', allow_duplicate=True),
        
        Output('upload_layout',  'disabled',  allow_duplicate=True),
        Output('process_layout', 'disabled', allow_duplicate=True),
        Output('invert_layout',  'disabled', allow_duplicate=True),
        Output('review_layout',  'disabled', allow_duplicate=True), #Output
        Output('interpret_layout',  'disabled', allow_duplicate=True),
        Output("current-working-directory", "children", allow_duplicate=True),

        Output('use-borehole', 'value', allow_duplicate=True),
        Output('use-borehole', 'label', allow_duplicate=True),
        Output('borehole-options-container', 'style', allow_duplicate=True),

        Simple_inv.output,
        *section_axis_outputs,

        Output('url', 'hash', allow_duplicate=True),
]

CWD_OUTPUT = 18  # index of current-working-directory in layout_output_list
assert layout_output_list[CWD_OUTPUT].component_id == 'current-working-directory'

def no_update_factory(n):
    return [no_update for _ in range(n)]

@app.callback(
    layout_output_list,     
    Input('url', 'hash'),
    State('flex-layout', 'model'),
    prevent_initial_call=True,
    
)
def handle_url_hash(url_hash, model):
    global sesh
    res = no_update_factory(len(layout_output_list))
    res[-1] = ''
    layout=model
    print(f'url hash: {url_hash}')
    if url_hash.startswith('#open_session'):
        root = Tk()
        root.withdraw()  # Hide the root window
        root.attributes('-topmost', True)
        root.lift()
        root.focus_force()
        root.update()
        folder_path = filedialog.askdirectory(title="Select Working Directory", parent=root)
        url_hash = '#load='+folder_path+'/'
    
    if url_hash.startswith('#change_working'):
        root = Tk()
        root.withdraw()  # Hide the root window
        root.attributes('-topmost', True)
        root.lift()
        root.focus_force()
        root.update()
        folder_path = filedialog.askdirectory(title="Select Working Directory", parent=root)
        print(folder_path)
        root.destroy()  # Destroy the root window after selection
        if folder_path:
            sesh.save_dir = folder_path + '/' if not folder_path.endswith('/') else folder_path
            print(f'Working directory changed to: {sesh.save_dir}')
            res[CWD_OUTPUT] = sesh.save_dir

    if url_hash.startswith('#load'):
        folder = url_hash.split('=')[1].replace('%20', ' ').replace('%22', '')
        print(f'loading session from folder: {folder}')
        if not os.path.exists(os.path.join(folder, 'session.json')) \
                and any(f.lower().endswith('.usf') for _r, _d, fs in os.walk(folder) for f in fs):
            # not a saved session but a plain folder of USF files (the unzipped data): load it as new data,
            # keeping the current working directory, as a dropped .zip does
            sesh = session.Session(save_dir=sesh.save_dir)
            sesh.merge_upload(*temframe.from_usf_folder(folder))
        else:
            sesh = session.Session.from_folder(folder)
        res[CWD_OUTPUT] = sesh.save_dir

        # drop what the panels still hold from the previous session; the session's own lines go to the map and,
        # as x-axis options, to the sections (they were drawn but could not be picked until a new line was drawn)
        reset_panels()
        mod1.dataframe = mod2.dataframe = mod3d.dataframe = None
        options = section_axis_options()
        res[-4], res[-3], res[-2] = options, options, 'site_id'
        # the session's boreholes: borehole option ticked (19: use-borehole value, 21: its container)
        res[19] = getattr(sesh, 'boreholes', None) is not None
        res[21] = {'display': 'block'}

        if sesh.data is not None:
            m1.dataframe    = sesh.overview.copy()
            dbdt2.dataframe = sesh.data.copy()          # keep full section view
            show_sites(buf.window())

            for panel in (Simple_inv, Multi_inv, Sing_inv):
                panel.dataframe = sesh.data.copy()
            res[0] = m1.render()
            res[1] = dbdt1.render()
            res[2] = dbdt2.render()
            res[3] = rhoa.render()
            res[4] = Multi_inv.render()
            res[5] = Sing_inv.render()
            res[-5] = Simple_inv.render()

        if sesh.models is not None:
            mod2.dataframe  = sesh.models.copy()
            show_sites(buf.window())
            res[6] = mod2.render()

            res[8]   = 'secondary'
            res[9]   = 'secondary'
            res[10]   = 'secondary'
            res[11]   = 'success'
            res[12]  = 'secondary'
            res[13]  = False
            res[14]  = False
            res[15]  = False
            res[16]  = False
            res[17]  = False
        else:

            res[8]   = 'success'
            res[9]   = 'secondary'
            res[10]   = 'secondary'
            res[11]   = 'secondary'
            res[12]   = 'secondary'

            res[13]  = False
            res[14]  = False
            res[15]  = False
            res[16]  = True
            res[17]  = True
            
    res[-1] = ''
    return res

if __name__ == "__main__":
    keep_running = os.environ.get('ANEMONE_KEEP_RUNNING', '0') == '1'
    if not keep_running:
        import lifecycle
        lifecycle.install(app.server)   # stop when the browser window is closed
    port = int(os.environ.get('ANEMONE_PORT', 8050))
    if not keep_running and os.environ.get('WERKZEUG_RUN_MAIN', 'true') == 'true':
        # open the app in the default browser once the server is up, so clicking the installed
        # exe just works (WERKZEUG_RUN_MAIN guard: open once even with the dev reloader on)
        import threading, time, urllib.request, webbrowser
        def _open_browser():
            url = f'http://127.0.0.1:{port}/'
            for _ in range(240):
                try:
                    urllib.request.urlopen(url, timeout=1)
                    break
                except Exception:
                    time.sleep(0.5)
            webbrowser.open(url)
        threading.Thread(target=_open_browser, daemon=True, name='anemone-open-browser').start()
    try:
        # Debug mode (Dash's in-browser error display / dev tools menu) is off for the public build; developers can
        # turn it on with ANEMONE_DEBUG=1. The code reloader is opt-in too (ANEMONE_RELOAD=1): it starts a second
        # Python process that imports torch again, and without the watchdog package it polls every imported file
        # (thousands, with torch and plotly) about once a second, which made starting the app slow.
        debug = os.environ.get('ANEMONE_DEBUG', '0') == '1'
        reload = debug and os.environ.get('ANEMONE_RELOAD', '0') == '1'
        app.run(port=port, debug=debug, use_reloader=reload, dev_tools_hot_reload=reload)
    except Exception as e:
        print(f"Error running app: {e}")
    finally:
        print('Sea Anemone stopped.')