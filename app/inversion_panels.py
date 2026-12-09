from dataclasses import field
from basepanel import *
import temframe

from dash import ctx, no_update
import numpy as np
from nosj import nosj
import pandas as pd

import plotly.express as px
import plotly.graph_objects as go
from plotly.subplots import make_subplots
from anemone.inversion import LogResistivity

# constraint values behind the Loose/Medium/Tight buttons
VERTICAL_CONSTRAINTS = {"loose": 2.0, "medium": 0.8, "tight": 0.2}
HORIZONTAL_CONSTRAINTS = {"loose": 0.6, "medium": 0.3, "tight": 0.1}

COMMON_LAYOUT = dict(margin=dict(l=60, r=40, t=90, b=45))
OVERLAY_STYLE = {
    'position': 'absolute', 'inset': 0, 'zIndex': 2000, 'alignItems': 'center', 'justifyContent': 'center',
    'flexDirection': 'column', 'backgroundColor': 'rgba(255, 255, 255, 0.2)', 'pointerEvents': 'none',
}


def build_depth_from_loop(time, n_layers=31):
    """layer bottoms of the starting model: deeper for instruments with later gates (bigger loops)"""
    span = 1.3 if time < 0.005 else 1.8
    return np.cumsum(np.logspace(0, span, n_layers)).tolist()


def starting_model(rho, time):
    from torch import tensor
    depth = build_depth_from_loop(time)
    return LogResistivity.smooth(tensor(float(rho)).repeat(len(depth)), tensor(depth[:-1]))


def moment_split(df):
    """(low moment rows, high moment rows) of one site's data"""
    moment = temframe.moment_of(df)
    return df[moment == 0], df[moment == 1]


def representative_site(data):
    """the site whose median dB/dt is closest to the survey median; shown with the starting model"""
    medians = data.dropna(subset=['dbdt']).groupby('site_id')['dbdt'].median()
    return (medians - data['dbdt'].median()).abs().idxmin()


def add_starting_model_traces(fig, rho, line_color, lm_factor):
    """starting model (left) with its draggable resistivity line, and the response of a representative site to it
    (right)"""
    from __main__ import sesh
    depth = np.array(build_depth_from_loop(0.))
    fig.add_trace(go.Scatter(x=[rho] * len(depth), y=depth, mode='lines+markers', name='Starting model',
                             line=dict(color=line_color), marker=dict(color=line_color),
                             hovertemplate='ρ: %{x:.2f} Ω⋅m<br>depth: %{y:.2f} m<extra></extra>'), row=1, col=1)
    fig.add_shape(type='line', x0=rho, x1=rho, y0=depth.min(), y1=depth.max(), xref='x1', yref='y1',
                  line=dict(color=line_color, dash='dash'), editable=True)
    fig.update_xaxes(title_text='Resistivity [Ω⋅m]', type='log', range=[0, 2.7], showline=True, mirror=True, row=1, col=1)
    fig.update_yaxes(title_text='Depth [m]', range=[180, -0.5], showline=True, mirror=True, row=1, col=1)
    fig.update_xaxes(title_text='Time [s]', type='log', range=[-6, -2.1], showline=True, mirror=True, row=1, col=2)
    fig.update_yaxes(title_text='dB/dt [V / m²]', type='log', range=[-12, -5], showline=True, mirror=True, row=1, col=2)
    if sesh.data is None or sesh.data.empty:
        return fig

    df_site = sesh.data[sesh.data['site_id'] == representative_site(sesh.data)].dropna(subset=['dbdt'])
    instrument = df_site['instrument'].iloc[0] if 'instrument' in df_site.columns else None
    dmfwr = sesh.dmfwr_for(instrument)
    depth = build_depth_from_loop(df_site['time'].max())
    dbdt = np.asarray(dmfwr([rho] * len(depth), depth).exp())
    lm, hm = moment_split(df_site.sort_values('data_id'))
    for part, factor, color, name in ((lm, lm_factor, 'blue', 'LM'), (hm, 1., 'red', 'HM')):
        e = part['error'].values / 100
        fig.add_trace(go.Scatter(x=part['time'], y=part['dbdt'] * factor, mode='markers', name=f'Observed {name}',
                                 marker=dict(color='black', size=6),
                                 error_y=dict(type='data', array=part['dbdt'] * factor * e,
                                              arrayminus=part['dbdt'] * factor * e / (1 + e),
                                              visible=True, thickness=1, width=0)), row=1, col=2)
    fig.add_trace(go.Scatter(x=lm['time'], y=dbdt[:len(lm)] * lm_factor, mode='lines', line=dict(color='blue'),
                             name='LM model'), row=1, col=2)
    fig.add_trace(go.Scatter(x=hm['time'], y=dbdt[len(lm):len(lm) + len(hm)], mode='lines', line=dict(color='red'),
                             name='HM model'), row=1, col=2)
    vals = np.concatenate([np.abs(df_site['dbdt'].values), dbdt])
    vals = np.log10(vals[np.isfinite(vals) & (vals > 0)])
    if len(vals):
        fig.update_yaxes(range=[np.floor(vals.min()) - 1, np.ceil(vals.max()) + 1], row=1, col=2)
    log_t = np.log10(df_site['time'].values)
    fig.update_xaxes(range=[log_t.min() - 0.2, log_t.max() + 0.2], row=1, col=2)
    return fig


def run_inversion(vert, horz, rho, progress=None):
    """
    Spatially constrained inversion of all data, one instrument at a time (each with its own forward operator),
    with vertical/horizontal constraints vert/horz and a homogeneous starting model of resistivity rho. Stores the
    results on the session. progress(text) is told which instrument is running.
    """
    from __main__ import sesh
    instruments = sesh.instruments
    models, data = [], []
    for i, instrument in enumerate(instruments):
        df = sesh.instrument_data(instrument)
        if progress is not None:
            progress(None if len(instruments) == 1 else f'Inverting {instrument} ({i + 1}/{len(instruments)})')
        try:
            layers, df_data, _ = temframe.invert(df, sesh.dmfwr_for(instrument),
                                                  starting_model(rho, df['time'].max()), vc=vert, hc=horz)
        except temframe.NoDataError:
            df_data = df.copy()
            df_data['include'] = temframe.include_mask(df_data)
            layers = None
        models.append(layers)
        data.append(df_data)
    if progress is not None:
        progress(None)
    models = [m for m in models if m is not None]
    if not models:
        raise temframe.NoDataError('No site has enabled data to invert.')
    sesh.models = pd.concat(models, ignore_index=True)
    sesh.data = pd.concat(data, ignore_index=True).sort_values('data_id').reset_index(drop=True)
    sesh.update_site_table()


@nosj
class MultiInversionSettings(PanelSettings):
    line_color: str='#ff0000'
    lm_factor: float = 8


class MultiInversion(Panel):
    """'Advanced inversion' tab: spatially constrained inversion of all sites, with selectable constraints"""
    misfit = None   # None: show the starting model; a list: the inversion's misfit per iteration
    starting_rho = 10.
    progress_label = None
    default_title = "Spatially Constrained Inversion"
    button_id = 'invert_all_button'
    reset_id = 'reset_inv_model_button'
    timer_id = 'inv-timer'

    def __init__(self, dataframe, rho=10., id='multi_inv', **kwargs):
        self.starting_rho = rho
        self.title = self.default_title
        self.misfit = None
        self.iterations = []
        settings = MultiInversionSettings(id=id, **kwargs)
        super().__init__(id=id, settings=settings)
        self.dataframe = dataframe

    def render_init(self):
        fig = make_subplots(rows=1, cols=2, column_widths=[0.45, 0.55], subplot_titles=('Starting Model', 'Sounding curve'))
        add_starting_model_traces(fig, self.starting_rho, self.settings.line_color, self.settings.lm_factor)
        fig.update_layout(title=self.default_title, showlegend=False, uirevision=self.id,
                          modebar=dict(remove=['toImage', 'zoom']), **COMMON_LAYOUT)
        return fig

    def render(self):
        if not isinstance(self.misfit, list):
            return self.render_init()
        fig = go.Figure()
        if self.misfit:
            fig.add_trace(go.Scatter(x=self.iterations, y=self.misfit, mode='lines+markers', name='Total misfit',
                                     line=dict(color=self.settings.line_color)))
        fig.update_layout(title=self.title, xaxis_title='Iteration', yaxis_title='Total misfit', yaxis_type='log',
                          yaxis=dict(range=[-1, 2]), xaxis=dict(range=[-0.1, 3 + len(self.misfit)]), showlegend=True)
        fig.update_xaxes(showline=True, mirror=True)
        fig.update_yaxes(showline=True, mirror=True)
        return fig

    def show_starting_model(self):
        self.misfit = None
        self.iterations = []
        self.title = self.default_title

    def side_controls(self):
        return [
            dbc.Button("invert all", id=self.button_id, style={'width': '100%'}),
            html.Div(style={'height': '30px'}),
            html.Div("Vertical constraints", style={"fontWeight": "bold", 'textAlign': 'center'}),
            html.Div(style={'height': '10px'}),
            dbc.Button("Loose", id='vc_loose_button', color='secondary', outline=True, style={'width': '100%'}),
            html.Div(style={'height': '10px'}),
            dbc.Button("Medium", id='vc_medium_button', color='primary', outline=False, style={'width': '100%'}),
            html.Div(style={'height': '10px'}),
            dbc.Button("Tight", id='vc_tight_button', color='secondary', outline=True, style={'width': '100%'}),
            html.Div(style={'height': '30px'}),
            html.Div("Horizontal constraints", style={"fontWeight": "bold", 'textAlign': 'center'}),
            html.Div(style={'height': '10px'}),
            dbc.Button("Loose", id='hc_loose_button', color='secondary', outline=True, style={'width': '100%'}),
            html.Div(style={'height': '10px'}),
            dbc.Button("Medium", id="hc_medium_button", color="primary", outline=False, style={"width": "100%"}),
            html.Div(style={'height': '10px'}),
            dbc.Button("Tight", id='hc_tight_button', color='secondary', outline=True, style={'width': '100%'}),
            html.Div(style={'height': '30px'}),
            dbc.Button("Starting model", id=self.reset_id, color='secondary', style={'width': '100%'}),
            html.Div(style={'height': '40px'}),
            html.Div("Elapsed time: 0:00", id=self.timer_id, style={"fontWeight": "bold", "whiteSpace": "pre-line",
                     "position": "relative", "zIndex": 2001, "backgroundColor": "rgba(255,255,255,0.9)", "padding": "4px"}),
            dbc.Tooltip('Constraint value of (2.0). Inversion will allow a lot of vertical variation in resistivity', target='vc_loose_button'),
            dbc.Tooltip('Constraint value of (0.8). Inversion will allow a standard vertical variation in resistivity', target='vc_medium_button'),
            dbc.Tooltip('Constraint value of (0.2). Inversion will be very smooth vertically and have a higher misfit.', target='vc_tight_button'),
            dbc.Tooltip('Constraint value of (0.6). Inversion will allow a lot of horizontal variation in resistivity', target='hc_loose_button'),
            dbc.Tooltip('Constraint value of (0.3). Inversion will allow a standard horizontal variation in resistivity', target='hc_medium_button'),
            dbc.Tooltip('Constraint value of (0.1). Inversion will be very smooth horizontally and have a higher misfit.', target='hc_tight_button'),
            dbc.Tooltip('Reset to starting model', target=self.reset_id),
            dbc.Tooltip('Inverts all data with spatial constraints, with strengths set below and the starting model selected.', target=self.button_id),
        ]

    def initialize(self):
        stores = [dcc.Store(id="vc-level", data="medium"), dcc.Store(id="hc-level", data="medium")] if self.id == 'multi_inv' else []
        return html.Div(stores + [
            dbc.Container([
                dbc.Row([
                    dbc.Col(dcc.Graph(figure=self.render_init(), id=self.id, mathjax=True,
                                      config=dict(edits={'shapePosition': True}, displayModeBar=False)), width=10),
                    dbc.Col(self.side_controls(), width=2),
                ], style={'height': '100%'})], style={'height': '95%', 'padding': '25px'}),
            gear_maker(self.id),
            html.Div([
                html.Div(className='spinner-border text-primary', role='status'),
                html.Div('Inversion in progress...', style={'marginTop': '10px', 'fontWeight': '600'}),
            ], id=f'{self.id}-loading-overlay' if self.id != 'multi_inv' else 'inversion-loading-overlay',
               style={**OVERLAY_STYLE, 'display': 'none'}),
        ], style={'height': '100%', 'overflow': 'hidden', 'position': 'relative'})

    def overlay_id(self):
        return 'inversion-loading-overlay' if self.id == 'multi_inv' else f'{self.id}-loading-overlay'

    def running(self):
        """controls disabled (and the progress poll enabled) while an inversion runs, from either tab"""
        return [(Output(button, "disabled"), True, False) for button in
                ('invert_all_button', 'invert_default_button', 'reset_inv_model_button', 'reset_simple_model_button',
                 'vc_loose_button', 'vc_medium_button', 'vc_tight_button',
                 'hc_loose_button', 'hc_medium_button', 'hc_tight_button')] + [
            (Output("inv-log-poll", "disabled"), False, True),
            (Output(self.overlay_id(), 'style'), {**OVERLAY_STYLE, 'display': 'flex'}, {**OVERLAY_STYLE, 'display': 'none'}),
        ]

    def finished_outputs(self):
        return [Output('review_layout', 'disabled', allow_duplicate=True),
                Output('interpret_layout', 'disabled', allow_duplicate=True),
                Output(self.id, "figure", allow_duplicate=True),
                Output("review_layout", "color", allow_duplicate=True),
                Output("map_plot_by", 'value', allow_duplicate=True),
                Output("model_graph", "figure", allow_duplicate=True),
                Output("model_section", "figure", allow_duplicate=True),
                Output(self.timer_id, "children", allow_duplicate=True)]

    def invert(self, vert, horz):
        """run the inversion from this tab and return the values for finished_outputs"""
        from __main__ import m1, mod1, mod2, sesh
        self.misfit = []
        self.iterations = []
        self.title = "Inversion in progress"
        try:
            run_inversion(vert, horz, self.starting_rho, progress=lambda text: setattr(MultiInversion, 'progress_label', text))
        except temframe.NoDataError as e:
            self.show_starting_model()
            return (no_update, no_update, self.render(), no_update, no_update, no_update, no_update, str(e))
        m1.dataframe = sesh.site.copy()
        mod1.dataframe = sesh.models.copy()
        mod2.dataframe = sesh.models.copy()
        self.read_log()   # the whole misfit curve, also when the inversion ended between two polls
        self.title = "Inversion Finished"
        return (False, False, self.render(), "success", "misfit", mod1.render(), mod2.render(), no_update)

    def read_log(self):
        """self.iterations/self.misfit from the inversion log; returns the last iteration's time (or None)"""
        from __main__ import sesh
        log_time_value = None
        self.iterations, self.misfit = [], []
        for line in getattr(sesh, "inv_status", ()):
            parts = line.split()
            if not parts or not parts[0].isdigit() or "Total" not in parts:
                continue
            self.iterations.append(int(parts[0]))
            self.misfit.append(float(parts[parts.index("Total") + 2]))
            if "Last" in parts and parts.index("Last") + 3 < len(parts):
                log_time_value = parts[parts.index("Last") + 3]
        return log_time_value

    def poll_inversion_status(self, n_intervals):
        """(figure, timer text) from the running inversion's log"""
        log_time_value = self.read_log()
        minutes, seconds = divmod(n_intervals, 60)
        timer_text = f"Elapsed time: {int(minutes)}:{int(seconds):02d}"
        if log_time_value is not None:
            timer_text += f"\nLast iteration: {log_time_value} s"
        if MultiInversion.progress_label:
            timer_text = f"{MultiInversion.progress_label}\n{timer_text}"
        return self.render(), timer_text

    def add_common_callbacks(self, app):
        @app.callback(
            Output(self.id, 'figure', allow_duplicate=True),
            Output(self.timer_id, "children"),
            Input('inv-log-poll', 'n_intervals'),
            prevent_initial_call=True
        )
        def update_misfit(n_intervals):
            return self.poll_inversion_status(n_intervals)

        @app.callback(
            Output(self.id, "figure", allow_duplicate=True),
            Output("starting-model", "data", allow_duplicate=True),
            Input(self.reset_id, "n_clicks"),
            State("starting-model", "data"),
            prevent_initial_call=True
        )
        def reset_inv_model(n_clicks, model):
            self.starting_rho = 10.
            self.show_starting_model()
            model["rho"] = self.starting_rho
            return self.render(), model

        @app.callback(
            Output(self.id, "figure", allow_duplicate=True),
            Input("invert_layout", "n_clicks"),
            State("invert_all_button", "disabled"),
            prevent_initial_call=True
        )
        def refresh_on_invert_tab(_, inversion_running):
            # picks up newly loaded data for the sounding curve; keeps a finished inversion's misfit plot
            if inversion_running or (isinstance(self.misfit, list) and self.title == "Inversion in progress"):
                raise PreventUpdate
            return self.render()

        @app.callback(
            Output(self.id, 'figure', allow_duplicate=True),
            Output("starting-model", "data", allow_duplicate=True),
            Input(self.id, 'relayoutData'),
            State("starting-model", "data"),
            prevent_initial_call=True
        )
        def update_starting_model(relayout, model):
            # dragging the dashed line sets the starting resistivity; always back to the starting model view, so a
            # second inversion's starting model can be checked before running it
            if not relayout or "shapes[0].x0" not in relayout:
                raise PreventUpdate
            self.starting_rho = float(np.clip(relayout["shapes[0].x0"], 0.1, 1e5))
            self.show_starting_model()
            model["rho"] = self.starting_rho
            return self.render(), model

        @app.callback(
            Output(self.id, 'figure', allow_duplicate=True),
            Input("starting-model", "data"),
            prevent_initial_call=True
        )
        def follow_starting_model(model):
            # the other inversion tab moved the starting model
            if abs(float(model["rho"]) - self.starting_rho) < 1e-9 or isinstance(self.misfit, list):
                raise PreventUpdate
            self.starting_rho = float(model["rho"])
            return self.render()

    def add_callbacks(self, app):
        super().add_callbacks(app)
        self.add_common_callbacks(app)

        @app.callback(
            *self.finished_outputs(),
            Input('invert_all_button', 'n_clicks'),
            State("vc-level", "data"),
            State("hc-level", "data"),
            running=self.running(),
            prevent_initial_call=True
        )
        def launch_inversion(n_clicks, vc_level, hc_level):
            if not n_clicks:
                raise PreventUpdate
            return self.invert(VERTICAL_CONSTRAINTS[vc_level], HORIZONTAL_CONSTRAINTS[hc_level])

        for kind in ('vc', 'hc'):
            self.add_constraint_buttons(app, kind)

    @staticmethod
    def add_constraint_buttons(app, kind):
        @app.callback(
            Output(f"{kind}-level", "data"),
            *[Output(f"{kind}_{level}_button", prop) for prop in ("color", "outline") for level in ("loose", "medium", "tight")],
            Input(f"{kind}_loose_button", "n_clicks"),
            Input(f"{kind}_medium_button", "n_clicks"),
            Input(f"{kind}_tight_button", "n_clicks"),
            prevent_initial_call=True
        )
        def select_constraint(*_):
            selected = ctx.triggered_id.split('_')[1]
            levels = ("loose", "medium", "tight")
            return (selected, *["primary" if level == selected else "secondary" for level in levels],
                    *[level != selected for level in levels])


class SimpleInversion(MultiInversion):
    """'Inversion' tab, the default: one button that inverts all data with medium vertical and horizontal
    constraints. Other constraints are in the 'Advanced inversion' tab."""
    default_title = "Inversion"
    button_id = 'invert_default_button'
    reset_id = 'reset_simple_model_button'
    timer_id = 'simple-inv-timer'

    def __init__(self, dataframe, rho=10., **kwargs):
        super().__init__(dataframe, rho=rho, id='simple_inv', **kwargs)

    def side_controls(self):
        return [
            dbc.Button("Invert", id=self.button_id, color='primary', size='lg', style={'width': '100%'}),
            html.Div(style={'height': '10px'}),
            html.Div("Medium vertical and medium lateral constraints. Drag the dashed line to change the starting "
                     "model. Use the Advanced inversion tab for other constraints.",
                     style={'fontSize': '13px', 'color': '#6c757d'}),
            html.Div(style={'height': '30px'}),
            dbc.Button("Starting model", id=self.reset_id, color='secondary', style={'width': '100%'}),
            html.Div(style={'height': '40px'}),
            html.Div("Elapsed time: 0:00", id=self.timer_id, style={"fontWeight": "bold", "whiteSpace": "pre-line",
                     "position": "relative", "zIndex": 2001, "backgroundColor": "rgba(255,255,255,0.9)", "padding": "4px"}),
            dbc.Tooltip('Inverts all data with medium spatial constraints and the starting model shown.', target=self.button_id),
            dbc.Tooltip('Reset to starting model', target=self.reset_id),
        ]

    def add_callbacks(self, app):
        Panel.add_callbacks(self, app)
        self.add_common_callbacks(app)

        @app.callback(
            *self.finished_outputs(),
            Input(self.button_id, 'n_clicks'),
            running=self.running(),
            prevent_initial_call=True
        )
        def launch_default_inversion(n_clicks):
            if not n_clicks:
                raise PreventUpdate
            return self.invert(VERTICAL_CONSTRAINTS['medium'], HORIZONTAL_CONSTRAINTS['medium'])


@nosj
class SinglesiteSettings(PanelSettings):
    line_color: str='#ff0000'
    lm_factor: int = 8


VC_COLORS = {"loose": "#2D81FF", "medium": "#00A676", "tight": "#E63946"}


class Single_site(Panel):
    curves = None   # one per vertical constraint: dict(vc, layers, site)
    def __init__(self, dataframe,rho=10., **kwargs):
        self.starting_rho = rho
        settings = SinglesiteSettings(id='inv-single', **kwargs)
        super().__init__(id='inv-single', settings=settings)
        self.dataframe = dataframe

    def render(self):
        if self.curves is None:
            fig = make_subplots(rows=1, cols=2, column_widths=[0.45, 0.55], subplot_titles=("Starting Model", "Sounding curve"))
            add_starting_model_traces(fig, self.starting_rho, self.settings.line_color, self.settings.lm_factor)
            fig.update_layout(uirevision="single_site", showlegend=False, **COMMON_LAYOUT)
            return fig

        fig = make_subplots(rows=1, cols=2, column_widths=[0.45, 0.55], subplot_titles=("Resistivity Model", "Sounding curve"))
        site = self.curves[0]['site'].sort_values('data_id')
        factor = np.where(temframe.moment_of(site) == 0, self.settings.lm_factor, 1.)
        include = site['include'].values.astype(bool)
        for part, label in ((include, 'Observed'), (~include, 'Disabled')):
            rows = site[part]
            e = rows['error'].values / 100
            y = rows['dbdt'].values * factor[part]
            fig.add_trace(go.Scatter(x=rows['time'], y=y, mode='markers', name=label, showlegend=False,
                                     marker=dict(color='black', size=6, opacity=1. if label == 'Observed' else 0.2),
                                     error_y=dict(type='data', array=y * e, arrayminus=y * e / (1 + e), visible=label == 'Observed',
                                                  thickness=1, width=0)), row=1, col=2)

        for curve in self.curves:
            layers, df = curve['layers'], curve['site'].sort_values('data_id')
            color = VC_COLORS.get(curve['vc'], 'black')
            rho = np.insert(layers['resistivity'].values, 0, layers['resistivity'].values[0])
            depth = np.insert(layers['bottom_depth'].values, 0, 0)
            fig.add_trace(go.Scatter(x=rho, y=depth, mode='lines', line=dict(color=color, width=3), line_shape='hv',
                                     name=f"{curve['vc'].capitalize()} (misfit = {layers['misfit'].iloc[0]:.2f})",
                                     legendgroup=curve['vc']), row=1, col=1)
            for part in moment_split(df):
                fig.add_trace(go.Scatter(x=part['time'], y=part['dbdt_syn'] * np.where(temframe.moment_of(part) == 0, self.settings.lm_factor, 1.),
                                         mode='lines', line=dict(color=color), legendgroup=curve['vc'], showlegend=False),
                              row=1, col=2)

        doi = float(self.curves[0]['layers']['doi'].iloc[0])
        fig.add_trace(go.Scatter(x=[0.1, 1000], y=[doi, doi], mode='lines', name='DOI', showlegend=False,
                                 line=dict(color='black', width=2, dash='dash')), row=1, col=1)
        fig.update_yaxes(range=[doi + 30, -0.5], title_text="Depth [m]", row=1, col=1, showline=True, mirror=True, linewidth=1, linecolor='black')
        fig.update_xaxes(type="log", range=[0, 2.7], title_text="Resistivity [Ω⋅m]", row=1, col=1, showline=True, mirror=True, linewidth=1, linecolor='black')
        log_t = np.log10(site['time'].values)
        y = np.abs(site['dbdt'].values * factor)
        log_y = np.log10(y[np.isfinite(y) & (y > 0)])
        fig.update_xaxes(title_text='Time [s]', type='log', range=[log_t.min() - 0.2, log_t.max() + 0.2], showline=True, mirror=True, row=1, col=2)
        fig.update_yaxes(title_text='dB/dt [V / m²]', type='log', range=[log_y.min() - 1, log_y.max() + 1], showline=True, mirror=True, row=1, col=2)
        fig.update_layout(**COMMON_LAYOUT,
                          legend=dict(orientation="h", yanchor="bottom", y=1.05, xanchor="center", x=0.5),
                          modebar=dict(remove=['toImage', 'zoom', 'zoomIn', 'zoomOut', 'pan', 'select']))
        return fig

    def initialize(self):
        init = html.Div([dbc.Container([dcc.Store(id="vc-single-levels", data=["medium"]),
                dbc.Row([
                    dbc.Col([html.Div("Select constraints and interact with map",id="single-inv-status",style={"fontWeight": "bold", "textAlign": "center", "fontSize": "20px"}),
                        html.Div(id="single-inv-message", style={"textAlign": "center", "color": "#b02a37", "minHeight": "1.5em"}),
                        dcc.Graph(figure=self.render(),id=self.id,mathjax=True,config=dict(edits={'shapePosition':True}, displayModeBar=False, responsive=True),style={"height": "100%","width": "100%"}),],
                            width=10),
                    dbc.Col([html.Div(
                            "Vertical constraints", style={"fontWeight": "bold", 'textAlign':'center'}),
                            html.Div(style={'height':'10px'}),
                             dbc.Button("Loose", id='vc_sing_loose_button', color='secondary', outline=True, style={'width':'100%'}),
                             html.Div(style={'height':'10px'}),
                             dbc.Button("Medium",id="vc_sing_medium_button",color="primary",outline=False,style={"width": "100%"}),
                             html.Div(style={'height':'10px'}),
                             dbc.Button("Tight", id='vc_sing_tight_button',color='secondary', outline=True, style={'width':'100%'}),
                             html.Div(style={'height':'30px'}),
                             html.Div(style={'height':'10px'}),
                             dbc.Button("Invert single site", id='invert-single', color='primary', style={'width':'100%'}),
                             html.Div(style={'height':'10px'}),
                             dbc.Button("Starting model",id="reset_single_model_button",color="secondary",style={"width": "100%"}),
                             html.Div("Grey sites on the map have no enabled data left.", style={'fontSize': '13px', 'color': '#6c757d', 'marginTop': '20px'}),
                             ], width=2),
                             dbc.Tooltip('Constraint value of (2.0). Inversion will allow a lot of variation in resistivity', target='vc_sing_loose_button'),
                             dbc.Tooltip('Constraint value of (0.8). Inversion will allow a standard variation in resistivity', target='vc_sing_medium_button'),
                             dbc.Tooltip('Constraint value of (0.2). Inversion will be very smooth and have a higher misfit.', target='vc_sing_tight_button'),
                             dbc.Tooltip('Inverts the currently selected site on the map with the starting model and constraints selected.', target='invert-single'),
                             dbc.Tooltip('Reset to starting model', target='reset_single_model_button'),
                ], style={'height':'100%'})], style={'height':'95%', 'padding':'25px'}),
                 gear_maker(self.id)], style={'height': '100%', 'overflow': 'hidden'},
                  )
        return init

    def add_callbacks(self, app):
        super().add_callbacks(app)

        @app.callback(
            Output("inv-single", "figure", allow_duplicate=True),
            Input("reset_single_model_button", "n_clicks"),
            prevent_initial_call=True
        )
        def reset_inv_model(n_clicks):
            self.curves = None
            return self.render()

        @app.callback(
            Output("vc-single-levels", "data"),
            Output("vc_sing_loose_button", "color"),
            Output("vc_sing_medium_button", "color"),
            Output("vc_sing_tight_button", "color"),
            Output("vc_sing_loose_button",  "outline"),
            Output("vc_sing_medium_button","outline"),
            Output("vc_sing_tight_button", "outline"),
            Input("vc_sing_loose_button", "n_clicks"),
            Input("vc_sing_medium_button", "n_clicks"),
            Input("vc_sing_tight_button", "n_clicks"),
            State("vc-single-levels", "data"),
            prevent_initial_call=True
        )
        def toggle_single_site_vc(loose, medium, tight, active):
            button = ctx.triggered_id.replace("vc_sing_", "").replace("_button", "")
            if button in active:
                active.remove(button)
            else:
                active.append(button)
            levels = ("loose", "medium", "tight")
            return (active, *["primary" if level in active else "secondary" for level in levels],
                    *[level not in active for level in levels])

        @app.callback(
            Output("inv-single", "figure", allow_duplicate=True),
            Output("single-inv-message", "children"),
            Input("invert-single", "n_clicks"),
            State("vc-single-levels", "data"),
            running=[(Output("vc_sing_loose_button", "disabled"), True, False),
            (Output("vc_sing_medium_button", "disabled"), True, False),
            (Output("vc_sing_tight_button", "disabled"), True, False),
            (Output('reset_single_model_button', "disabled"), True, False),
            (Output('invert-single','disabled'),True,False),
            (Output("single-inv-status", "children"), "Inversion running", "Select constraints and choose site on map      ")],
            prevent_initial_call=True
        )
        def invert_single_site(n_clicks, vc_levels):
            from __main__ import sesh, m1
            site_id = m1.highlighted
            if site_id is None or sesh.data is None:
                return no_update, "Select one site on the map first."
            site_data = sesh.data[sesh.data['site_id'] == site_id]
            if site_data.empty:
                return no_update, f"Site {site_id} has no data."
            if not vc_levels:
                return no_update, "Select at least one vertical constraint."
            if not temframe.include_mask(site_data).any():
                return no_update, (f"Site {site_id} has no enabled data: all of its gates were disabled in Process. "
                                   "Enable some gates or pick another site.")
            instrument = site_data['instrument'].iloc[0] if 'instrument' in site_data.columns else None
            dmfwr = sesh.dmfwr_for(instrument)
            res_start = starting_model(self.starting_rho, site_data['time'].max())
            curves = []
            for vc in vc_levels:
                try:
                    layers, df_site, _ = temframe.invert_site(sesh.data, dmfwr, site_id=site_id,
                                                              res_start=res_start.copy(), vc=VERTICAL_CONSTRAINTS[vc])
                except temframe.NoDataError as e:
                    return no_update, str(e)
                curves.append(dict(vc=vc, layers=layers, site=df_site))
            self.curves = curves
            return self.render(), ""

        @app.callback(
            Output(self.id, 'figure', allow_duplicate=True),
            Output("starting-model", "data", allow_duplicate=True),
            Input(self.id, 'relayoutData'),
            State("starting-model", "data"),
            prevent_initial_call=True
        )
        def update_starting_model(relayout, model):
            if not relayout or "shapes[0].x0" not in relayout:
                raise PreventUpdate
            self.starting_rho = float(np.clip(relayout["shapes[0].x0"], 0.1, 1e5))
            self.curves = None
            model["rho"] = self.starting_rho
            return self.render(), model

        @app.callback(
            Output(self.id, 'figure', allow_duplicate=True),
            Input("starting-model", "data"),
            prevent_initial_call=True
        )
        def follow_starting_model(model):
            if abs(float(model["rho"]) - self.starting_rho) < 1e-9 or self.curves is not None:
                raise PreventUpdate
            self.starting_rho = float(model["rho"])
            return self.render()
