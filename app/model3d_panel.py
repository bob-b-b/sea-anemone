"""
3D view (Interpret tab): each site's resistivity model as a column of boxes at its UTM position, with boreholes,
the map's mean resistivity layer and, optionally, the satellite image underneath. Same colours as the model section
(range, conductivity, reversed scale) unless changed in its own settings.
"""
from basepanel import *
from dataclasses import field
import io
import math
import numpy as np
import pandas as pd
import plotly.graph_objects as go
import utm

from model import colour_range, colourbar_ticks, colour_title, section_values


@nosj
class Model3DSettings(PanelSettings):
    # colour range, reversal and log colour bar follow the model section's settings
    z: Literal['elevation', 'depth'] = field(default='elevation', metadata={'title': 'Vertical axis'})
    quantity: Literal['as model section', 'resistivity', 'conductivity'] = field(
        default='as model section', metadata={'title': 'Show'})
    # 0: automatic, so the models' depth is about a quarter of the survey's width (at 1:1 a survey several km wide
    # turns 100-200 m deep models into a flat sheet)
    vertical_exaggeration: float = field(default=0.0, metadata={'title': 'Vertical exaggeration (0: automatic)'})
    # half the width of a model column [m]; 0: from the site spacing
    column_half_width: float = field(default=0.0, metadata={'title': 'Model column half-width [m] (0: automatic)'})
    hide_below_doi: bool = field(default=True, metadata={'title': 'Hide layers below DOI'})
    below_doi_opacity: float = field(default=0.15, metadata={'title': 'Below-DOI opacity (0-1)'})
    show_boreholes: bool = field(default=True, metadata={'title': 'Show boreholes'})
    show_site_markers: bool = field(default=False, metadata={'title': 'Show site markers'})
    show_mean_res_layer: bool = field(default=False, metadata={'title': 'Show mean res layer (map interval)'})
    show_satellite_map: bool = field(default=False, metadata={'title': 'Show satellite map'})
    satellite_map_zoom: int = field(default=15, metadata={'title': 'Satellite map detail (zoom)'})
    # moves the image up (+) or down (-) from the lowest site, in metres of elevation (scaled with the exaggeration)
    satellite_map_height_offset: float = field(default=0.0, metadata={'title': 'Satellite map height offset [m]'})
    satellite_map_resolution: int = field(default=400, metadata={'title': 'Satellite map resolution [px]'})
    show_legend: bool = field(default=False, metadata={'title': 'Show legend'})


class Model3D(Panel):
    highlighted = None
    _texture_cache = None

    _TILE_URL = 'https://mt1.google.com/vt/lyrs=s&x={x}&y={y}&z={z}'
    _TILE_SIZE = 256
    _MAX_TILES = 128
    _TEXTURE_PIXELS = 400

    def __init__(self, **kwargs):
        settings = kwargs.pop('settings', Model3DSettings(id='model_3d'))
        super().__init__(id='model_3d', settings=settings)
        self._texture_cache = {}
        self.dataframe = None
        for key, value in kwargs.items():
            setattr(self, key, value)

    def colour_settings(self):
        """colours as in the model section (range, reversed, log colour bar), resistivity or conductivity as chosen
        here"""
        from __main__ import mod2
        from types import SimpleNamespace
        section = mod2.settings
        quantity = self.settings.quantity if self.settings.quantity in ('resistivity', 'conductivity') else \
            getattr(section, 'quantity', 'resistivity')
        from model import colour_limits
        # the section's limits are in its own units: convert them when this view shows the other quantity
        vmin, vmax = colour_limits(section, quantity)
        return SimpleNamespace(vmin=vmin, vmax=vmax, quantity=quantity,
                               reverse_colorscale=getattr(section, 'reverse_colorscale', False),
                               log_colorbar=getattr(section, 'log_colorbar', False))

    @staticmethod
    def project(lat, lon, zone=None):
        lat, lon = np.asarray(lat, float), np.asarray(lon, float)
        x, y = np.full(len(lat), np.nan), np.full(len(lat), np.nan)
        ok = np.isfinite(lat) & np.isfinite(lon)
        if ok.any():
            if zone is None:
                zone = utm.from_latlon(float(lat[ok].mean()), float(lon[ok].mean()))[2:]
            x[ok], y[ok], _, _ = utm.from_latlon(lat[ok], lon[ok], force_zone_number=zone[0], force_zone_letter=zone[1])
        return x, y

    def render(self):
        from __main__ import sesh
        if self.dataframe is None or self.dataframe.empty:
            return self.message_render('No inversion results yet')
        s = self.settings
        colours = self.colour_settings()
        df = self.dataframe.dropna(subset=['latitude', 'longitude', 'resistivity']).copy()
        if df.empty:
            return self.message_render('No model positions')
        self._zone = utm.from_latlon(float(df['latitude'].mean()), float(df['longitude'].mean()))[2:]
        df['_x'], df['_y'] = self.project(df['latitude'].values, df['longitude'].values, self._zone)
        ve = float(s.vertical_exaggeration or 0.)
        if ve <= 0:
            width = max(np.ptp(df['_x']), np.ptp(df['_y']), 1.)
            depth = (df['doi'] if 'doi' in df.columns and s.hide_below_doi else df['bottom_depth']).max()
            raw = max(1., 0.25 * width / max(depth, 1.))
            ve = min([m * 10 ** e for e in range(0, 4) for m in (1, 2, 5)], key=lambda v: abs(np.log(v / raw)))
        self._ve = ve
        surface = df['elevation'].fillna(0) if s.z == 'elevation' else 0.
        df['_zt'] = surface - df['top_depth'] * ve
        df['_zb'] = surface - df['bottom_depth'] * ve
        below = (df['top_depth'] >= df['doi']) if 'doi' in df.columns else pd.Series(False, index=df.index)

        half = float(s.column_half_width or 0)
        if half <= 0:
            xy = df.groupby('site_id')[['_x', '_y']].first().to_numpy()
            if len(xy) > 1:
                from scipy.spatial import cKDTree
                nn = cKDTree(xy).query(xy, k=2)[0][:, 1]
                half = max(0.4 * np.median(nn[nn > 0]) if (nn > 0).any() else 2., 0.5)
            else:
                half = 2.
        self._half = half

        fig = go.Figure()
        if s.show_satellite_map:
            trace = self.satellite_trace(df, s.z)
            if trace is not None:
                fig.add_trace(trace)
        if s.show_mean_res_layer:
            trace = self.mean_res_trace(df, s.z, ve, colours)
            if trace is not None:
                fig.add_trace(trace)
        zmin, zmax = colour_range(colours)
        if (~below).any():
            fig.add_trace(self.boxes(df[~below], half, colours, zmin, zmax, showscale=True))
        if below.any() and not s.hide_below_doi:
            fig.add_trace(self.boxes(df[below], half, colours, zmin, zmax, showscale=False, opacity=float(s.below_doi_opacity)))

        tops = df.sort_values('top_depth').groupby('site_id').first()
        if s.show_site_markers:
            fig.add_trace(go.Scatter3d(x=tops['_x'], y=tops['_y'], z=tops['_zt'], mode='markers', name='Sites',
                                       marker=dict(size=2, color='black'), customdata=tops.index.values,
                                       hovertemplate='site %{customdata}<extra></extra>', showlegend=False))
        selected = [self.highlighted] if self.highlighted is not None else list(getattr(self, 'selected', []) or [])
        for site_id in selected:
            if site_id in tops.index:
                self.add_cage(fig, df[df['site_id'] == site_id], half)
        if s.show_boreholes and getattr(sesh, 'boreholes', None) is not None and len(sesh.boreholes):
            self.add_boreholes(fig, sesh.boreholes, s.z, ve, bounds=(df['_x'].min(), df['_x'].max(), df['_y'].min(), df['_y'].max()))

        fig.update_layout(
            scene=dict(xaxis_title='Easting [m]', yaxis_title='Northing [m]',
                       zaxis_title=('Elevation [m]' if s.z == 'elevation' else 'Depth [m]') + (f' (×{ve:g})' if ve != 1 else ''),
                       aspectmode='data', xaxis=dict(tickformat='d'), yaxis=dict(tickformat='d')),
            margin=dict(l=0, r=0, t=30, b=0), title=dict(text='3D model', x=0.01, y=0.98),
            showlegend=bool(s.show_legend), legend=dict(x=0.01, y=0.95),
            uirevision='model_3d',   # keeps the camera when the figure is redrawn
            # site positions, so hovering the view moves the map's hover marker (map_hover_js in app.py)
            meta={'site_id': tops.index.tolist(), 'site_ux': tops['_x'].round(1).tolist(), 'site_uy': tops['_y'].round(1).tolist()},
        )
        return fig

    def boxes(self, df, half, colours, zmin, zmax, showscale=True, opacity=1.0):
        """one Mesh3d holding a box per model layer (8 corners, 12 triangles each)"""
        n = len(df)
        x0, x1 = df['_x'].values - half, df['_x'].values + half
        y0, y1 = df['_y'].values - half, df['_y'].values + half
        zt, zb = df['_zt'].values, df['_zb'].values
        vx, vy, vz = np.empty(n * 8), np.empty(n * 8), np.empty(n * 8)
        for k, (xs, ys, zs) in enumerate([(x0, y0, zt), (x1, y0, zt), (x1, y1, zt), (x0, y1, zt),
                                          (x0, y0, zb), (x1, y0, zb), (x1, y1, zb), (x0, y1, zb)]):
            vx[k::8], vy[k::8], vz[k::8] = xs, ys, zs
        value = section_values(df['resistivity'].values, getattr(colours, 'quantity', 'resistivity'))
        faces = np.array([[0, 1, 2], [0, 2, 3], [4, 6, 5], [4, 7, 6], [0, 4, 5], [0, 5, 1],
                          [1, 5, 6], [1, 6, 2], [2, 6, 7], [2, 7, 3], [3, 7, 4], [3, 4, 0]])
        faces = (faces[None] + (np.arange(n) * 8)[:, None, None]).reshape(-1, 3)
        conductivity = getattr(colours, 'quantity', 'resistivity') == 'conductivity'
        hover = [f'site {s}<br>{t:.1f}-{b:.1f} m depth<br>' + (f'σ = {1000. / r:.3g} mS/m' if conductivity else f'ρ = {r:.1f} Ω·m')
                 for s, t, b, r in zip(df['site_id'], df['top_depth'], df['bottom_depth'], df['resistivity'])]
        return go.Mesh3d(x=vx, y=vy, z=vz, i=faces[:, 0], j=faces[:, 1], k=faces[:, 2], intensity=np.repeat(value, 8),
                         intensitymode='vertex', colorscale=RESISTIVITY_COLORSCALE, reversescale=bool(getattr(colours, 'reverse_colorscale', False)),
                         cmin=zmin, cmax=zmax, showscale=showscale, opacity=opacity, flatshading=True,
                         lighting=dict(ambient=1.0, diffuse=0.0, specular=0.0), hovertext=np.repeat(hover, 8), hoverinfo='text',
                         colorbar=dict(title=dict(text=colour_title(colours), side='right'), len=0.6, x=1.0, **colourbar_ticks(colours, zmin, zmax)),
                         name='Model', showlegend=False)

    def add_cage(self, fig, site, half):
        """outline of a selected site's column (a line through a solid box would be hidden inside it)"""
        w = half * 1.2
        hx, hy = site['_x'].iloc[0], site['_y'].iloc[0]
        top, bottom = site['_zt'].max(), site['_zb'].min()
        xs, ys, zs = [], [], []
        for cx, cy in [(hx - w, hy - w), (hx + w, hy - w), (hx + w, hy + w), (hx - w, hy + w)]:
            xs += [cx, cx, None]; ys += [cy, cy, None]; zs += [top, bottom, None]
        fig.add_trace(go.Scatter3d(x=xs, y=ys, z=zs, mode='lines', line=dict(color='black', width=6),
                                   hoverinfo='skip', showlegend=False, name='selected'))

    def add_boreholes(self, fig, bh, z_mode, ve, bounds=None):
        import boreholes
        colors = boreholes.rock_colors(bh)
        sites = boreholes.borehole_sites(bh)
        x, y = self.project(sites['latitude'].values, sites['longitude'].values, self._zone)
        seen = set()
        for (_, site), bx, by in zip(sites.iterrows(), x, y):
            if bounds is not None:   # only boreholes among the models shown (others would stretch the scene)
                x0, x1, y0, y1 = bounds
                pad = 0.1 * max(x1 - x0, y1 - y0) + 200
                if not (x0 - pad <= bx <= x1 + pad and y0 - pad <= by <= y1 + pad):
                    continue
            layers = bh[bh['bh_id'] == site['bh_id']]
            surface = site['elevation'] if z_mode == 'elevation' else 0.
            for _, layer in layers.iterrows():
                rock = layer['description']
                fig.add_trace(go.Scatter3d(
                    x=[bx, bx], y=[by, by], z=[surface - layer['top'] * ve, surface - layer['bottom'] * ve], mode='lines',
                    line=dict(color=colors.get(rock, 'lightgrey'), width=14), name=rock, legendgroup=rock,
                    showlegend=rock not in seen, hoverinfo='text',
                    hovertext=f"borehole {site['bh_id']}<br>{layer['top']:g}-{layer['bottom']:g} m: {rock}"))
                seen.add(rock)
            fig.add_trace(go.Scatter3d(x=[bx], y=[by], z=[surface], mode='text', text=[str(site['bh_id'])],
                                       textposition='top center', showlegend=False, hoverinfo='skip'))

    def mean_res_trace(self, df, z_mode, ve, colours):
        """the map's current mean resistivity interval as a flat layer at that depth"""
        from __main__ import sesh, m1
        from map import mean_res, Grid
        from scipy.spatial import Delaunay
        kind, top, bot = parse_mean_res(m1.settings.mean_res)
        values = mean_res(sesh.models, kind, top, bot)
        sites = df.groupby('site_id')[['latitude', 'longitude', 'elevation']].first().reindex(values.index).dropna(subset=['latitude'])
        if len(sites) < 3:
            return None
        grid = Grid(sites['latitude'].values, sites['longitude'].values)
        z = grid.grid_values(section_values(values.reindex(sites.index).values, getattr(colours, 'quantity', 'resistivity')))
        x, y = self.project(grid.mesh_points[:, 1], grid.mesh_points[:, 0], self._zone)
        ok = np.isfinite(z)
        if ok.sum() < 3:
            return None
        x, y, z = x[ok], y[ok], z[ok]
        tri = Delaunay(np.column_stack([x, y])).simplices
        p = np.column_stack([x, y])
        edge = lambda a, b: np.linalg.norm(p[tri[:, a]] - p[tri[:, b]], axis=1)
        tri = tri[(edge(0, 1) <= 2 * grid.pixel_size) & (edge(1, 2) <= 2 * grid.pixel_size) & (edge(2, 0) <= 2 * grid.pixel_size)]
        if not len(tri):
            return None
        surface = sites['elevation'].median()
        depth = (top + bot) / 2 if kind == 'depth' else surface - (top + bot) / 2
        level = surface - depth * ve if z_mode == 'elevation' else -depth * ve
        zmin, zmax = colour_range(colours)
        return go.Mesh3d(x=x, y=y, z=np.full(len(x), level), i=tri[:, 0], j=tri[:, 1], k=tri[:, 2], intensity=z,
                         colorscale=RESISTIVITY_COLORSCALE, reversescale=bool(getattr(colours, 'reverse_colorscale', False)), cmin=zmin, cmax=zmax,
                         showscale=False, flatshading=True, lighting=dict(ambient=1.0, diffuse=0.0, specular=0.0),
                         hoverinfo='skip', name='mean res', opacity=0.9)

    def satellite_trace(self, df, z_mode):
        """the satellite tiles under the survey as a coloured flat surface (plotly 3D has no image textures)"""
        lat0, lat1 = df['latitude'].min(), df['latitude'].max()
        lon0, lon1 = df['longitude'].min(), df['longitude'].max()
        pad_lat, pad_lon = max((lat1 - lat0) * 0.15, 0.001), max((lon1 - lon0) * 0.15, 0.001)
        pixels = int(min(max(float(self.settings.satellite_map_resolution or 400), 50), 800))   # capped: the browser
        key = (round(lat0, 4), round(lat1, 4), round(lon0, 4), round(lon1, 4), int(self.settings.satellite_map_zoom), pixels)
        if key not in self._texture_cache:
            texture = self.texture(lat0 - pad_lat, lat1 + pad_lat, lon0 - pad_lon, lon1 + pad_lon, key[-2], pixels)
            if texture is None:
                return None
            self._texture_cache = {key: texture}
        xs, ys, idx, colorscale = self._texture_cache[key]
        level = df['elevation'].min() if z_mode == 'elevation' else 0.
        level += float(self.settings.satellite_map_height_offset or 0.) * getattr(self, '_ve', 1.)
        return go.Surface(x=xs, y=ys, z=np.full((len(ys), len(xs)), level), surfacecolor=idx, colorscale=colorscale,
                          cmin=0, cmax=255, showscale=False, hoverinfo='skip', lighting=dict(ambient=1.0, diffuse=0.0, specular=0.0),
                          name='satellite', showlegend=False)

    def texture(self, lat0, lat1, lon0, lon1, zoom, pixels=None):
        import requests
        from PIL import Image

        def tile(lat, lon, z):
            n = 2.0 ** z
            return int((lon + 180.0) / 360.0 * n), int((1.0 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2.0 * n)

        def corner(xt, yt, z):
            n = 2.0 ** z
            return math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * yt / n)))), xt / n * 360.0 - 180.0

        (x0, y0), (x1, y1) = tile(lat1, lon0, zoom), tile(lat0, lon1, zoom)
        while (x1 - x0 + 1) * (y1 - y0 + 1) > self._MAX_TILES and zoom > 1:
            zoom -= 1
            (x0, y0), (x1, y1) = tile(lat1, lon0, zoom), tile(lat0, lon1, zoom)
        image = Image.new('RGB', ((x1 - x0 + 1) * self._TILE_SIZE, (y1 - y0 + 1) * self._TILE_SIZE), 'white')
        got = False
        for i, xt in enumerate(range(x0, x1 + 1)):
            for j, yt in enumerate(range(y0, y1 + 1)):
                try:
                    r = requests.get(self._TILE_URL.format(x=xt, y=yt, z=zoom), headers={'User-Agent': 'Mozilla/5.0'}, timeout=5)
                    r.raise_for_status()
                    image.paste(Image.open(io.BytesIO(r.content)).convert('RGB'), (i * self._TILE_SIZE, j * self._TILE_SIZE))
                    got = True
                except Exception:
                    continue
        if not got:
            return None
        w = min(pixels or self._TEXTURE_PIXELS, image.width)
        small = image.resize((w, max(1, round(w * image.height / image.width)))).convert('P', palette=Image.ADAPTIVE, colors=256)
        palette = small.getpalette()[:768]
        colorscale = [[i / 255., f'rgb({palette[3*i]},{palette[3*i+1]},{palette[3*i+2]})'] for i in range(256)]
        nw, se = corner(x0, y0, zoom), corner(x1 + 1, y1 + 1, zoom)
        xs_utm, ys_utm = self.project([nw[0], se[0]], [nw[1], se[1]], self._zone)
        idx = np.array(small)
        return np.linspace(min(xs_utm), max(xs_utm), idx.shape[1]), np.linspace(max(ys_utm), min(ys_utm), idx.shape[0]), idx, colorscale
