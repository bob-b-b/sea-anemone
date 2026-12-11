"""
Floating windows on the model section (Interpret, also QC):
    Alt + left click        a window of its own for that sounding (its model, and its data with the model's response)
    Ctrl + Alt + left click adds the sounding (or a borehole) to the one comparison window: the models side by side
                            (with the borehole logs, on one elevation axis), and the data fits together
The windows are dragged by their title bar (assets/compare_windows.js) and closed with their × button.
"""
import numpy as np
import plotly.graph_objects as go
from plotly.subplots import make_subplots
from dash import html, dcc, Input, Output, State, ALL, ctx, no_update
from dash.exceptions import PreventUpdate

COLORS = ['#d62728', '#1f77b4', '#2ca02c', '#9467bd', '#ff7f0e', '#8c564b', '#e377c2', '#17becf', '#bcbd22', '#7f7f7f']
MOMENT_NAMES = {0: 'LM', 1: 'HM'}
MOMENT_SYMBOLS = {0: 'circle', 1: 'square'}
LEGEND = dict(orientation='h', x=0, y=1.01, xanchor='left', yanchor='bottom', font=dict(size=11))   # above the plot


def site_model(models, site_id):
    return models[models['site_id'] == site_id].sort_values('top_depth')


def add_model(fig, m, color, name, y_axis, row=None, col=None):
    """step curve of one site's model and its DOI (dashed)"""
    surface = m['elevation'].iloc[0] if 'elevation' in m.columns else 0.
    rho = np.r_[m['resistivity'].values, m['resistivity'].values[-1]]
    depth = np.r_[m['top_depth'].values, m['bottom_depth'].values[-1]]
    y = depth if y_axis == 'depth' else surface - depth
    where = dict(row=row, col=col) if row else {}
    fig.add_trace(go.Scatter(x=rho, y=y, mode='lines', line_shape='vh', line=dict(color=color, width=2), name=name,
                             legendgroup=name, hovertemplate=f'{name}<br>%{{x:.3g}} Ω·m<br>{y_axis} %{{y:.1f}} m<extra></extra>'),
                  **where)
    doi = m['doi'].iloc[0] if 'doi' in m.columns else np.nan
    if np.isfinite(doi):
        fig.add_trace(go.Scatter(x=[1e-2, 1e6], y=[doi if y_axis == 'depth' else surface - doi] * 2, mode='lines',
                                 line=dict(color=color, dash='dash', width=1), legendgroup=name, showlegend=False,
                                 hovertemplate=f'DOI {name}: {doi:.0f} m<extra></extra>'), **where)
    return float(np.nanmin(y)), float(np.nanmax(y)), (doi if y_axis == 'depth' else surface - doi) if np.isfinite(doi) else np.nan


def models_figure(models, site_ids, y_axis, rho_range, boreholes=None, bh_ids=()):
    """the models of site_ids (one colour each), with the logs of bh_ids next to them; with boreholes always on
    elevation, so logs and models line up"""
    import boreholes as bhmod
    bh_ids = [b for b in bh_ids if boreholes is not None and (boreholes['bh_id'] == b).any()]
    if bh_ids:
        y_axis = 'elevation'
        fig = make_subplots(rows=1, cols=2, shared_yaxes=True, column_widths=[0.3, 0.7], horizontal_spacing=0.03)
        where = dict(row=1, col=2)
    else:
        fig = go.Figure()
        where = {}
    lo, hi, deepest = [], [], []
    for i, site_id in enumerate(site_ids):
        m = site_model(models, site_id)
        if m.empty:
            continue
        top, bottom, doi = add_model(fig, m, COLORS[i % len(COLORS)], f'site {site_id}', y_axis, **where)
        lo.append(top); hi.append(bottom); deepest.append(doi)
    if bh_ids:
        colors = bhmod.rock_colors(boreholes)
        shown = set()
        for j, bh_id in enumerate(bh_ids):
            layers = boreholes[boreholes['bh_id'] == bh_id]
            surface = layers['elevation'].iloc[0]
            for _, layer in layers.iterrows():
                y0, y1 = surface - layer['top'], surface - layer['bottom']
                fig.add_trace(go.Scatter(
                    x=[j, j + 0.9, j + 0.9, j, j], y=[y0, y0, y1, y1, y0], mode='lines', fill='toself',
                    fillcolor=colors.get(layer['description'], 'lightgrey'), line=dict(color='black', width=0.8),
                    name=layer['description'], legendgroup='bh:' + str(layer['description']),
                    showlegend=layer['description'] not in shown,
                    hovertemplate=f"<b>Borehole {bh_id}</b><br>{layer['top']:g}-{layer['bottom']:g} m: {layer['description']}<extra></extra>"),
                    row=1, col=1)
                shown.add(layer['description'])
                lo.append(y1); hi.append(y0)
            fig.add_annotation(x=j + 0.45, y=surface, text=f'<b>{bh_id}</b>', showarrow=False, yshift=10, yanchor='bottom',
                               xref='x1', yref='y1', font=dict(size=11))
        fig.update_xaxes(visible=False, range=[-0.1, len(bh_ids)], row=1, col=1)
    # down to a little below the deepest DOI (the model below it is not resolved), else the model bottom
    finite_doi = [d for d in deepest if np.isfinite(d)]
    if y_axis == 'depth':
        bottom = 1.3 * max(finite_doi) if finite_doi else (max(hi) if hi else 100)
        y_range = [bottom, 0]
    else:
        floor = min(finite_doi) if finite_doi else (min(lo) if lo else 0)
        top = max(hi) if hi else 100
        y_range = [floor - 0.3 * (top - floor), top + 5]
    # the section's colour limits, widened to the resistivities shown
    shown = models.loc[models['site_id'].isin(site_ids), 'resistivity'].to_numpy(float)
    shown = shown[np.isfinite(shown) & (shown > 0)]
    rho_lo = min(rho_range[0], shown.min()) if len(shown) else rho_range[0]
    rho_hi = max(rho_range[1], shown.max()) if len(shown) else rho_range[1]
    axis = dict(type='log', range=[np.log10(rho_lo) - 0.2, np.log10(rho_hi) + 0.2],
                title_text='Resistivity [Ω·m]', exponentformat='power', showline=True, mirror=True)
    fig.update_xaxes(**axis, **where)
    fig.update_yaxes(title_text=('Depth' if y_axis == 'depth' else 'Elevation') + ' [m]', range=y_range,
                     showline=True, mirror=True, **({'row': 1, 'col': 1} if bh_ids else {}))
    fig.update_layout(margin=dict(l=65, r=15, t=45, b=50), hovermode='closest', template='plotly_white', legend=LEGEND)
    return fig


def data_figure(data, site_ids):
    """the data of site_ids: in-use gates with their error bars (circles LM, squares HM), the gates not in use as
    small grey crosses, and the response of the model (line)"""
    fig = go.Figure()
    if data is None:
        return fig
    for i, site_id in enumerate(site_ids):
        d = data[data['site_id'] == site_id]
        if d.empty:
            continue
        color = COLORS[i % len(COLORS)]
        name = f'site {site_id}'
        use = d['inuse_manual'].astype('boolean').fillna(d['inuse_auto'].astype(bool)).astype(bool) if 'inuse_manual' in d.columns \
            else d['inuse_auto'].astype(bool)
        moment = (d['moment'] if 'moment' in d.columns else d['system_id'] % 2).astype(int)
        first = True
        for mom in sorted(moment.unique()):
            sel = (moment == mom).values
            dm, um = d[sel].sort_values('time'), use[sel].reindex(d[sel].sort_values('time').index)
            on = dm[um.values]
            label = f'{name} {MOMENT_NAMES.get(mom, mom)}'
            fig.add_trace(go.Scatter(
                x=on['time'], y=on['dbdt'].abs(), mode='markers', name=name, legendgroup=name, showlegend=first,
                marker=dict(color=color, symbol=MOMENT_SYMBOLS.get(mom, 'circle'), size=6),
                error_y=dict(type='data', array=(on['dbdt'].abs() * on['error'] / 100.).values, color=color, thickness=1, width=0)
                if 'error' in on.columns else None,
                hovertemplate=f'{label}<br>t %{{x:.3g}} s<br>|dB/dt| %{{y:.3g}}<extra></extra>'))
            first = False
            off = dm[~um.values]
            if len(off):
                fig.add_trace(go.Scatter(x=off['time'], y=off['dbdt'].abs(), mode='markers', legendgroup=name, showlegend=False,
                                         marker=dict(color='rgba(120,120,120,0.6)', symbol='x-thin', size=6, line=dict(width=1, color='grey')),
                                         hovertemplate=f'{label} (not in use)<br>t %{{x:.3g}} s<br>|dB/dt| %{{y:.3g}}<extra></extra>'))
            if 'dbdt_syn' in dm.columns and dm['dbdt_syn'].notna().any():
                syn = dm[dm['dbdt_syn'].notna()]
                fig.add_trace(go.Scatter(x=syn['time'], y=syn['dbdt_syn'].abs(), mode='lines', legendgroup=name, showlegend=False,
                                         line=dict(color=color, width=1.5),
                                         hovertemplate=f'{label} model response<br>t %{{x:.3g}} s<br>%{{y:.3g}}<extra></extra>'))
    fig.update_xaxes(type='log', title_text='Time [s]', exponentformat='power', showline=True, mirror=True)
    fig.update_yaxes(type='log', title_text='|dB/dt| [V/(m²·A)]', exponentformat='power', showline=True, mirror=True)
    fig.update_layout(margin=dict(l=75, r=15, t=45, b=50), hovermode='closest', template='plotly_white', legend=LEGEND)
    return fig


def window(window_id, title, content, n, width=480, height=700):
    """a floating window, cascaded by n; resized from its bottom-right corner (the plots follow), never taller than
    the browser window"""
    return html.Div([
        html.Div([html.Span(title, style={'fontWeight': 600, 'fontSize': '14px', 'overflow': 'hidden', 'textOverflow': 'ellipsis'}),
                  html.Button('×', id={'type': 'compare-close', 'index': window_id}, n_clicks=0, title='Close',
                              style={'border': 'none', 'background': 'none', 'fontSize': '20px', 'lineHeight': '18px', 'cursor': 'pointer'})],
                 className='window-header'),
        html.Div(content, className='compare-window-body'),
    ], id=window_id, className='compare-window',
        style={'top': f'{80 + 30 * (n % 8)}px', 'left': f'{120 + 30 * (n % 8)}px', 'width': f'{width}px',
               'height': f'min({height}px, calc(100vh - {100 + 30 * (n % 8)}px))'})


def graph(fig):
    """a plot filling its window (and following it when the window is resized)"""
    return dcc.Graph(figure=fig, responsive=True, style={'height': '100%', 'width': '100%'}, config={'displaylogo': False})


def tabs(model_fig, data_fig, height=None):
    fill = {'height': '100%'}
    return dcc.Tabs([dcc.Tab(label='Model', children=[graph(model_fig)], style={'padding': '6px'}, selected_style={'padding': '6px'}),
                     dcc.Tab(label='Data fit', children=[graph(data_fig)], style={'padding': '6px'}, selected_style={'padding': '6px'})],
                    style={'height': '36px'}, parent_style={'height': '100%', 'display': 'flex', 'flexDirection': 'column'},
                    content_style={'flex': '1', 'minHeight': 0, **fill})


def add_callbacks(app, section):
    """section: the ModelSection panel (its clicks, settings and the x positions of its sites)"""

    # the modifier keys are read in the browser at the click (assets/script.js keeps them); plain clicks go on to
    # the borehole comparison as before
    app.clientside_callback(
        """
        function(click) {
            const nu = window.dash_clientside.no_update;
            if (!click || !click.points || !click.points.length) return [nu, nu];
            const keys = window._keyTracker || {};
            if (!keys.alt) return [nu, click];
            const pt = click.points[0];
            let cd = pt.customdata;
            if (Array.isArray(cd)) cd = cd[0];
            if (Array.isArray(cd)) cd = cd[0];
            const bh = (typeof cd === 'string' && cd.startsWith('BH:')) ? cd.slice(3) : null;
            return [{x: pt.x, bh: bh, multi: !!keys.ctrl, ts: Date.now()}, nu];
        }
        """,
        Output('compare-click', 'data'),
        Output('section-plain-click', 'data'),
        Input(section.id, 'clickData'),
        prevent_initial_call=True,
    )

    @app.callback(
        Output('compare-window-container', 'children'),
        Output('compare-state', 'data'),
        Input('compare-click', 'data'),
        Input({'type': 'compare-close', 'index': ALL}, 'n_clicks'),
        State('compare-window-container', 'children'),
        State('compare-state', 'data'),
        prevent_initial_call=True,
    )
    def manage_compare_windows(click, closes, windows, state):
        from __main__ import sesh
        windows = list(windows or [])
        state = state or {'window_id': None, 'items': [], 'n': 0}
        trigger = ctx.triggered_id

        if isinstance(trigger, dict) and trigger.get('type') == 'compare-close':
            if not any(closes):
                raise PreventUpdate   # the close buttons of a newly drawn window
            closed = trigger['index']
            windows = [w for w in windows if w['props']['id'] != closed]
            if state.get('window_id') == closed:
                state.update(window_id=None, items=[])
            return windows, state

        if not click or sesh.models is None:
            raise PreventUpdate
        if click.get('bh'):
            bh = sesh.boreholes['bh_id'] if getattr(sesh, 'boreholes', None) is not None else None
            match = bh[bh.astype(str) == click['bh']] if bh is not None else []
            if len(match) == 0:
                raise PreventUpdate
            item = ['borehole', match.iloc[0].item() if hasattr(match.iloc[0], 'item') else match.iloc[0]]
        else:
            site_x = getattr(section, '_site_buffer_site_x', None)
            if site_x is None or len(site_x) == 0 or click.get('x') is None:
                raise PreventUpdate
            site = (site_x.astype(float) - float(click['x'])).abs().idxmin()
            item = ['tem', site.item() if hasattr(site, 'item') else site]

        s = section.settings
        from model import resistivity_limits
        rmin, rmax = resistivity_limits(s)   # the section's colour limits as resistivities (also when it shows conductivity)
        rho_range = (max(rmin, 1e-3), max(rmax, 2 * max(rmin, 1e-3)))
        state['n'] = state.get('n', 0) + 1

        if not click.get('multi'):
            # Alt: a window of its own
            window_id = f"compare-{item[0]}-{item[1]}-{click['ts']}"
            if item[0] == 'borehole':
                fig = models_figure(sesh.models, [], 'elevation', rho_range, sesh.boreholes, [item[1]])
                windows.append(window(window_id, f'Borehole {item[1]}', graph(fig), state['n'], width=380, height=640))
            else:
                content = tabs(models_figure(sesh.models, [item[1]], s.y_axis, rho_range), data_figure(sesh.data, [item[1]]))
                windows.append(window(window_id, f'TEM sounding {item[1]}', content, state['n'], width=480, height=700))
            return windows, state

        # Ctrl + Alt: the comparison window
        if not state.get('window_id'):
            state.update(window_id=f"compare-group-{click['ts']}", items=[], group_n=state['n'])
        if item not in state['items']:
            state['items'].append(item)
        sites = [i for kind, i in state['items'] if kind == 'tem']
        bhs = [i for kind, i in state['items'] if kind == 'borehole']
        model_fig = models_figure(sesh.models, sites, s.y_axis, rho_range, getattr(sesh, 'boreholes', None), bhs)
        title = ', '.join([f'site {i}' for i in sites] + [f'borehole {i}' for i in bhs])
        title = f'Comparison: {title}' if len(title) < 70 else f'Comparison: {len(sites)} sites, {len(bhs)} boreholes'
        content = tabs(model_fig, data_figure(sesh.data, sites)) if sites else graph(model_fig)
        # redrawn in place (the browser keeps where it was dragged to and its size, assets/compare_windows.js);
        # tall and narrow, like a log, wider only when boreholes sit next to the models
        windows = [w for w in windows if w['props']['id'] != state['window_id']]
        windows.append(window(state['window_id'], title, content, state.get('group_n', 0),
                              width=640 if bhs else 520, height=860))
        return windows, state
