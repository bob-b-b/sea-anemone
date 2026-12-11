from basepanel import *
from dataclasses import field
import numpy as np
import pandas as pd


def colour_limits(settings, quantity=None):
    """the colour scale's (min, max) in units of `quantity` (default: the one shown). vmin/vmax are in the units of
    what is shown: resistivity [Ω·m], or conductivity [mS/m]; conductivity = 1000 / resistivity"""
    vmin, vmax = max(float(settings.vmin), 1e-6), max(float(settings.vmax), 1e-6)
    if vmax <= vmin:
        vmax = vmin * 10
    shown = getattr(settings, 'quantity', 'resistivity')
    if quantity is None or quantity == shown:
        return vmin, vmax
    return 1000. / vmax, 1000. / vmin


def resistivity_limits(settings):
    """the colour scale's (min, max) as resistivities [Ω·m], whatever is shown"""
    return colour_limits(settings, 'resistivity')


def convert_limits(vmin, vmax):
    """resistivity limits [Ω·m] <-> conductivity limits [mS/m] (min and max swap), rounded to 3 significant digits"""
    nice = lambda v: float(f'{v:.3g}')
    return nice(1000. / float(vmax)), nice(1000. / float(vmin))


def colour_range(settings):
    """(zmin, zmax) in log10 units of what is shown"""
    vmin, vmax = colour_limits(settings)
    return np.log10(vmin), np.log10(vmax)


def section_values(res, quantity):
    """log10 of the resistivity [Ω·m], or of the conductivity [mS/m]"""
    with np.errstate(divide='ignore', invalid='ignore'):
        return np.log10(1000. / res) if quantity == 'conductivity' else np.log10(res)


def colour_ticks(zmin, zmax):
    """colour bar ticks at round values (1, 2, 5 per decade) labelled with the values themselves, not their log10"""
    lo, hi = int(np.floor(zmin)), int(np.ceil(zmax))
    in_range = lambda mults: [m * 10. ** d for d in range(lo, hi + 1) for m in mults
                              if zmin - 1e-9 <= np.log10(m * 10. ** d) <= zmax + 1e-9]
    values = in_range((1, 2, 5))
    if len(values) > 7:   # wider ranges: fewer labels, so they stay readable
        values = in_range((1, 3))
    if len(values) > 7:
        values = in_range((1,))
    if len(values) < 2:
        values = [10 ** zmin, 10 ** zmax]
    return dict(tickmode='array', tickvals=[np.log10(v) for v in values], ticktext=[f'{v:g}' for v in values])


def colour_title(settings):
    title = axis_title('conductivity' if getattr(settings, 'quantity', 'resistivity') == 'conductivity' else 'resistivity')
    return 'log10 ' + title if getattr(settings, 'log_colorbar', False) else title


def colourbar_ticks(settings, zmin, zmax):
    """the values at round positions, or (log colour bar) plotly's own ticks of the log10 values"""
    return {} if getattr(settings, 'log_colorbar', False) else colour_ticks(zmin, zmax)


def section_colorbar(settings):
    """horizontal colour bar under the section's x axis (the figure keeps a fixed bottom margin for it)"""
    zmin, zmax = colour_range(settings)
    return dict(orientation='h', yref='container', y=0.01, yanchor='bottom', x=0.5, xanchor='center', len=0.5,
                thickness=10, tickangle=0, title=dict(text=colour_title(settings), side='right'),
                **colourbar_ticks(settings, zmin, zmax))


def misfit_by_site(models, site_table=None):
    """each site's misfit as on the map (site table: enabled gates only), else as stored with the models"""
    if site_table is not None and 'misfit' in site_table.columns:
        return site_table.set_index('site_id')['misfit']
    return models.groupby('site_id')['misfit'].first()


def section_grid(df, x_axis, y_axis, bars=True, doi=True, max_rows=600, bar_width=None):
    """
    Everything a model section needs, cell by cell:
      sites       per site (sorted along x): x, elevation, doi (depth), doi_y (in y units), left/right column edge
      x_edges     heatmap column edges: one column per site (bars: at most a site spacing wide), NaN columns in gaps
      y_edges     heatmap row edges, ascending: depth mode the layer boundaries and DOIs of all sites (exact),
                  elevation mode a regular grid
      res         (rows, columns) resistivity of each cell; NaN above ground, below the model and in gaps
      below_doi   (rows, columns) cell centre deeper than its site's DOI
      site_of_column, step_x/step_y (DOI line), y_range (depth increasing downwards / elevation upwards)
    Layer boundaries are taken per site, so sites with other discretisations (other instruments) are drawn right.
    """
    sites = df.groupby('site_id').agg(x=(x_axis, 'first'), elevation=('elevation', 'first'), doi=('doi', 'first'))
    sites = sites[np.isfinite(sites['x'].astype(float))].sort_values('x', kind='stable')
    layers = df.sort_values(['site_id', 'top_depth']).groupby('site_id')
    bottoms = {s: g['bottom_depth'].to_numpy(float) for s, g in layers}
    tops = {s: g['top_depth'].to_numpy(float) for s, g in layers}
    rho = {s: g['resistivity'].to_numpy(float) for s, g in layers}
    model_bottom = pd.Series({s: b.max() for s, b in bottoms.items()}).reindex(sites.index)
    sites['doi'] = sites['doi'].astype(float).where(np.isfinite(sites['doi'].astype(float)), model_bottom).clip(upper=model_bottom)

    # columns
    x = sites['x'].to_numpy(float)
    gaps = np.diff(x)
    spacing = np.median(gaps[gaps > 0]) if (gaps > 0).any() else 1.0
    # bars: bar_width wide (x units) where there is room, else one site spacing
    half = 0.5 * bar_width if bar_width and bar_width > 0 else 0.5 * spacing
    mids = (x[:-1] + x[1:]) / 2
    left = np.r_[x[0] - half, mids] if len(x) else x
    right = np.r_[mids, x[-1] + half] if len(x) else x
    if bars:   # no wider than the bar width, so gaps in the survey stay gaps (and never into the neighbour's column)
        left, right = np.maximum(left, x - half), np.minimum(right, x + half)
    sites['left'], sites['right'] = left, right
    edges, column_site = [left[0]], []
    tol = 1e-9 * max(abs(x).max(), 1.)
    for i, site_id in enumerate(sites.index):
        if left[i] > edges[-1] + tol:
            column_site.append(-1)           # gap
            edges.append(left[i])
        column_site.append(site_id)
        edges.append(max(right[i], edges[-1]))
    column_site = np.array(column_site)

    # rows
    elevation = sites['elevation'].astype(float).fillna(0.).to_numpy()
    if y_axis == 'elevation':
        top = elevation.max()
        low = (elevation - model_bottom.to_numpy()).min()
        dy = max((top - low) / max_rows, 0.25)
        y_edges = np.arange(low - dy, top + dy, dy)
    else:
        y_edges = np.unique(np.round(np.concatenate([[0.]] + list(bottoms.values()) + [sites['doi'].to_numpy()]), 6))
    y_centres = (y_edges[:-1] + y_edges[1:]) / 2

    res = np.full((len(y_centres), len(column_site)), np.nan)
    below = np.zeros(res.shape, dtype=bool)
    elev_of = dict(zip(sites.index, elevation))
    for j, site_id in enumerate(column_site):
        if site_id == -1:
            continue
        depth = elev_of[site_id] - y_centres if y_axis == 'elevation' else y_centres
        b = bottoms[site_id]
        k = np.searchsorted(b, depth, side='right')
        inside = (depth >= tops[site_id][0]) & (k < len(b))
        res[inside, j] = rho[site_id][k[inside]]
        below[:, j] = depth > sites.at[site_id, 'doi']

    # DOI line: a step per site, broken over gaps
    step_x, step_y = [], []
    doi_y = elevation - sites['doi'].to_numpy() if y_axis == 'elevation' else sites['doi'].to_numpy()
    sites['doi_y'] = doi_y
    for i in range(len(sites)):
        if i and left[i] > right[i - 1] + tol:
            step_x.append(np.nan)
            step_y.append(np.nan)
        step_x += [left[i], right[i]]
        step_y += [doi_y[i], doi_y[i]]

    # shown down to a little below the deepest DOI (or the whole model without DOI)
    depth_bottom = model_bottom.max()
    if doi and len(sites):
        depth_bottom = min(depth_bottom, sites['doi'].max() * 1.1 + 5)
    if y_axis == 'elevation':
        lowest = (elevation - (np.minimum(sites['doi'], depth_bottom) if doi else model_bottom).to_numpy()).min()
        y_range = [lowest - 0.05 * (top - lowest) - 1, top + 0.05 * (top - lowest) + 1]
    else:
        y_range = [depth_bottom, -0.02 * depth_bottom - 0.5]   # reversed: depth increases downwards
    return dict(sites=sites, x_edges=np.array(edges), y_edges=y_edges, res=res, below_doi=below,
                site_of_column=column_site, step_x=np.array(step_x, float), step_y=np.array(step_y, float),
                y_range=y_range)

@nosj
class ModelGraphSettings(PanelSettings):
    z: Literal['depth', 'elevation'] = 'depth'
    color_by: Literal['site_id', 'misfit'] = 'site_id'
    rho_min: float = 1.0
    rho_max: float = 1000.0

class ModelGraph(Panel):
    highlighted=None
    buffer_len = 50
    buffer_start = 0

    def __init__(self, **kwargs):
        settings = kwargs.pop('settings', ModelGraphSettings(id='model_graph'))
        super().__init__(id='model_graph', settings=settings)
        for key, value in kwargs.items():
            setattr(self, key, value)
    
    def render(self):
        if self.dataframe is None: return self.empty_render()
        # ...existing code...
        df_layers_long = pd.melt(
            self.dataframe,
            id_vars=['site_id', 'layer', 'resistivity'],
            value_vars=['top_depth', 'bottom_depth'],
            var_name='depth_type',
            value_name='depth'
        ).sort_values(['site_id', 'layer', 'depth'])

        df_layers_long = df_layers_long.drop(columns=['depth_type'])

        if self.highlighted is None:
            buffer_start = self.buffer_start
            buffer_len   = self.buffer_len

            x_values = df_layers_long['site_id'].unique().tolist()
            n_sites  = len(x_values)

            plot_start = max(0, buffer_start)
            plot_end   = min(n_sites, buffer_start + buffer_len)

            x_slice = x_values[plot_start:plot_end]

            fig = go.Figure(layout=dict(
                title="1D Resistivity Profile",
                legend=dict(title_text="Site ID"),
            ))
            plot_data = df_layers_long[df_layers_long['site_id'].isin(x_slice)]
            colors = px.colors.qualitative.Plotly
            for color_index, (site_id, site_data) in enumerate(
                plot_data.groupby('site_id', sort=False)
            ):
                fig.add_trace(go.Scatter(
                    x=site_data["resistivity"],
                    y=site_data["depth"],
                    mode="lines",
                    name=str(site_id),
                    legendgroup=str(site_id),
                    line=dict(color=colors[color_index % len(colors)]),
                    hovertemplate=(
                        f"Site ID={site_id}<br>ρ [Ω·m]=%{{x}}<br>"
                        "depth=%{y}<extra></extra>"
                    ),
                ))
        else:
            fig = go.Figure(layout=dict(title="1D Resistivity Profile"))
            df_highlighted = df_layers_long[df_layers_long['site_id'] == self.highlighted]
            fig.add_trace(
                go.Scatter(
                    x=df_highlighted["resistivity"],
                    y=df_highlighted["depth"],
                    mode="lines",
                    line=dict(width=2, color='red'),
                    zorder=10,
                    name=f"Site {self.highlighted}"
                ), 
            )
            # fig.add_trace(
            #     go.Scatter(
            #         x=df_layers_long["resistivity"],
            #         y=df_layers_long["depth"],
            #         mode="lines",
            #         line=dict(color='gray'),
            #         name='All Sites'
            #     ), 
            # )



        # Reverse y-axis so depth increases downward
        # fig.update_yaxes(autorange="reversed")
        # fig.update_xaxes(type="log", range=[np.log10(self.settings.rho_min), np.log10(self.settings.rho_max)])
        fig.update_xaxes(title_text='Resistivity [Ω⋅m]',type='log',range=[0, 2.7],showline=True,mirror=True           )

        fig.update_yaxes(
            title_text='Depth [m]',
            range=[180, -0.5],  # depth increasing downward
            showline=True,
            mirror=True,
        )
        return fig        
    
@nosj
class ModelSectionSettings(PanelSettings):
    # the settings form shows them in this order, with these titles (as in the earlier version)
    x_axis: Literal['daytime', 'site_id'] = field(default='site_id', metadata={'title': 'x axis'})
    y_axis: Literal['depth', 'elevation'] = field(default='elevation', metadata={'title': 'y axis'})
    # colour range in the units shown: Ω·m for resistivity, mS/m for conductivity (converted when 'Show' changes,
    # app.convert_colour_limits); the colour bar shows the values
    vmin: float = field(default=1.0, metadata={'title': 'Colour scale min [Ω·m, or mS/m for conductivity]'})
    vmax: float = field(default=500., metadata={'title': 'Colour scale max [Ω·m, or mS/m for conductivity]'})
    quantity: Literal['resistivity', 'conductivity'] = field(default='resistivity', metadata={'title': 'Show'})
    reverse_colorscale: bool = field(default=False, metadata={'title': 'Reverse colour scale'})
    # colour bar labelled with log10 of the values instead of the values
    log_colorbar: bool = field(default=False, metadata={'title': 'Log colour bar'})
    bars: bool = field(default=True, metadata={'title': 'Show as bars'})
    # each bar this % of the section's length wide (squeezed where sites are closer), so short and long lines look
    # alike; 0: one site spacing
    bar_width_percent: float = field(default=2.5, metadata={'title': 'Bar width (% of section length)'})
    misfit: bool = field(default=True, metadata={'title': 'Misfit'})
    doi: bool = field(default=True, metadata={'title': 'DOI'})
    # cells below the DOI: drawn faded, or not at all
    doi_style: Literal['faded', 'hidden'] = field(default='faded', metadata={'title': 'Below DOI'})
    radius: float = field(default=100.0, metadata={'title': 'TEM radius [m]'})
    # boreholes within this distance [m] of the line (or of a site) are drawn in the section
    boreholes: bool = field(default=True, metadata={'title': 'Boreholes'})
    borehole_radius: float = field(default=100.0, metadata={'title': 'Borehole radius [m]'})

    def __getattribute__(self, name):
        x_axis = super().__getattribute__(name)
        if name == 'x_axis':
            if x_axis.lower().startswith('line'):
                line_id = int(float(x_axis.split(' ')[-1]))
                x_axis = f'_line_{line_id:0.0f}_x'        
        return x_axis



class ModelSection(Panel):
    highlighted: int = None
    buffer_len = 50
    buffer_start = 0
    buffer: SiteBuffer = None
    mean_res_interval: tuple = None
    zoom_to_buffer: bool = True   # False in Interpret
    def __init__(self, **kwargs):
        settings = kwargs.pop('settings', ModelSectionSettings(id='model_section'))
        settings.radius=100.
        super().__init__(id='model_section', settings=settings)
        for key, value in kwargs.items():
            setattr(self, key, value)



    def initialize(self):
        from __main__ import sesh
        options=['site_id', 'daytime']
        if sesh.lines is not None:
            line_id = np.unique(sesh.lines.line.values)
            options += [f'line {i:02d}' for i in line_id]
        return  html.Div([
                    html.Div(
                        [
                        dcc.Graph(
                        id=self.id,
                        figure=self.render(),
                        mathjax=True,
                        clear_on_unhover=True,
                        style={"height": "95%"}
                        ),
                        html.Div(
                            [
                                html.Div(
                                    [
                                        dbc.Label(
                                            "x-axis",
                                            html_for=self.id + "_axis",
                                            class_name="mb-0",
                                            style={"width": "70px", "textAlign": "right"},
                                        ),
                                        dbc.Select(
                                            id=self.id + "_axis",
                                            options=options,
                                            value="site_id",
                                            style={"width": "120px"},
                                        ),
                                    ],
                                    # kept as the state behind the x-axis title menu (assets/axismenu.js)
                                    style={"display": "none"},
                                ),
                                html.Div(
                                    [
                                        dbc.Label(
                                            "radius",
                                            html_for=self.id + "_radius",
                                            class_name="mb-0",
                                            style={"width": "70px", "textAlign": "right"},
                                        ),
                                        dbc.Input(
                                            id=self.id + "_radius",
                                            value=100.0,
                                            type="number",
                                            step=10.0,
                                            disabled=True,
                                            style={"width": "120px"},
                                        ),
                                    ],
                                    style={"display": "flex", "alignItems": "center", "gap": "8px"},
                                ),
                            ],
                            id=self.id + "_axis_controls",
                            style=self.axis_controls_style(False),
                        ),
                        ],
                        style={"position": "relative", "height": "100%"}
                    ),
                    gear_maker(self.id)],
                    style={'height': '100%'} 
                )
    
    def bar_width(self, df, x_axis):
        """bar width in x units: bar_width_percent of the section length (a line's length, else the x range of the
        sites), or None for one site spacing"""
        from __main__ import sesh
        percent = float(getattr(self.settings, 'bar_width_percent', 0) or 0)
        if percent <= 0:
            return None
        if x_axis.startswith('_line') and sesh.lines is not None:
            line_id = int(float(x_axis.split('_')[-2]))
            length = sesh.lines.loc[sesh.lines.line == line_id, 'total_length'].max()
        else:
            x = site_positions(df, x_axis).astype(float)
            length = np.ptp(x) if len(x) > 1 else 0.
        return percent / 100. * length if np.isfinite(length) and length > 0 else None

    def buffer_zoom(self):
        """zoom to the buffer window: always in QC; in Interpret (zoom_to_buffer False) not along a line, which is
        shown in full"""
        return self.zoom_to_buffer or not self.settings.x_axis.startswith('_line')

    def axis_controls_style(self, show):
        # the radius box only applies to lines, so it's only shown while the x-axis is a line
        return {
            "position": "absolute",
            "bottom": "12px",
            "left": "12px",
            "display": "flex" if show else "none",
            "flexDirection": "column",
            "gap": "8px",
            "zIndex": 1000,
            "backgroundColor": "rgba(255,255,255,0.85)",
            "padding": "6px 8px",
            "borderRadius": "6px",
        }

    def section_models(self):
        """the models shown: all, or (x-axis a line) those within radius of the line"""
        from __main__ import sesh
        x_axis = self.settings.x_axis
        if x_axis.startswith('_line'):
            if sesh.models is None or x_axis not in sesh.models.columns:
                return None
            return sesh.models.loc[np.abs(sesh.models[x_axis.replace('_x', '_y')]) < self.settings.radius]
        return self.dataframe

    def borehole_positions(self, df, x_axis):
        """{bh_id: x in the section} of the boreholes within borehole_radius: along a line their distance along it,
        otherwise the position of the nearest site"""
        from __main__ import sesh
        import boreholes
        bh = getattr(sesh, 'boreholes', None)
        if not self.settings.boreholes or bh is None or len(bh) == 0:
            return {}
        sites = boreholes.borehole_sites(bh)
        radius = float(self.settings.borehole_radius or 0)
        positions = {}
        if x_axis.startswith('_line'):
            from map import Profile
            line_id = int(float(x_axis.split('_')[-2]))
            line = sesh.lines[sesh.lines.line == line_id].sort_values('node')
            along, across = Profile(line['latitude'].values, line['longitude'].values)(sites['latitude'].values, sites['longitude'].values)
            for bh_id, a, c in zip(sites['bh_id'], along, across):
                if np.isfinite(c) and abs(c) <= radius:
                    positions[bh_id] = float(a)
            return positions
        site_x = site_positions(df, x_axis)
        for _, row in sites.iterrows():
            near = boreholes.nearest_sites(df, row, radius, n=1)
            if near and near[0][0] in site_x.index:
                positions[row['bh_id']] = site_x[near[0][0]]
        return positions

    def add_boreholes(self, fig, df, sec, x_axis, y_axis):
        from __main__ import sesh
        import boreholes
        positions = self.borehole_positions(df, x_axis)
        if not positions:
            return
        widths = (sec['sites']['right'] - sec['sites']['left']).to_numpy(float)
        width = 0.6 * np.median(widths) if len(widths) else 1.0
        # wide enough to see and hover where the sites are dense: at least 1.2% of the section
        span = float(sec['x_edges'][-1] - sec['x_edges'][0]) if len(sec['x_edges']) > 1 else 0.
        width = max(width, 0.012 * span)
        traces, labels = boreholes.section_traces(sesh.boreholes, boreholes.rock_colors(sesh.boreholes), positions, width, y_axis)
        for trace in traces:
            fig.add_trace(trace)
        for label in labels:
            fig.add_annotation(**label)

    def axis_menus(self):
        return {'x': section_x_menu(),
                'y': axis_menu({'type': f'settings-{self.id}', 'key': 'y_axis'}, ['depth', 'elevation'], self.settings.y_axis)}

    def render(self):
        if self.dataframe is None: return self.empty_render()
        from __main__ import sesh
        x_axis, y_axis = self.settings.x_axis, self.settings.y_axis
        df = self.section_models()
        if df is None or len(site_positions(df, x_axis)) == 0:
            self._site_buffer_site_x = pd.Series(dtype=float)
            fig = self.message_render(f'No models within {self.settings.radius:g} m of {axis_label(x_axis)}'
                                      if x_axis.startswith('_line') else 'No models')
            fig.update_layout(xaxis_title=axis_title(x_axis)+' ▾', yaxis_title=axis_title(y_axis)+' ▾', meta={'menus': self.axis_menus()})
            self._site_buffer_static_shapes = site_buffer_static_shapes(fig)
            return fig

        sec = section_grid(df, x_axis, y_axis, bars=self.settings.bars, bar_width=self.bar_width(df, x_axis))
        site_misfit = misfit_by_site(df, sesh.site)
        colorbar = section_colorbar(self.settings)
        z = section_values(sec['res'], self.settings.quantity)
        zmin, zmax = colour_range(self.settings)
        fig = go.Figure()
        common = dict(x=sec['x_edges'], y=sec['y_edges'], zmin=zmin, zmax=zmax, colorscale=RESISTIVITY_COLORSCALE,
                      reversescale=self.settings.reverse_colorscale, zsmooth=False, hoverongaps=False,
                      hoverlabel=dict(bgcolor='white', bordercolor='#555', font=dict(color='black')))
        unit = 'mS/m' if self.settings.quantity == 'conductivity' else 'Ω·m'
        value = np.where(np.isfinite(sec['res']), 1000. / sec['res'], np.nan) if self.settings.quantity == 'conductivity' else sec['res']
        hover = (f"<b>Site %{{customdata[0]}}</b><br>{y_axis.capitalize()}: %{{y:.1f}} m<br>"
                 f"{self.settings.quantity.capitalize()}: %{{customdata[1]:.3g}} {unit}<extra></extra>")
        customdata = np.dstack([np.broadcast_to(sec['site_of_column'][None, :], z.shape), value])
        if self.settings.doi:
            above = np.where(sec['below_doi'], np.nan, z)
            fig.add_trace(go.Heatmap(z=above, customdata=customdata, hovertemplate=hover, colorbar=colorbar, name='Model', **common))
            if self.settings.doi_style == 'faded':
                fig.add_trace(go.Heatmap(z=np.where(sec['below_doi'], z, np.nan), opacity=0.3, showscale=False,
                                         customdata=customdata, hovertemplate=hover.replace('<extra>', ' (below DOI)<extra>'),
                                         name='Below DOI', **common))
        else:
            fig.add_trace(go.Heatmap(z=z, customdata=customdata, hovertemplate=hover, colorbar=colorbar, name='Model', **common))

        sites = sec['sites']
        if self.settings.doi:
            # the DOI as a line, so it shows where the blanking starts
            fig.add_trace(go.Scatter(x=sec['step_x'], y=sec['step_y'], mode='lines', name='DOI',
                                     line=dict(color='black', width=1, dash='dash'), connectgaps=False, hoverinfo='skip'))
        if self.settings.misfit:
            misfit = site_misfit.reindex(sites.index).values
            fig.add_trace(go.Scatter(x=sites['x'], y=np.minimum(misfit, 7.95), mode='lines', name='Misfit', yaxis='y2',
                                     line=dict(color='black', width=2), customdata=np.column_stack([sites.index, misfit]),
                                     hovertemplate='site %{customdata[0]}: misfit %{customdata[1]:.2f}<extra></extra>'))
            fig.update_layout(yaxis2=dict(title=dict(text=axis_title('misfit'), standoff=10), overlaying='y', side='right',
                                          showgrid=False, range=[0, 8], fixedrange=True))

        # x: the whole line, else the data; the buffer window (QC) zooms in further below
        if x_axis.startswith('_line'):
            line_id = int(float(x_axis.split('_')[-2]))
            x_range = [0, sesh.lines[sesh.lines.line == line_id].total_length.max()]
        else:
            x_range = [sec['x_edges'][0], sec['x_edges'][-1]]
        fig.update_xaxes(range=x_range, autorange=False)
        site_x = site_positions(df, x_axis)
        self._site_buffer_site_x = site_x
        self.add_boreholes(fig, df, sec, x_axis, y_axis)
        # the buffer window from QC; in Interpret a line is shown in full
        apply_site_buffer(fig, site_x, self.buffer, self.buffer_zoom())

        # y: always set explicitly (depth down, elevation up), down to a little below the deepest DOI
        fig.update_layout(yaxis_range=sec['y_range'], yaxis_autorange=False)   # not update_yaxes: that also sets the misfit axis
        if self.mean_res_interval is not None and self.mean_res_interval[0] == y_axis:
            _, top, bot = self.mean_res_interval
            fig.add_hrect(y0=top, y1=bot, fillcolor='rgba(255,255,255,0.25)', line_color='rgba(255,255,255,0.8)',
                          line_width=1, layer='above')
        fig.update_layout(
            xaxis_title=axis_title(x_axis)+' ▾', yaxis_title=axis_title(y_axis)+' ▾',
            xaxis=dict(title_standoff=4, showline=True, mirror=True), yaxis=dict(showline=True, mirror=True),
            # the colour bar sits under the x axis title (see section_colorbar)
            margin=dict(l=75, r=200, t=32 if any(a.text and a.text.startswith('<b>') for a in fig.layout.annotations) else 10,
                        b=105, autoexpand=False),   # room above for the borehole names
            legend=dict(x=1.05, y=0.2, xanchor='left', yanchor='top', bgcolor='rgba(255,255,255,0.8)'),
            # only what is under the pointer gets a label: the model cell (site, depth, value), a borehole layer, or
            # the misfit line when close to it ('x' gave every trace at that x a label, crowding out the model)
            hovermode='closest', hoverdistance=8, barmode='overlay',
            # keeps the user's zoom when the section is redrawn for something else (mean-res depth on the map,
            # colours...); a new buffer window or axis still sets the range
            uirevision=f'{x_axis}-{y_axis}-{"window" if self.buffer_zoom() else "all"}',
            meta={**site_lookup(df, x_axis), 'menus': self.axis_menus()},
        )
        if x_axis == 'daytime':
            fig.update_xaxes(tickformat='d')
        self._site_buffer_static_shapes = site_buffer_static_shapes(fig)
        return fig
    def add_callbacks(self, app):
        super().add_callbacks(app)

        @app.callback(
            Output(self.id+'_radius', 'disabled'),
            Output(self.id+'_axis_controls', 'style'),
            Output({'type': f'settings-{self.id}', 'key': 'x_axis'}, 'value'),
            Input(self.id+'_axis', 'value'),
            prevent_initial_call=True
        )
        def update_xaxis(x_axis):
            disabled=True
            if x_axis.startswith('line'):
                disabled = False
            self.settings.x_axis=x_axis
            return disabled, self.axis_controls_style(not disabled), x_axis
    
        @app.callback(
            Output({'type': f'settings-{self.id}', 'key': 'radius'}, 'value'),
            Input(self.id+'_radius', 'value'),
            prevent_initial_call=True
        )
        def update_radius(radius):
            if radius is None or radius == '' or float(radius) <= 0:
                raise PreventUpdate   # emptied or still being typed: keep the radius
            self.settings.radius = float(radius)
            return self.settings.radius

        @app.callback(
            self.output,
            Input('map_mean_res', 'value'),
            Input('map_plot_by', 'value'),
            prevent_initial_call=True
        )
        def update_depth_indicator(mean_res_value, plot_by):
            if plot_by != 'mean-res':
                self.mean_res_interval = None
            else:
                self.mean_res_interval = parse_mean_res(mean_res_value)
            return self.render()


if __name__ == "__main__":

    m1 = ModelSectionSettings('setting_mod')
    m1.x_axis = 'Line 1'
    m1.__post_init__()
    print(m1.x_axis)