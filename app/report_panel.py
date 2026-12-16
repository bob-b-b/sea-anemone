"""
Interpret tab's 'Report' tab, with two subtabs:

  'Generate report' (basic): one click builds a report with, per drawn line, a satellite map figure (line, TEM
  sites, distance labels) and the resistivity profile underneath it, then mean-resistivity elevation maps.
  Styled as in the PDF reports (Aarhus University logo in the header).

  'Advanced report': report settings on the left, a figure-by-figure preview on the right, and the button that
  writes the full QC report (.docx). Preview and report are built by report.build_report_items with the same
  settings, so the preview is what the report will contain.

One figure is previewed at a time (a report can have dozens of maps, and a browser allows only ~16 live map
canvases); the built figures are kept here and only the one picked is sent. 3D figures are previewed as the
PNG the report will contain (a live 3D scene in the scaled-down frame showed up empty).
"""
import base64
import os

from basepanel import *
from dash import ctx, no_update
import plotly.graph_objects as go
import plotly.io as pio

import report

PREVIEW_SCALE = 0.6
LABEL = {'fontWeight': 'bold', 'marginTop': '14px', 'marginBottom': '4px'}
HELP = {'fontSize': '12px', 'color': '#6c757d'}
SECTION_LABELS = dict(report.REPORT_SECTIONS)
HIDDEN = {'display': 'none'}

# read from the controls at click time (a store updated by its own callback lagged behind typing)
REPORT_SETTING_STATES = [
    State('report-section-order', 'data'),
    State('report-markersize', 'value'),
    State('report-zoom-offset', 'value'),
]


def report_settings(order, markersize, zoom_offset):
    return {'sections': [e['key'] for e in (order or []) if e['on']], 'markersize': markersize, 'zoom_offset': zoom_offset}


def pick_export_dir(title='Select export folder'):
    """pop up a native directory picker (tkinter, as the app does for the working directory); None if cancelled"""
    from tkinter import filedialog, Tk
    root = Tk()
    root.withdraw()
    root.attributes('-topmost', True)
    root.lift()
    root.focus_force()
    root.update()
    path = filedialog.askdirectory(title=title, parent=root)
    root.destroy()
    if not path:
        return None
    return path + '/' if not path.endswith('/') else path


def _is_3d(fig):
    return any(trace.type in ('mesh3d', 'scatter3d', 'surface') for trace in fig.data)


def _section_rows(order):
    rows = []
    for i, entry in enumerate(order):
        key = entry['key']
        rows.append(html.Div([
            dbc.Checkbox(id={'type': 'report-section-on', 'key': key}, value=entry['on']),
            html.Span(f'{i + 1}. {SECTION_LABELS.get(key, key)}', style={'flex': '1', 'color': None if entry['on'] else '#adb5bd'}),
            dbc.Button('▲', id={'type': 'report-section-up', 'key': key}, size='sm', color='secondary', outline=True, disabled=i == 0),
            dbc.Button('▼', id={'type': 'report-section-down', 'key': key}, size='sm', color='secondary', outline=True,
                       disabled=i == len(order) - 1),
        ], style={'display': 'flex', 'alignItems': 'center', 'gap': '6px', 'marginBottom': '4px'}))
    return rows


class ReportPanel(Panel):
    def __init__(self):
        super().__init__(id='report_panel', childname='children')
        self._preview_items = []
        self._basic_preview_items = []

    def render(self):
        return None

    def initialize(self):
        defaults = report.REPORT_DEFAULTS
        order = [{'key': key, 'on': key in defaults['sections']} for key, _ in report.REPORT_SECTIONS]

        # ---- basic 'Generate report' subtab ----
        basic_tab = html.Div([
            dcc.Download(id='report-download'),
            dcc.Interval(id='report-progress-poll', interval=1000, disabled=True),
            html.Div([
                html.H5('Generate report'),
                html.Div('One click builds a report with, for each drawn line, a map of the line and TEM sites '
                         'followed by its resistivity profile, then mean-resistivity elevation maps — plus GIS '
                         'files (shapefiles, GeoPackage, KMZ), the site table as Excel and the data/model in the '
                         'GS (GSPy) standard, all in the report folder.',
                         style={'fontSize': '13px', 'color': '#555', 'marginBottom': '12px'}),
                dbc.Button('📄 Generate report', id='basic-report-generate-button', color='primary', style={'width': '100%'}),
                html.Div(id='basic-report-status', style={'marginTop': '8px', 'fontSize': '13px', 'whiteSpace': 'pre-line'}),
                html.Div(style={'height': '14px'}),
                dbc.Button('Refresh preview', id='basic-report-preview-button', color='secondary', style={'width': '100%'}),
                html.Div(id='basic-report-preview-status', style={'marginTop': '6px', 'fontSize': '13px', 'marginBottom': '8px'}),
                html.Div([
                    dbc.Button('◀', id='basic-report-preview-prev', color='secondary', outline=True),
                    dbc.Select(id='basic-report-preview-select', options=[], value=None, style={'flex': '1'}),
                    dbc.Button('▶', id='basic-report-preview-next', color='secondary', outline=True),
                ], style={'display': 'flex', 'gap': '8px', 'alignItems': 'center', 'marginBottom': '10px'}),
                dcc.Loading([
                    html.Div(html.Div(dcc.Graph(id='basic-report-preview-graph', figure=go.Figure(),
                                                config={'staticPlot': True}, responsive=False),
                                      id='basic-report-preview-inner', style={'transformOrigin': 'top left'}),
                             id='basic-report-preview-outer', style={'overflow': 'hidden'}),
                    html.Img(id='basic-report-preview-image', style=HIDDEN),
                ]),
                html.Div(id='basic-report-preview-caption', style={'fontStyle': 'italic', 'fontSize': '13px', 'marginTop': '6px'}),
            ], style={'padding': '12px', 'maxWidth': '900px'}),
        ], style={'overflow': 'auto', 'height': '100%'})

        # ---- advanced report subtab (the previous full report UI) ----
        settings_col = html.Div([
            dcc.Store(id='report-section-order', data=order),
            html.H5('Report settings'),
            html.Div('Report contents', style=LABEL),
            html.Div('Tick to include, use ▲/▼ to change the order.', style=HELP),
            html.Div(_section_rows(order), id='report-sections-list', style={'marginTop': '6px'}),
            html.Div('Point size', style=LABEL),
            dbc.Input(id='report-markersize', type='number', step='any', value=defaults['markersize']),
            html.Div('Size of the site markers on the report maps (1-60).', style=HELP),
            html.Div('Map zoom', style=LABEL),
            dbc.Input(id='report-zoom-offset', type='number', step='any', value=defaults['zoom_offset']),
            html.Div('0 fits the maps to the data; positive values zoom in, negative values zoom out '
                     '(each step doubles or halves the scale).', style=HELP),
            html.Div([
                dbc.Button('Refresh preview', id='report-preview-button', color='secondary', style={'width': '100%'}),
                html.Div(style={'height': '8px'}),
                dbc.Button('📄 Generate report', id='report-generate-button', color='primary', style={'width': '100%'}),
                html.Div(id='report-generate-status', style={'marginTop': '8px', 'fontSize': '13px', 'whiteSpace': 'pre-line'}),
            ], style={'marginTop': '20px'}),
        ], style={'width': '300px', 'flexShrink': 0, 'padding': '12px', 'overflowY': 'auto', 'borderRight': '1px solid #ddd'})

        preview_col = html.Div([
            html.H5('Preview'),
            html.Div("Click 'Refresh preview' to build the report figures.", id='report-preview-status', style={'marginBottom': '8px'}),
            html.Div([
                dbc.Button('◀', id='report-preview-prev', color='secondary', outline=True),
                dbc.Select(id='report-preview-select', options=[], value=None, style={'flex': '1'}),
                dbc.Button('▶', id='report-preview-next', color='secondary', outline=True),
            ], style={'display': 'flex', 'gap': '8px', 'alignItems': 'center', 'marginBottom': '10px'}),
            dcc.Loading([
                html.Div(html.Div(dcc.Graph(id='report-preview-graph', figure=go.Figure(), config={'staticPlot': True}, responsive=False),
                                  id='report-preview-inner', style={'transformOrigin': 'top left'}),
                         id='report-preview-outer', style={'overflow': 'hidden'}),
                html.Img(id='report-preview-image', style=HIDDEN),
            ]),
            html.Div(id='report-preview-caption', style={'fontStyle': 'italic', 'fontSize': '13px', 'marginTop': '6px'}),
        ], style={'flex': '1', 'padding': '12px', 'overflow': 'auto', 'minWidth': 0})
        advanced_tab = html.Div([settings_col, preview_col],
                                style={'display': 'flex', 'height': '100%', 'minHeight': 0})

        return html.Div([
            dcc.Tabs(id='report-subtabs', value='basic', children=[
                dcc.Tab(label='Generate report', value='basic', children=basic_tab),
                dcc.Tab(label='Advanced report', value='advanced', children=advanced_tab),
            ], style={'height': '100%'}),
        ], id=self.id, style={'height': '100%', 'minHeight': 0})

    def add_callbacks(self, app):

        @app.callback(
            Output('report-section-order', 'data'),
            Input({'type': 'report-section-up', 'key': ALL}, 'n_clicks'),
            Input({'type': 'report-section-down', 'key': ALL}, 'n_clicks'),
            Input({'type': 'report-section-on', 'key': ALL}, 'value'),
            State('report-section-order', 'data'),
            prevent_initial_call=True,
        )
        def update_section_order(_up, _down, _on, order):
            trigger = ctx.triggered_id
            if not trigger or not ctx.triggered:
                raise PreventUpdate
            value = ctx.triggered[0]['value']
            keys = [e['key'] for e in order]
            if trigger['key'] not in keys:
                raise PreventUpdate
            i = keys.index(trigger['key'])
            order = [dict(e) for e in order]
            if trigger['type'] == 'report-section-on':
                if value is None or bool(value) == order[i]['on']:   # also fires when the rows are redrawn
                    raise PreventUpdate
                order[i]['on'] = bool(value)
            else:
                j = i - 1 if trigger['type'] == 'report-section-up' else i + 1
                if not value or not 0 <= j < len(order):
                    raise PreventUpdate
                order[i], order[j] = order[j], order[i]
            return order

        @app.callback(
            Output('report-sections-list', 'children'),
            Input('report-section-order', 'data'),
            prevent_initial_call=True,
        )
        def redraw_section_rows(order):
            return _section_rows(order)

        @app.callback(
            Output('report-preview-select', 'options'),
            Output('report-preview-select', 'value'),
            Output('report-preview-status', 'children'),
            Input('report-preview-button', 'n_clicks'),
            *REPORT_SETTING_STATES,
            State('model-3d-camera', 'data'),
            running=[(Output('report-preview-button', 'disabled'), True, False)],
            prevent_initial_call=True,
        )
        def refresh_preview(_, order, markersize, zoom_offset, camera):
            from __main__ import sesh
            if sesh.data is None:
                self._preview_items = []
                return [], None, 'No data loaded yet.'
            try:
                items = report.build_report_items(report_settings(order, markersize, zoom_offset), camera=camera)
            except Exception as e:
                print(f'Report preview failed: {e}')
                self._preview_items = []
                return [], None, f'Preview failed: {e}'
            self._preview_items = [item for item in items if item['kind'] == 'figure']
            if not self._preview_items:
                return [], None, next((it['text'] for it in items if it['kind'] == 'paragraph'), 'Nothing to show.')
            options, chapter, n = [], '', 0
            for item in items:     # caption prefixed with its chapter, so the list reads as the report's outline
                if item['kind'] == 'heading' and item['level'] == 1:
                    chapter = item['text']
                elif item['kind'] == 'figure':
                    options.append({'label': f"{chapter} — {item['caption']}", 'value': str(n)})
                    n += 1
            return options, '0', f'{n} figure(s) in the report.'

        @app.callback(
            Output('report-preview-select', 'value', allow_duplicate=True),
            Input('report-preview-prev', 'n_clicks'),
            Input('report-preview-next', 'n_clicks'),
            State('report-preview-select', 'value'),
            prevent_initial_call=True,
        )
        def step_preview(_prev, _next, value):
            if not self._preview_items or value is None:
                raise PreventUpdate
            step = -1 if ctx.triggered_id == 'report-preview-prev' else 1
            return str((int(value) + step) % len(self._preview_items))

        @app.callback(
            Output('report-preview-graph', 'figure'),
            Output('report-preview-graph', 'style'),
            Output('report-preview-inner', 'style'),
            Output('report-preview-outer', 'style'),
            Output('report-preview-image', 'src'),
            Output('report-preview-image', 'style'),
            Output('report-preview-caption', 'children'),
            Input('report-preview-select', 'value'),
            prevent_initial_call=True,
        )
        def show_preview_figure(value):
            if value is None or not self._preview_items:
                return go.Figure(), no_update, no_update, HIDDEN, None, HIDDEN, ''
            item = self._preview_items[int(value) % len(self._preview_items)]
            width, height = item['width_px'], item['height_px']
            shown = {'width': f'{width * PREVIEW_SCALE:.0f}px', 'height': f'{height * PREVIEW_SCALE:.0f}px'}
            if _is_3d(item['fig']):
                if 'png' not in item:
                    png = pio.to_image(item['fig'], format='png', width=width, height=height)
                    item['png'] = 'data:image/png;base64,' + base64.b64encode(png).decode()
                return go.Figure(), no_update, no_update, HIDDEN, item['png'], {**shown, 'border': '1px solid #ddd'}, item['caption']
            fig = go.Figure(item['fig'])
            fig.update_layout(width=width, height=height, autosize=False)
            return (fig, {'width': f'{width}px', 'height': f'{height}px'},
                    {'transformOrigin': 'top left', 'transform': f'scale({PREVIEW_SCALE})', 'width': f'{width}px', 'height': f'{height}px'},
                    {'overflow': 'hidden', 'border': '1px solid #ddd', **shown}, None, HIDDEN, item['caption'])

        @app.callback(
            Output('report-generate-status', 'children'),
            Output('report-download', 'data'),
            Input('report-generate-button', 'n_clicks'),
            *REPORT_SETTING_STATES,
            State('model-3d-camera', 'data'),
            running=[(Output('report-generate-button', 'disabled'), True, False),
                     (Output('report-preview-button', 'disabled'), True, False),
                     (Output('report-progress-poll', 'disabled'), False, True),
                     # the whole app is covered (nothing can be clicked) until the report is written
                     (Output('report-busy-overlay', 'style'), BUSY_SHOWN, BUSY_HIDDEN)],
            prevent_initial_call=True,
        )
        def generate(_, order, markersize, zoom_offset, camera):
            from __main__ import sesh
            from exports import session_name
            if sesh.data is None:
                return 'No data loaded yet.', no_update
            # into the working directory; without one, ask where to put it
            folder = sesh.save_dir
            if not folder:
                folder = pick_export_dir('Select folder for the QC report')
                if not folder:
                    return 'Report cancelled (no folder selected).', no_update
            path = os.path.join(folder, 'QC_report.docx')
            try:
                dropped = report.generate_report(path, report_settings(order, markersize, zoom_offset), camera=camera)
            except Exception as e:
                print(f'Report generation failed: {e}')
                return f'Report generation failed: {e}', no_update
            note = (f'\n{dropped} map(s) without the satellite background (it could not be downloaded).' if dropped else '')
            return f'Report saved to {path}{note}', no_update

        @app.callback(
            Output('report-generate-status', 'children', allow_duplicate=True),
            Output('basic-report-status', 'children', allow_duplicate=True),
            Output('report-busy-label', 'children'),
            Input('report-progress-poll', 'n_intervals'),
            prevent_initial_call=True,
        )
        def show_progress(_):
            p = report.REPORT_PROGRESS
            if p['done'] is not False:
                raise PreventUpdate
            return p['label'], p['label'], p['label']

        # ---- basic report callbacks ----

        @app.callback(
            Output('basic-report-preview-select', 'options'),
            Output('basic-report-preview-select', 'value'),
            Output('basic-report-preview-status', 'children'),
            Input('basic-report-preview-button', 'n_clicks'),
            prevent_initial_call=True,
        )
        def refresh_basic_preview(_):
            from __main__ import sesh
            if sesh.data is None:
                self._basic_preview_items = []
                return [], None, 'No data loaded yet.'
            try:
                items = report.build_basic_report_items()
            except Exception as e:
                print(f'Basic report preview failed: {e}')
                self._basic_preview_items = []
                return [], None, f'Preview failed: {e}'
            self._basic_preview_items = [item for item in items if item['kind'] == 'figure']
            if not self._basic_preview_items:
                return [], None, next((it['text'] for it in items if it['kind'] == 'paragraph'), 'Nothing to show.')
            options, chapter, n = [], '', 0
            for item in items:
                if item['kind'] == 'heading' and item['level'] == 1:
                    chapter = item['text']
                elif item['kind'] == 'figure':
                    options.append({'label': f"{chapter} — {item['caption']}", 'value': str(n)})
                    n += 1
            return options, '0', f'{n} figure(s) in the report.'

        @app.callback(
            Output('basic-report-preview-select', 'value', allow_duplicate=True),
            Input('basic-report-preview-prev', 'n_clicks'),
            Input('basic-report-preview-next', 'n_clicks'),
            State('basic-report-preview-select', 'value'),
            prevent_initial_call=True,
        )
        def step_basic_preview(_prev, _next, value):
            if not self._basic_preview_items or value is None:
                raise PreventUpdate
            step = -1 if ctx.triggered_id == 'basic-report-preview-prev' else 1
            return str((int(value) + step) % len(self._basic_preview_items))

        @app.callback(
            Output('basic-report-preview-graph', 'figure'),
            Output('basic-report-preview-graph', 'style'),
            Output('basic-report-preview-inner', 'style'),
            Output('basic-report-preview-outer', 'style'),
            Output('basic-report-preview-image', 'src'),
            Output('basic-report-preview-image', 'style'),
            Output('basic-report-preview-caption', 'children'),
            Input('basic-report-preview-select', 'value'),
            prevent_initial_call=True,
        )
        def show_basic_preview_figure(value):
            if value is None or not self._basic_preview_items:
                return go.Figure(), no_update, no_update, HIDDEN, None, HIDDEN, ''
            item = self._basic_preview_items[int(value) % len(self._basic_preview_items)]
            width, height = item['width_px'], item['height_px']
            shown = {'width': f'{width * PREVIEW_SCALE:.0f}px', 'height': f'{height * PREVIEW_SCALE:.0f}px'}
            fig = go.Figure(item['fig'])
            fig.update_layout(width=width, height=height, autosize=False)
            return (fig, {'width': f'{width}px', 'height': f'{height}px'},
                    {'transformOrigin': 'top left', 'transform': f'scale({PREVIEW_SCALE})', 'width': f'{width}px', 'height': f'{height}px'},
                    {'overflow': 'hidden', 'border': '1px solid #ddd', **shown}, None, HIDDEN, item['caption'])

        @app.callback(
            Output('basic-report-status', 'children', allow_duplicate=True),
            Output('report-download', 'data', allow_duplicate=True),
            Input('basic-report-generate-button', 'n_clicks'),
            State('report-markersize', 'value'),
            State('report-zoom-offset', 'value'),
            running=[(Output('basic-report-generate-button', 'disabled'), True, False),
                     (Output('basic-report-preview-button', 'disabled'), True, False),
                     (Output('report-generate-button', 'disabled'), True, False),
                     (Output('report-preview-button', 'disabled'), True, False),
                     (Output('report-progress-poll', 'disabled'), False, True),
                     (Output('report-busy-overlay', 'style'), BUSY_SHOWN, BUSY_HIDDEN)],
            prevent_initial_call=True,
        )
        def generate_basic(_, markersize, zoom_offset):
            from __main__ import sesh
            if sesh.data is None:
                return 'No data loaded yet.', no_update
            # into the working directory; without one, ask where to put the export folder
            folder = sesh.save_dir
            if not folder:
                folder = pick_export_dir('Select folder for the survey report')
                if not folder:
                    return 'Report cancelled (no folder selected).', no_update
            path = os.path.join(folder, 'Survey_report.docx')
            try:
                settings = {'markersize': markersize, 'zoom_offset': zoom_offset}
                report_dir, dropped, extras = report.generate_basic_report(path, settings)
            except Exception as e:
                print(f'Basic report generation failed: {e}')
                return f'Report generation failed: {e}', no_update
            note = (f'\n{dropped} map(s) without the satellite background (it could not be downloaded).' if dropped else '')
            # the export is a folder with the .docx, the .pdf, a figures/ subfolder of individual PNGs,
            # a gis/ subfolder (shapefiles, .gpkg, .kmz) and the site table as Excel
            base = os.path.splitext(os.path.basename(path))[0]
            gis_n = len(extras.get('gis') or [])
            errs = extras.get('errors') or {}
            def item_line(label, ok, err):
                # written, or ran without error (may still be empty, e.g. no boreholes) -> no warning
                return f'  {label}' + ('' if (ok or not err) else f' — NOT written: {err}')
            msg = (f'Report folder: {report_dir}\n'
                   f'  Word:  {base}.docx\n'
                   f'  PDF:   {base}.pdf\n'
                   f'  figures/: individual PNGs\n'
                   + item_line(f'gis/: {gis_n} GIS file(s) (shapefiles, {base}.gpkg, .kmz)', bool(extras.get('gis')), errs.get('gis', '')) + '\n'
                   + item_line(f'{base}_sites.xlsx: site table', bool(extras.get('excel')), errs.get('excel', '')) + '\n'
                   + item_line(f'{base}.nc: data + models, GS (GSPy) standard', bool(extras.get('gspy')), errs.get('gspy', ''))
                   + note)
            return msg, no_update


def busy_overlay():
    """full-window cover shown while the report is generated (in the app layout, so it covers everything)"""
    return html.Div([
        html.Div([
            html.Div(className='spinner-border text-primary', role='status', style={'width': '3rem', 'height': '3rem'}),
            html.Div('Generating the report…', style={'marginTop': '14px', 'fontWeight': 600, 'fontSize': '18px'}),
            html.Div('Preparing figures...', id='report-busy-label', style={'marginTop': '6px', 'color': '#555'}),
            html.Div('This can take a minute or two; the app is locked until it is done.',
                     style={'marginTop': '10px', 'fontSize': '13px', 'color': '#777'}),
        ], style={'background': 'white', 'padding': '28px 40px', 'borderRadius': '10px', 'textAlign': 'center',
                  'boxShadow': '0 8px 30px rgba(0,0,0,0.3)'}),
    ], id='report-busy-overlay', style=BUSY_HIDDEN)


BUSY_HIDDEN = {'display': 'none'}
BUSY_SHOWN = {'position': 'fixed', 'inset': 0, 'zIndex': 10000, 'display': 'flex', 'alignItems': 'center',
              'justifyContent': 'center', 'background': 'rgba(0,0,0,0.35)', 'cursor': 'wait'}
