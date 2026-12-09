"""
QC report (.docx): 3D view, line profiles, survey overview, enabled/disabled sites, misfit, DOI and mean resistivity
maps. Every figure comes from the same Map / ModelSection / Model3D render() the app shows, on private copies of
those panels (so the live panels are never changed), with map decorations added for print: north arrow, scale bar
and UTM coordinates along the edges. Shared by the Report tab's preview (build_report_items) and the report file
(generate_report).

Figures are rendered to PNG with kaleido in batches: kaleido has a fixed start-up cost per call, and a report can
hold dozens of maps.
"""
import asyncio
import copy
import math
import os
import shutil
import tempfile
import numpy as np
import plotly.graph_objects as go
import plotly.io as pio
from basepanel import parse_mean_res, RESISTIVITY_COLORSCALE
from map import mean_res

REPORT_MARKERSIZE = 8
REPORT_IMG_WIDTH = 1200
REPORT_IMG_HEIGHT = 800
REPORT_IMG_SCALE = 1
PROFILE_IMG_WIDTH = REPORT_IMG_WIDTH
PROFILE_IMG_HEIGHT = 560          # section incl. its colour bar
MODEL_3D_IMG_WIDTH = REPORT_IMG_WIDTH
MODEL_3D_IMG_HEIGHT = 700

# room for the UTM labels along the top/left edge, and (bottom) for a colour bar
COLORBAR_MARGIN_PX = 60
MAP_MARGIN = dict(l=55, r=15, t=32, b=15)
MAP_MARGIN_COLORBAR = dict(l=55, r=15, t=32, b=COLORBAR_MARGIN_PX)
MAP_PLOT_WIDTH = REPORT_IMG_WIDTH - MAP_MARGIN['l'] - MAP_MARGIN['r']
MAP_PLOT_HEIGHT = REPORT_IMG_HEIGHT - MAP_MARGIN['t'] - MAP_MARGIN['b']
MAP_PLOT_HEIGHT_COLORBAR = REPORT_IMG_HEIGHT - MAP_MARGIN_COLORBAR['t'] - MAP_MARGIN_COLORBAR['b']
# the scale bar sits on the map, in a strip along the bottom that the fitted view keeps free of sites
SCALE_ZONE_FRAC = 0.14
BOTTOM_RESERVE_FRAC = 0.25
REPORT_GRID_BUFFER_PIXEL = 6
FLUSH_CHUNK_SIZE = 15

REPORT_SECTIONS = [
    ('model_3d', '3D model view'),
    ('lines', 'Line profiles'),
    ('overview', 'Survey overview'),
    ('enabled_disabled', 'Enabled/disabled sites'),
    ('misfit', 'Data residual (misfit)'),
    ('doi', 'Depth of investigation'),
    ('mean_res', 'Mean resistivity maps'),
]
REPORT_DEFAULTS = {'sections': [key for key, _ in REPORT_SECTIONS], 'markersize': REPORT_MARKERSIZE, 'zoom_offset': 0.0}

# read by the progress display while generate_report runs (it blocks its own request thread only)
REPORT_PROGRESS = {'current': 0, 'total': 0, 'label': '', 'done': True, 'error': None}

_COMPASS = ['North', 'North-East', 'East', 'South-East', 'South', 'South-West', 'West', 'North-West']
MAPLIBRE_TILE_SIZE = 512   # MapLibre's zoom 0 is the world in one 512 px tile


def clean_for_export(fig):
    """drop the on-screen controls: the ▾ of the title menus and the 'colour by' menu annotation"""
    fig = go.Figure(fig)
    fig.layout.annotations = [a for a in (fig.layout.annotations or []) if not str(a.name or '').startswith('menu:')]
    def strip(text):
        return text.replace(' ▾', '').replace('▾', '') if isinstance(text, str) else text
    for axis in [k for k in fig.layout.to_plotly_json() if k.startswith(('xaxis', 'yaxis'))]:
        title = fig.layout[axis].title
        if title is not None and title.text:
            title.text = strip(title.text)
    for trace in fig.data:
        if getattr(trace, 'colorbar', None) is not None and trace.colorbar.title is not None and trace.colorbar.title.text:
            trace.colorbar.title.text = strip(trace.colorbar.title.text)
    if fig.layout.coloraxis.colorbar.title.text:
        fig.layout.coloraxis.colorbar.title.text = strip(fig.layout.coloraxis.colorbar.title.text)
    fig.layout.meta = None
    return fig


# ---------------------------------------------------------------- map framing and decorations

def _merc_y(lat):
    lat = max(min(lat, 89.9), -89.9)
    return math.log(math.tan(math.pi / 4 + math.radians(lat) / 2))


def _merc_y_inv(y):
    return math.degrees(2 * math.atan(math.exp(y)) - math.pi / 2)


def _fit_view(lat, lon, has_colorbar=False, zoom_offset=0.0, padding=0.08,
              plot_width=None, plot_height=None, bottom_reserve=None,
              pad_lon=None, pad_top=None):
    """{'map.center', 'map.zoom'} fitting the points, with room at the bottom for the scale bar; zoom_offset > 0
    zooms in, < 0 out. plot_width/plot_height: the actual map plot area in px (defaults to the report's 1200x800).
    bottom_reserve: extra room at the bottom as a fraction of the lat span (default BOTTOM_RESERVE_FRAC).
    pad_lon: horizontal padding fraction (left/right), pad_top: extra top padding fraction (both default to `padding`)."""
    lat0, lat1, lon0, lon1 = float(np.min(lat)), float(np.max(lat)), float(np.min(lon)), float(np.max(lon))
    pw = plot_width if plot_width is not None else MAP_PLOT_WIDTH
    ph = plot_height if plot_height is not None else (MAP_PLOT_HEIGHT_COLORBAR if has_colorbar else MAP_PLOT_HEIGHT)
    br = bottom_reserve if bottom_reserve is not None else BOTTOM_RESERVE_FRAC
    pl = pad_lon if pad_lon is not None else padding
    pt = pad_top if pad_top is not None else padding
    lon_span = max(abs(lon1 - lon0), 1e-6) * (1 + 2 * pl)
    m0, m1 = _merc_y(lat0), _merc_y(lat1)
    m_span = max(m1 - m0, 1e-6)
    top, bottom = m1 + pt * m_span, m0 - (padding + br) * m_span
    zoom = min(math.log2(pw * 360.0 / (lon_span * MAPLIBRE_TILE_SIZE)),
               math.log2(ph * 2 * math.pi / ((top - bottom) * MAPLIBRE_TILE_SIZE)))
    zoom = float(np.clip(np.clip(zoom, 2, 18) + (zoom_offset or 0.), 1, 20))
    return {'map.center': {'lat': _merc_y_inv((top + bottom) / 2), 'lon': (lon0 + lon1) / 2}, 'map.zoom': zoom}


def _viewport_bounds(view, width, height):
    world = MAPLIBRE_TILE_SIZE * 2 ** view['map.zoom']
    clat, clon = view['map.center']['lat'], view['map.center']['lon']
    lon0, lon1 = clon - width / 2 * 360 / world, clon + width / 2 * 360 / world
    cy = _merc_y(clat)
    return (_merc_y_inv(cy - height / 2 * 2 * math.pi / world), _merc_y_inv(cy + height / 2 * 2 * math.pi / world), lon0, lon1)


def _nice_length(target):
    magnitude = 10 ** math.floor(math.log10(max(target, 1e-9)))
    for mult in (1, 2, 5, 10):
        if mult * magnitude >= target:
            return float(mult * magnitude)
    return float(10 * magnitude)


def _outlined_text(fig, text, x, y, size, xref='paper', yref='paper', xanchor='center', yanchor='bottom',
                   color='white', outline='black', weight=1.5, xshift=0, yshift=0, textangle=0):
    """text with a contrasting outline: the same text drawn in `outline` colour at small pixel offsets behind
    the `color` copy (plotly annotations have no text-stroke, so the outline is faked with duplicates)."""
    for dx, dy in ((-weight, 0), (weight, 0), (0, -weight), (0, weight)):
        fig.add_annotation(text=text, x=x, y=y, xref=xref, yref=yref, showarrow=False,
                           font=dict(size=size, color=outline), xanchor=xanchor, yanchor=yanchor,
                           xshift=xshift + dx, yshift=yshift + dy, textangle=textangle)
    fig.add_annotation(text=text, x=x, y=y, xref=xref, yref=yref, showarrow=False,
                       font=dict(size=size, color=color), xanchor=xanchor, yanchor=yanchor,
                       xshift=xshift, yshift=yshift, textangle=textangle)


def _lonlat_to_paper(view, plot_w, plot_h, lon, lat):
    """paper-fraction (x, y) of a lon/lat in a scattermap view, for placing annotations on the map"""
    lat0, lat1, lon0, lon1 = _viewport_bounds(view, plot_w, plot_h)
    fx = (lon - lon0) / max(lon1 - lon0, 1e-12)
    y0m, y1m = _merc_y(lat0), _merc_y(lat1)
    fy = (_merc_y(lat) - y0m) / max(y1m - y0m, 1e-12)
    return fx, fy


def add_map_decorations(fig, view, has_colorbar=False, n_xticks=8, n_yticks=5,
                        scale_frac=0.25, scale_zone_frac=None, label_angle=-90, compact_scale=False,
                        north_style='n_arrow', plot_width=None, plot_height=None, round_grid=False, minimal=False):
    """north arrow, scale bar (on the map, in the strip _fit_view keeps free) and UTM coordinates along the edges.
    compact_scale=True: small bar with 0 / mid / full labels, as in the basic report's PDF style.
    label_angle: rotation of the left-edge (northing) labels; 0 for horizontal.
    north_style: 'n_arrow' = 'N' over ▲ in a box; 'arrow' = just a ▲ up-arrow in a small box.
    plot_width/plot_height: the actual map plot area in px (defaults to the report's 1200x800)."""
    if view is None:
        return fig
    import utm
    pw = plot_width if plot_width is not None else MAP_PLOT_WIDTH
    ph = plot_height if plot_height is not None else (MAP_PLOT_HEIGHT_COLORBAR if has_colorbar else MAP_PLOT_HEIGHT)
    fig.update_layout(margin=MAP_MARGIN_COLORBAR if has_colorbar else MAP_MARGIN)
    lat0, lat1, lon0, lon1 = _viewport_bounds(view, pw, ph)
    mlat, mlon = (lat0 + lat1) / 2, (lon0 + lon1) / 2
    _, _, zone, letter = utm.from_latlon(mlat, mlon)
    east = lambda lat, lon: utm.from_latlon(lat, lon, force_zone_number=zone, force_zone_letter=letter)[0]
    north = lambda lat, lon: utm.from_latlon(lat, lon, force_zone_number=zone, force_zone_letter=letter)[1]

    if not minimal:
        if north_style == 'arrow':
            # white up-arrow with a black outline, top-left of the map
            _outlined_text(fig, "&#9650;", 0.04, 0.94, size=40, color='white', outline='black', weight=2)
        else:
            fig.add_annotation(text="N<br>&#9650;", x=0.97, y=0.95, xref='paper', yref='paper', showarrow=False,
                               font=dict(size=20, color='black'), bgcolor='rgba(255,255,255,0.75)', borderpad=5)
    span = max(abs(east(mlat, lon1) - east(mlat, lon0)), 1.)
    bar = _nice_length(span * scale_frac)
    frac = min(bar / span, 0.4)
    x1, x0 = 0.95, 0.95 - frac
    sz = scale_zone_frac if scale_zone_frac is not None else SCALE_ZONE_FRAC
    zone_y = lambda f: sz * (1 - f)
    tick = sz * 0.10
    if compact_scale and not minimal:
        # classic scale bar, no background: black left half + white right half with black outline,
        # compact labels above: '0' shifted left for space, mid with comma decimal, full in km when >= 1000 m
        in_km = bar >= 1000
        # labels as in the reference report: '0', '0,5', '1km' (comma decimal, unit only on the last, km when >= 1000 m)
        mid = f'{(bar / 2000 if in_km else bar / 2):g}'.replace('.', ',')
        full = (f'{bar / 1000:g}km' if in_km else f'{bar:g}m').replace('.', ',')
        bar_y = zone_y(0.30)
        half = (x0 + x1) / 2
        # bar body: left half black, right half white, both outlined black
        fig.add_shape(type='rect', x0=x0, x1=half, y0=bar_y - tick * 0.8, y1=bar_y + tick * 0.8,
                      xref='paper', yref='paper', fillcolor='black', line=dict(color='black', width=1))
        fig.add_shape(type='rect', x0=half, x1=x1, y0=bar_y - tick * 0.8, y1=bar_y + tick * 0.8,
                      xref='paper', yref='paper', fillcolor='white', line=dict(color='black', width=1))
        # '0' shifted left, full label shifted right, so the outlined copies never collide with neighbours.
        # on a narrow bar the three labels would crowd (e.g. '100' under '200m'): drop the mid label then
        bar_px = frac * pw
        labels = [(x0, '0', 'left', -8), (x1, full, 'right', 8)]
        if bar_px >= 170:
            labels.insert(1, (half, mid, 'center', 0))
        for xt, lbl, anchor, xs in labels:
            _outlined_text(fig, lbl, xt, bar_y + tick * 0.8 + 0.006, size=18,
                           xanchor=anchor, yanchor='bottom', color='white', outline='black', weight=1.5, xshift=xs)
    elif not minimal:
        fig.add_shape(type='rect', x0=x0 - 0.015, x1=x1 + 0.015, y0=zone_y(0.85), y1=zone_y(0.08), xref='paper', yref='paper',
                      fillcolor='rgba(255,255,255,0.85)', line=dict(width=0))
        fig.add_shape(type='line', x0=x0, x1=x1, y0=zone_y(0.35), y1=zone_y(0.35), xref='paper', yref='paper', line=dict(color='black', width=3))
        for xt in (x0, x1):
            fig.add_shape(type='line', x0=xt, x1=xt, y0=zone_y(0.35) - tick, y1=zone_y(0.35) + tick, xref='paper', yref='paper',
                          line=dict(color='black', width=2))
        fig.add_annotation(x=(x0 + x1) / 2, y=zone_y(0.72), xref='paper', yref='paper', showarrow=False, font=dict(size=12),
                           text=f'{bar / 1000:g} km' if bar >= 1000 else f'{bar:g} m')
    # UTM tick labels along the top and left edges, with gridlines at the same positions (aligned, readable).
    # round_grid: gridlines/labels at round UTM intervals (like the scale bar's distances), so grid and
    # scale bar are coherent — every gridline spacing is a round number of metres.
    grid = dict(color='rgba(255,255,255,0.55)', width=1)
    if round_grid:
        span_e = abs(east(mlat, lon1) - east(mlat, lon0))
        span_n = abs(north(lat1, mlon) - north(lat0, mlon))
        step_e = _nice_length(span_e / max(n_xticks - 1, 1))
        step_n = _nice_length(span_n / max(n_yticks - 1, 1))
        e0, e1 = east(mlat, lon0), east(mlat, lon1)
        n0, n1 = north(lat0, mlon), north(lat1, mlon)
        e_start = math.ceil(min(e0, e1) / step_e) * step_e
        for e in np.arange(e_start, max(e0, e1), step_e):
            f = (e - e0) / (e1 - e0)
            if 0 <= f <= 1:
                fig.add_shape(type='line', x0=f, x1=f, y0=0, y1=1, xref='paper', yref='paper', line=grid)
                fig.add_annotation(x=f, y=1.0, xref='paper', yref='paper', yanchor='bottom', yshift=4, showarrow=False,
                                   text=f'{e:.0f}', font=dict(size=12), bgcolor='rgba(255,255,255,0.6)')
        n_start = math.ceil(min(n0, n1) / step_n) * step_n
        for n in np.arange(n_start, max(n0, n1), step_n):
            f = (n - n0) / (n1 - n0)
            if 0 <= f <= 1:
                fig.add_shape(type='line', x0=0, x1=1, y0=f, y1=f, xref='paper', yref='paper', line=grid)
                fig.add_annotation(x=0.0, y=f, xref='paper', yref='paper', xanchor='right', xshift=-4,
                                   textangle=label_angle, showarrow=False,
                                   text=f'{n:.0f}', font=dict(size=12), bgcolor='rgba(255,255,255,0.6)')
    else:
        for i in range(n_xticks):
            f = i / (n_xticks - 1)
            lon_i = lon0 + f * (lon1 - lon0)
            fig.add_shape(type='line', x0=f, x1=f, y0=0, y1=1, xref='paper', yref='paper', line=grid)
            fig.add_annotation(x=f, y=1.0, xref='paper', yref='paper', yanchor='bottom', yshift=4, showarrow=False,
                               text=f'{east(mlat, lon_i):.0f}', font=dict(size=12), bgcolor='rgba(255,255,255,0.6)')
        y0m, y1m = _merc_y(lat0), _merc_y(lat1)
        for i in range(n_yticks):
            f = i / (n_yticks - 1)
            lat_i = _merc_y_inv(y0m + f * (y1m - y0m))
            fig.add_shape(type='line', x0=0, x1=1, y0=f, y1=f, xref='paper', yref='paper', line=grid)
            fig.add_annotation(x=0.0, y=f, xref='paper', yref='paper', xanchor='right', xshift=-4, textangle=label_angle, showarrow=False,
                               text=f'{north(lat_i, mlon):.0f}', font=dict(size=12),
                               bgcolor='rgba(255,255,255,0.6)')
    return fig


def map_has_colorbar(m1):
    return m1.settings.plot_by in ('misfit', 'doi', 'date', 'mean-res')


def render_map(m1):
    """m1's figure as it would be shown, for print: cleaned and decorated"""
    return add_map_decorations(clean_for_export(m1.render()), m1.settings.view, has_colorbar=map_has_colorbar(m1))


def direction_label(line_df):
    line_df = line_df.sort_values('node')
    lat0, lon0 = line_df['latitude'].iloc[0], line_df['longitude'].iloc[0]
    lat1, lon1 = line_df['latitude'].iloc[-1], line_df['longitude'].iloc[-1]
    angle = math.degrees(math.atan2((lon1 - lon0) * math.cos(math.radians((lat0 + lat1) / 2)), lat1 - lat0)) % 360
    end = _COMPASS[int((angle + 22.5) // 45) % 8]
    return f'{_COMPASS[(_COMPASS.index(end) + 4) % 8]} to {end}'


# ---------------------------------------------------------------- report contents

def report_options(options=None):
    merged = dict(REPORT_DEFAULTS)
    merged.update({k: v for k, v in (options or {}).items() if v is not None and k in merged})

    def number(key, lo, hi):
        try:
            value = float(merged[key])
        except (TypeError, ValueError):
            value = float(REPORT_DEFAULTS[key])
        return min(max(value if math.isfinite(value) else float(REPORT_DEFAULTS[key]), lo), hi)
    merged['markersize'] = int(round(number('markersize', 1, 60)))
    merged['zoom_offset'] = number('zoom_offset', -10, 10)
    return merged


def panel_copy(panel):
    """a copy of a live panel the report can change freely (own settings, no selection or buffer window)"""
    clone = copy.copy(panel)
    clone.settings = copy.deepcopy(panel.settings)
    for attr, value in (('grid', None), ('buffer', None), ('highlighted', None), ('selected', []), ('mean_res_interval', None)):
        if hasattr(clone, attr) or attr in ('buffer', 'highlighted'):
            setattr(clone, attr, value)
    return clone


def build_report_items(options=None, camera=None):
    """
    The report's contents in order, as dicts: {'kind': 'heading', 'text', 'level'}, {'kind': 'paragraph', 'text'},
    {'kind': 'figure', 'fig', 'caption', 'width_px', 'height_px'}. camera: the 3D view's camera, so the report's
    3D figure is seen from where the user left it.
    """
    from __main__ import sesh, m1 as live_m1, mod2 as live_mod2, mod3d as live_mod3d
    m1, mod2, mod3d = panel_copy(live_m1), panel_copy(live_mod2), panel_copy(live_mod3d)
    opts = report_options(options)
    sections = [key for key in opts['sections'] if key in dict(REPORT_SECTIONS)]
    zoom_offset = opts['zoom_offset']
    items = []
    heading = lambda text, level: items.append(dict(kind='heading', text=text, level=level))
    paragraph = lambda text: items.append(dict(kind='paragraph', text=text))

    def figure(fig, caption, width_px=REPORT_IMG_WIDTH, height_px=REPORT_IMG_HEIGHT):
        items.append(dict(kind='figure', fig=fig, caption=caption, width_px=width_px, height_px=height_px))

    heading('QC Report', 0)
    sites = sesh.site if sesh.site is not None else None
    if sites is not None:
        sites = sites[sites['site_id'] != -1]
    n_sites = int(sites['site_id'].nunique()) if sites is not None else 0
    has_models = sesh.models is not None and not sesh.models.empty
    has_bounds = sites is not None and not sites.empty
    status = ''
    if has_bounds and 'gates_used' in sites.columns:
        n_off = int((sites['gates_used'] == 0).sum())
        status = f' Enabled {n_sites - n_off} out of {n_sites} sites, disabled {n_off} out of {n_sites} sites.'

    m1.lines = None
    m1.settings.markersize = opts['markersize']
    m1.settings.meanres_markersize = max(2, opts['markersize'] // 2)
    m1.settings.legend = False
    m1.grid_buffer_pixel = REPORT_GRID_BUFFER_PIXEL
    m1.dataframe = sites
    if has_bounds:
        view = _fit_view(sites['latitude'], sites['longitude'], zoom_offset=zoom_offset)
        view_cb = _fit_view(sites['latitude'], sites['longitude'], has_colorbar=True, zoom_offset=zoom_offset)

    def add_model_3d(chapter):
        if not has_models:
            return False
        heading(f'{chapter}. 3D Resistivity Model', 1)
        mod3d.dataframe = sesh.models.copy()
        fig = clean_for_export(mod3d.render())
        if camera:
            fig.update_layout(scene_camera=camera)
        figure(fig, f'Figure {chapter}-1. 3D resistivity model.', MODEL_3D_IMG_WIDTH, MODEL_3D_IMG_HEIGHT)
        return True

    def add_lines(chapter):
        if sesh.lines is None or sesh.lines.empty or not has_models:
            return False
        heading(f'{chapter}. Resistivity Profiles', 1)
        mod2.settings.y_axis = 'elevation'
        m1.settings.plot_by = ''
        for line_id in sorted(sesh.lines['line'].unique()):
            line_df = sesh.lines[sesh.lines['line'] == line_id]
            try:
                m1.lines = line_df
                m1.settings.view = _fit_view(line_df['latitude'], line_df['longitude'], zoom_offset=zoom_offset)
                direction = direction_label(line_df)
                map_fig = render_map(m1)
                mod2.settings.x_axis = f'line {line_id:.0f}'
                profile = clean_for_export(mod2.render())
                figure(map_fig, f'Figure {chapter}-{line_id:.0f}a. Location of line {line_id:.0f} ({direction}).')
                figure(profile, f'Figure {chapter}-{line_id:.0f}b. Resistivity profile along line {line_id:.0f} ({direction}).',
                       PROFILE_IMG_WIDTH, PROFILE_IMG_HEIGHT)
            except Exception as e:
                print(f'[report] line {line_id} skipped: {e}')
            finally:
                m1.lines = None
        return True

    def add_map(chapter, title, plot_by, caption, show_nodata=True, legend=False, colorbar=False, needs=None):
        if not has_bounds or (needs and needs not in sites.columns):
            return False
        heading(f'{chapter}. {title}', 1)
        m1.settings.view = view_cb if colorbar else view
        m1.settings.plot_by, m1.show_nodata, m1.settings.legend = plot_by, show_nodata, legend
        figure(render_map(m1), f'Figure {chapter}-1. {caption}')
        m1.show_nodata, m1.settings.legend = True, False
        return True

    def add_overview(chapter):
        if not add_map(chapter, 'Study Area Overview', '', f'Overview of the surveyed sites.{status}', show_nodata=False):
            return False
        items.insert(len(items) - 1, dict(kind='paragraph', text=f'The survey has {n_sites} TEM sites.'))
        return True

    def add_mean_res(chapter):
        if not (has_models and has_bounds):
            return False
        intervals = [o['value'] for o in m1.mean_res_options('depth')]
        if not intervals:
            return False
        heading(f'{chapter}. Mean Resistivity Depth Maps', 1)
        m1.settings.view = view_cb
        m1.settings.plot_by = 'mean-res'
        for n, interval in enumerate(intervals, start=1):
            try:
                m1.settings.mean_res = interval
                figure(render_map(m1), f'Figure {chapter}-{n}. Mean resistivity, {interval} m depth (blank below the DOI).')
            except Exception as e:
                print(f'[report] mean resistivity {interval} m skipped: {e}')
        return True

    builders = {
        'model_3d': add_model_3d,
        'lines': add_lines,
        'overview': add_overview,
        'enabled_disabled': lambda c: add_map(c, 'Model Locations', '', f'Enabled (red) and disabled (grey) sites.{status}', legend=True),
        'misfit': lambda c: add_map(c, 'Data Residual', 'misfit', 'Data residual (misfit).', colorbar=True, needs='misfit'),
        'doi': lambda c: add_map(c, 'Depth of Investigation', 'doi', 'Depth of investigation.', colorbar=True, needs='doi'),
        'mean_res': add_mean_res,
    }
    chapter = 1
    for key in sections:
        if builders[key](chapter):
            chapter += 1
    if not any(item['kind'] == 'figure' for item in items):
        paragraph('Nothing to show: no report sections are selected, or there is no data for them yet.')
    return items


# ---------------------------------------------------------------- rendering

RENDER_ERRORS = (Exception, asyncio.CancelledError)   # kaleido cancels the rest of a batch with CancelledError


def _has_basemap(fig):
    try:
        return bool(fig.layout.map.layers)
    except AttributeError:
        return False


def figure_to_png(fig, width, height, scale=1, retries=1):
    """PNG bytes of one figure; a map whose satellite tiles don't download is rendered without them.
    Returns (png bytes, satellite background dropped)."""
    error = None
    for _ in range(retries + 1):
        try:
            return pio.to_image(fig, format='png', width=width, height=height, scale=scale), False
        except RENDER_ERRORS as e:
            error = e
            print(f'[export] image render failed, retrying: {e}')
    if _has_basemap(fig):
        bare = go.Figure(fig)
        bare.layout.map.layers = []
        return pio.to_image(bare, format='png', width=width, height=height, scale=scale), True
    raise error


def _valid_png(path):
    if not os.path.exists(path) or os.path.getsize(path) == 0:
        return False
    try:
        from PIL import Image
        with Image.open(path) as img:
            img.verify()
        return True
    except Exception:
        return False


# ---------------------------------------------------------------- Word (.docx) assembly
# Shared by generate_basic_report and generate_report. The PDF is assembled separately (_write_pdf) and is
# left untouched: page size and margins match the PDF's A4 / 15 mm, so both versions lay out the same way.

DOC_PAGE_W_MM, DOC_PAGE_H_MM = 210, 297     # A4 portrait, as in the PDF
DOC_MARGIN_MM = 15                           # as in the PDF
DOC_MAX_FIG_W_IN = (DOC_PAGE_W_MM - 2 * DOC_MARGIN_MM) / 25.4 - 0.1          # usable width minus slack
# never let a figure grow taller than one page minus room for a heading and its caption, so a figure and
# its caption can never be split across pages
DOC_MAX_FIG_H_IN = (DOC_PAGE_H_MM - 2 * DOC_MARGIN_MM) / 25.4 - 1.2


def _setup_doc_page(doc):
    from docx.shared import Mm
    for section in doc.sections:
        section.page_width, section.page_height = Mm(DOC_PAGE_W_MM), Mm(DOC_PAGE_H_MM)
        section.left_margin = section.right_margin = Mm(DOC_MARGIN_MM)
        section.top_margin = section.bottom_margin = Mm(DOC_MARGIN_MM)


def _add_logo_header(doc, logo_path):
    from docx.shared import Cm
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    if not logo_path or not os.path.exists(logo_path):
        return
    for section in doc.sections:
        hp = section.header.paragraphs[0]
        hp.alignment = WD_ALIGN_PARAGRAPH.RIGHT
        hp.add_run().add_picture(logo_path, width=Cm(3.5))


def _add_toc(doc):
    """a Word TOC field over the report's Heading 1-2, set to update when the document is opened"""
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Pt
    p = doc.add_paragraph()
    r = p.add_run('Table of Contents')
    r.bold, r.font.size = True, Pt(16)
    run = doc.add_paragraph().add_run()
    begin = OxmlElement('w:fldChar'); begin.set(qn('w:fldCharType'), 'begin')
    instr = OxmlElement('w:instrText'); instr.set(qn('xml:space'), 'preserve')
    instr.text = 'TOC \\o "1-2" \\h \\z \\u'
    sep = OxmlElement('w:fldChar'); sep.set(qn('w:fldCharType'), 'separate')
    text = OxmlElement('w:t'); text.text = 'Table of contents'
    end = OxmlElement('w:fldChar'); end.set(qn('w:fldCharType'), 'end')
    for el in (begin, instr, sep, text, end):
        run._r.append(el)
    update = OxmlElement('w:updateFields'); update.set(qn('w:val'), 'true')
    doc.settings.element.append(update)


def _introduction_texts(items, kind):
    """the introduction's paragraphs, built from the actual items (shared by the Word and PDF versions)"""
    heads = [it['text'] for it in items if it['kind'] == 'heading' and it['level'] == 1]
    n_figs = sum(1 for it in items if it['kind'] == 'figure')
    if kind == 'basic':
        texts = [
            'This survey report presents the results of the TEM survey: for each surveyed line a map of the '
            'sites along the line together with the inverted resistivity profile, followed by the mean '
            'resistivity elevation maps and the overview / quality-control figures.']
    else:
        texts = [
            'This QC report presents the inverted resistivity model and the survey data quality: the 3D model '
            'view, the resistivity profiles along the lines, the survey overview, enabled/disabled sites, the '
            'data residual, the depth of investigation and the mean resistivity maps.']
    if heads:
        texts.append('The report is organised in the following sections: ' + '; '.join(heads) + '.')
    texts.append(f'It contains {n_figs} figure' + ('s' if n_figs != 1 else '') + ' in total.')
    return texts


def _add_introduction(doc, items, kind):
    """an Introduction section in the Word document, summarising what the report contains"""
    doc.add_heading('Introduction', level=1)
    for text in _introduction_texts(items, kind):
        doc.add_paragraph(text)


def _build_docx(doc, items, intro_kind):
    """add the report items to the document and return the pending [(item, placeholder)] figure list.
    After the title heading: a table of contents, a page break and the introduction. Figure paragraphs are
    kept with their captions (and a map with its profile, when the item says pair_with_next), so a figure is
    never left alone on a page with its caption on the next."""
    from docx.shared import Pt
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    pending = []
    toc_added = not (items and items[0]['kind'] == 'heading' and items[0]['level'] == 0)
    if toc_added:
        _add_toc(doc)
        doc.add_page_break()
        _add_introduction(doc, items, intro_kind)
    for item in items:
        if item['kind'] == 'heading':
            h = doc.add_heading(item['text'], level=item['level'])
            h.paragraph_format.keep_with_next = True
            if not toc_added and item['level'] == 0:
                toc_added = True
                _add_toc(doc)
                doc.add_page_break()
                _add_introduction(doc, items, intro_kind)
        elif item['kind'] == 'paragraph':
            doc.add_paragraph(item['text'])
        else:
            placeholder = doc.add_paragraph()
            placeholder.alignment = WD_ALIGN_PARAGRAPH.CENTER
            placeholder.paragraph_format.keep_with_next = True
            placeholder.paragraph_format.keep_together = True
            caption = doc.add_paragraph()
            caption.alignment = WD_ALIGN_PARAGRAPH.CENTER
            caption.paragraph_format.keep_together = True
            if item.get('pair_with_next'):
                caption.paragraph_format.keep_with_next = True
            run = caption.add_run(item['caption'])
            run.italic, run.font.size = True, Pt(9)
            pending.append((item, placeholder))
    return pending


def _figure_size_in(item, max_w_in=DOC_MAX_FIG_W_IN, max_h_in=DOC_MAX_FIG_H_IN):
    """the figure's size in inches: as the item requests (height- or width-sized), but capped so it always
    fits the printable page (width and height set together, preserving the aspect ratio)"""
    aspect = float(item['width_px']) / max(float(item['height_px']), 1.0)
    if item.get('img_h_in'):
        h = float(item['img_h_in'])
        w = h * aspect
        if w > max_w_in:
            w = max_w_in
            h = w / aspect
    else:
        w = float(item.get('img_w_in', 6.0))
        h = w / aspect
        if h > max_h_in:
            h = max_h_in
            w = h * aspect
    return w, h


def _insert_figures(pending, make_files, progress_prefix):
    """render the pending figures to PNGs in chunks and insert them into their placeholders at page-fit
    sizes. make_files(start, count) returns the PNG paths for that chunk. Returns the dropped-basemap count."""
    from docx.shared import Inches
    dropped, total = 0, len(pending)
    REPORT_PROGRESS['total'] = total
    for start in range(0, total, FLUSH_CHUNK_SIZE):
        chunk = pending[start:start + FLUSH_CHUNK_SIZE]
        files = make_files(start, len(chunk))
        try:
            pio.write_images([it['fig'] for it, _ in chunk], files, format='png',
                             width=[it['width_px'] for it, _ in chunk],
                             height=[it['height_px'] for it, _ in chunk], scale=REPORT_IMG_SCALE)
        except RENDER_ERRORS as e:
            print(f'[report] batch render failed ({e!r}); one figure at a time')
            for (it, _), path in zip(chunk, files):
                if not _valid_png(path):
                    png, lost = figure_to_png(it['fig'], it['width_px'], it['height_px'])
                    dropped += lost
                    with open(path, 'wb') as f:
                        f.write(png)
        for (it, placeholder), path in zip(chunk, files):
            w, h = _figure_size_in(it)
            placeholder.add_run().add_picture(path, width=Inches(w), height=Inches(h))
        REPORT_PROGRESS.update(current=start + len(chunk), label=f'{progress_prefix} {start + len(chunk)}/{total}...')
    return dropped


# ---------------------------------------------------------------- basic report (map + profile per line, mean res elevation map)

BASIC_MAP_WIDTH = 780
BASIC_MAP_HEIGHT = 740
BASIC_PROFILE_WIDTH = 1200
BASIC_PROFILE_HEIGHT = 500
# the map plot margins: bottom is large enough for the UTM numbers, the 'Easting [m]' title and (colorbar maps) the colour bar
BASIC_MAP_MARGIN = dict(l=70, r=15, t=54, b=75)
BASIC_MAP_MARGIN_CB = dict(l=70, r=15, t=76, b=105)


def basic_map_fig_size(sites):
    """dynamic figure (width, height, plot_w, plot_h, plot_h_cb) for the basic report maps: the plot area's
    aspect ratio matches the data's (in metres), so narrow N-S surveys get a tall narrow map and wide surveys
    a wide map, without dead space. Bounded to sensible sizes."""
    import utm
    lat, lon = sites['latitude'].values, sites['longitude'].values
    x, y, zone, letter = utm.from_latlon(lat, lon)
    w_m = max(float(np.ptp(x)), 1.0)
    h_m = max(float(np.ptp(y)), 1.0)
    aspect = w_m / h_m   # plot width / plot height
    base = 640.0          # geometric mean of plot dims
    plot_w = float(np.clip(base * math.sqrt(aspect), 380, 1000))
    plot_h = float(np.clip(base / math.sqrt(aspect), 320, 820))
    fig_w = int(plot_w + BASIC_MAP_MARGIN['l'] + BASIC_MAP_MARGIN['r'])
    fig_h = int(plot_h + BASIC_MAP_MARGIN['t'] + BASIC_MAP_MARGIN['b'])
    plot_h_cb = plot_h - (BASIC_MAP_MARGIN_CB['t'] - BASIC_MAP_MARGIN['t']) - (BASIC_MAP_MARGIN_CB['b'] - BASIC_MAP_MARGIN['b'])
    return fig_w, fig_h, plot_w, plot_h, plot_h_cb


def _line_label(line_id):
    """display name of a drawn line, as in the reports ('line 8')"""
    return f'line {line_id:.0f}'


def _add_line_distance_labels(fig, line_df, view=None, plot_w=None, plot_h=None):
    """distance labels along the drawn line, at its start and end (and every ~200 m), as in the PDF reports.
    Needs the map view + plot size to convert lat/lon to paper fractions (annotations don't take lat/lon)."""
    line_df = line_df.sort_values('node')
    total = float(line_df['total_length'].max()) if 'total_length' in line_df.columns else 0.
    if total <= 0:
        return
    positions = [0., total]
    step = 200. if total > 400 else total / 2
    d = step
    while d < total - 1:
        positions.append(d)
        d += step
    positions = sorted(set(positions))
    n = len(line_df)
    for dist in positions:
        frac = dist / total if total > 0 else 0
        idx = min(int(frac * (n - 1)), n - 1)
        lat, lon = line_df['latitude'].iloc[idx], line_df['longitude'].iloc[idx]
        if view is not None and plot_w is not None:
            fx, fy = _lonlat_to_paper(view, plot_w, plot_h, lon, lat)
            _outlined_text(fig, f'{dist:.0f} m', fx, fy, size=13, color='white', outline='black', weight=1.5,
                           xanchor='center', yanchor='middle', yshift=-18 if dist == 0 else 18)
        else:
            fig.add_annotation(x=frac, y=0.5, xref='paper', yref='paper', text=f'{dist:.0f} m', showarrow=False,
                               font=dict(size=13, color='white'), bgcolor='rgba(0,0,0,0.55)')


def build_buffer_map_figure(line_df, buf_sites, line_id, dist_start, dist_end, zoom_offset=0.0):
    """
    Satellite map of one buffer of sites along a drawn line, as in the reference report: zoomed to the buffer's
    sites (not the whole survey), the line in dark blue drawn through them, the buffer's TEM sites as white dots,
    distance labels at the buffer's start/end (black-outlined), legend top-right, UTM grid, north arrow, scale bar.
    Figure size adapts to the buffer's aspect ratio.
    """
    line_name = _line_label(line_id)
    line_color = '#1f77b4'
    fig_w, fig_h, plot_w, plot_h, _ = basic_map_fig_size(buf_sites)
    view = _fit_view(buf_sites['latitude'], buf_sites['longitude'], zoom_offset=zoom_offset,
                     padding=0.06, pad_lon=0.04, pad_top=0.10, bottom_reserve=0.08,
                     plot_width=plot_w, plot_height=plot_h)
    zoom, center = view['map.zoom'], view['map.center']

    fig = go.Figure()
    fig.update_layout(map_style="white-bg",
        map_layers=[{"below": 'traces', "sourcetype": "raster",
                     "source": ['https://mt1.google.com/vt/lyrs=s&x={x}&y={y}&z={z}']}],
        map=dict(zoom=zoom, center=center))
    # buffer's TEM sites as white dots
    fig.add_trace(go.Scattermap(lat=buf_sites['latitude'], lon=buf_sites['longitude'], mode='markers',
                                name='TEM', marker=dict(size=8, color='white', opacity=0.95),
                                hoverinfo='skip'))
    # the line in dark blue, drawn through the buffer
    ldf = line_df.sort_values('node')
    fig.add_trace(go.Scattermap(lat=ldf['latitude'], lon=ldf['longitude'], mode='lines',
                                name=line_name, line=dict(color=line_color, width=5),
                                hoverinfo='skip'))
    # distance labels at the buffer's start and end, rotated along the line, white with black outline.
    # (annotations don't take lat/lon on a scattermap, so convert to paper fractions via the viewport)
    import utm as _utm
    n = len(ldf)
    for dist, idx in ((dist_start, 0), (dist_end, n - 1)):
        i0 = max(idx - 1, 0)
        i1 = min(idx + 1, n - 1)
        x0, y0 = _utm.from_latlon(ldf['latitude'].iloc[i0], ldf['longitude'].iloc[i0])[:2]
        x1, y1 = _utm.from_latlon(ldf['latitude'].iloc[i1], ldf['longitude'].iloc[i1])[:2]
        ang = math.degrees(math.atan2(x1 - x0, y1 - y0))   # screen angle: x=east, y=north
        fx, fy = _lonlat_to_paper(view, plot_w, plot_h, ldf['longitude'].iloc[idx], ldf['latitude'].iloc[idx])
        _outlined_text(fig, f'{dist:.0f} m', fx, fy, size=15, color='white', outline='black', weight=1.5,
                       xanchor='center', yanchor='middle', textangle=ang)
    fig.update_layout(showlegend=True,
        legend=dict(x=0.98, y=0.98, xanchor='right', yanchor='top',
                    bgcolor='rgba(255,255,255,0.75)', bordercolor='lightgrey', borderwidth=1,
                    font=dict(size=13)))
    # minimal: no scale bar / north arrow on the buffer maps (the profile below carries the distance context)
    fig = add_map_decorations(fig, view, has_colorbar=False, n_xticks=6, n_yticks=5,
                              scale_frac=0.15, scale_zone_frac=0.07, label_angle=0, compact_scale=True,
                              north_style='arrow', round_grid=True, minimal=True,
                              plot_width=plot_w, plot_height=plot_h)
    fig.update_layout(map=dict(zoom=zoom, center=center), margin=BASIC_MAP_MARGIN)
    fig.add_shape(type='rect', x0=0, x1=1, y0=0, y1=1, xref='paper', yref='paper',
                  fillcolor='rgba(0,0,0,0)', line=dict(color='black', width=2))
    fig.add_annotation(text='Easting [m]', x=0.5, y=-0.040, xref='paper', yref='paper',
                       showarrow=False, font=dict(size=13), xanchor='center', yanchor='top')
    fig.add_annotation(text='Northing [m]', x=0.0, y=0.5, xref='paper', yref='paper', xshift=-58,
                       showarrow=False, font=dict(size=13), textangle=-90, xanchor='right', yanchor='middle')
    return fig, fig_w, fig_h


def build_line_map_figure(line_df, sites, line_id, zoom_offset=0.0, shared_view=None,
                          plot_w=None, plot_h=None):
    """full-line map of all sites (used when there is no buffer pagination)"""
    return _full_line_map(line_df, sites, line_id, zoom_offset, shared_view, plot_w, plot_h)


def _full_line_map(line_df, sites, line_id, zoom_offset, shared_view, plot_w, plot_h):
    line_name = _line_label(line_id)
    line_color = '#1f77b4'
    if shared_view is not None:
        view = shared_view
    else:
        view = _fit_view(sites['latitude'], sites['longitude'], zoom_offset=zoom_offset,
                         padding=0.04, pad_lon=0.01, pad_top=0.09, bottom_reserve=0.06,
                         plot_width=plot_w, plot_height=plot_h)
    zoom, center = view['map.zoom'], view['map.center']
    fig = go.Figure()
    fig.update_layout(map_style="white-bg",
        map_layers=[{"below": 'traces', "sourcetype": "raster",
                     "source": ['https://mt1.google.com/vt/lyrs=s&x={x}&y={y}&z={z}']}],
        map=dict(zoom=zoom, center=center))
    fig.add_trace(go.Scattermap(lat=sites['latitude'], lon=sites['longitude'], mode='markers',
                                name='TEM', marker=dict(size=7, color='white', opacity=0.9), hoverinfo='skip'))
    ldf = line_df.sort_values('node')
    fig.add_trace(go.Scattermap(lat=ldf['latitude'], lon=ldf['longitude'], mode='lines',
                                name=line_name, line=dict(color=line_color, width=5), hoverinfo='skip'))
    _add_line_distance_labels(fig, line_df, view=view, plot_w=plot_w, plot_h=plot_h)
    fig.update_layout(showlegend=True,
        legend=dict(x=0.98, y=0.98, xanchor='right', yanchor='top',
                    bgcolor='rgba(255,255,255,0.75)', bordercolor='lightgrey', borderwidth=1, font=dict(size=13)))
    fig = add_map_decorations(fig, view, has_colorbar=False, n_xticks=6, n_yticks=5,
                              scale_frac=0.15, scale_zone_frac=0.07, label_angle=0, compact_scale=True,
                              north_style='arrow', round_grid=True, plot_width=plot_w, plot_height=plot_h)
    fig.update_layout(map=dict(zoom=zoom, center=center), margin=BASIC_MAP_MARGIN)
    fig.add_shape(type='rect', x0=0, x1=1, y0=0, y1=1, xref='paper', yref='paper',
                  fillcolor='rgba(0,0,0,0)', line=dict(color='black', width=2))
    fig.add_annotation(text='Easting [m]', x=0.5, y=-0.040, xref='paper', yref='paper',
                       showarrow=False, font=dict(size=13), xanchor='center', yanchor='top')
    fig.add_annotation(text='Northing [m]', x=0.0, y=0.5, xref='paper', yref='paper', xshift=-58,
                       showarrow=False, font=dict(size=13), textangle=-90, xanchor='right', yanchor='middle')
    return fig


def build_line_profile_figure(line_id, markersize=8, x_range=None, models_df=None, xcol=None):
    """
    Resistivity profile along a drawn line, styled as in the PDF reports: elevation on y, distance on x,
    resistivity heatmap with the standard colour scale, log colour bar underneath labelled 'Resistivity [Ohm.m]'.
    x_range: (min, max) distance along the line to show (a buffer page); None shows the whole line.
    models_df/xcol: models table with the line's projection columns (needed for an auto-generated line,
    whose columns are not in the live session's models table).
    """
    from __main__ import sesh, mod2 as live_mod2
    mod2 = panel_copy(live_mod2)
    mod2.settings.x_axis = f'line {line_id:.0f}'
    mod2.settings.y_axis = 'elevation'
    mod2.settings.bars = False
    mod2.settings.doi = False
    mod2.settings.misfit = False
    mod2.settings.boreholes = False
    mod2.buffer = None
    mod2.zoom_to_buffer = False
    if models_df is not None and xcol is not None:
        ycol = xcol.replace('_x', '_y')
        radius = mod2.settings.radius
        mod2.section_models = lambda: models_df.loc[np.abs(models_df[ycol]) < radius]
    fig = clean_for_export(mod2.render())
    if x_range is not None:
        pad = max((x_range[1] - x_range[0]) * 0.05, 5.0)
        fig.update_xaxes(range=[max(x_range[0] - pad, 0), x_range[1] + pad], autorange=False)
    # PDF style: title is the line name, axes 'Distance [m]' / 'Elevation [m]', colour bar under the plot
    line_name = _line_label(line_id)
    fig.update_layout(
        title=dict(text=line_name.replace('line ', 'Line '), x=0.5, xanchor='center', font=dict(size=16)),
        xaxis_title='Distance [m]',
        yaxis_title='Elevation [m]',
        margin=dict(l=70, r=20, t=50, b=150),
        plot_bgcolor='white', paper_bgcolor='white',
        width=BASIC_PROFILE_WIDTH, height=BASIC_PROFILE_HEIGHT,
    )
    # the live figure may shrink the plot domain for its own colour bar; use the full area
    fig.update_xaxes(domain=[0, 1])
    fig.update_yaxes(domain=[0, 1])
    # log-scale colour bar under the plot, labelled with resistivity values (as in the PDF: 1 to 200 Ohm.m)
    for trace in fig.data:
        if trace.type == 'heatmap' and trace.colorbar is not None:
            cb = trace.colorbar
            cb.orientation = 'h'
            # container-anchored at the very bottom: plotly then keeps the tick labels and title
            # inside the figure (a paper-anchored bar below the plot gets its labels clipped)
            cb.yref = 'container'
            cb.y = 0.01
            cb.yanchor = 'bottom'
            cb.x = 0.5
            cb.xanchor = 'center'
            cb.len = 0.6
            cb.thickness = 16
            cb.title = dict(text='Resistivity [Ohm.m]', side='bottom', font=dict(size=13))
            # log ticks at the decades (1, 10, 100, ...) plus the range end, as in the PDF (1, 10, 100, 200)
            zmin, zmax = float(trace.zmin), float(trace.zmax)
            tickvals, ticktext = [], []
            for d in range(int(math.floor(zmin)), int(math.ceil(zmax)) + 1):
                lv = float(d)
                if zmin - 1e-9 <= lv <= zmax + 1e-9:
                    tickvals.append(lv)
                    ticktext.append(f'{10 ** d:g}')
            end_v = 10 ** zmax
            if abs(end_v - round(end_v)) < 1e-6 and ticktext and f'{round(end_v):g}' != ticktext[-1]:
                pass  # decade ticks already cover it
            elif tickvals and abs(tickvals[-1] - zmax) > 1e-9:
                tickvals.append(zmax)
                ticktext.append(f'{end_v:g}')
            cb.tickmode = 'array'
            cb.tickvals = tickvals
            cb.ticktext = ticktext
    # white gridlines, as in the PDF
    fig.update_xaxes(showgrid=True, gridcolor='rgba(0,0,0,0.25)', zeroline=False,
                     showline=True, linecolor='black', mirror=True)
    fig.update_yaxes(showgrid=True, gridcolor='rgba(0,0,0,0.25)', zeroline=False,
                     showline=True, linecolor='black', mirror=True)
    return fig


def build_mean_res_elevation_map(sites, interval_value, zoom_offset=0.0, dot_size=10, shared_view=None,
                                 fig_w=None, fig_h=None, plot_w=None, plot_h_cb=None):
    """mean resistivity map in an elevation slice, styled as in the PDF: the site dots themselves are coloured
    by mean resistivity (bigger dots, no grid layer below), satellite background, compact scale bar,
    horizontal UTM labels, colour bar underneath."""
    from __main__ import sesh
    import plotly.express as px
    from model import colour_range, colour_ticks

    kind, top, bot = parse_mean_res(interval_value)
    values = mean_res(sesh.models, kind, top, bot)   # Series indexed by site_id, resistivity [Ω·m]
    df = sites.copy()
    df['mean_res'] = df['site_id'].map(values)
    # sites without a value in this slice (below DOI, above ground, no model): not shown at all
    df = df[df['mean_res'].notna()]
    # the colour scale is built for log10(resistivity): map the log10 values, range in log10 units
    with np.errstate(divide='ignore', invalid='ignore'):
        df['mean_res_log'] = np.log10(df['mean_res'])

    # use the shared view (computed from ALL sites, not just those with a value) when given
    if shared_view is not None:
        view = shared_view
    else:
        view = _fit_view(df['latitude'], df['longitude'], has_colorbar=True, zoom_offset=zoom_offset,
                         padding=0.04, pad_lon=0.01, pad_top=0.09, bottom_reserve=0.06,
                         plot_width=plot_w, plot_height=plot_h_cb)
    zoom, center = view['map.zoom'], view['map.center']

    # colour range from the model section's settings (same as the section uses), in log10 units
    from __main__ import mod2 as live_mod2
    settings = live_mod2.settings
    zmin, zmax = colour_range(settings)

    fig = px.scatter_map(df, lat='latitude', lon='longitude', zoom=zoom, center=center,
                         color='mean_res_log',
                         color_continuous_scale=RESISTIVITY_COLORSCALE,
                         range_color=(zmin, zmax),
                         custom_data=['site_id', 'mean_res'])
    fig.update_traces(marker=dict(size=dot_size), name='Mean Res',
                      hovertemplate='site %{customdata[0]}: %{customdata[1]:.1f} Ω·m<extra></extra>')
    # colour bar: horizontal under the map, labelled with resistivity values (decades + range end)
    cb_tickvals, cb_ticktext = [], []
    for d in range(int(math.floor(zmin)), int(math.ceil(zmax)) + 1):
        cb_tickvals.append(float(d))
        cb_ticktext.append(f'{10 ** d:g}')
    end_v = 10 ** zmax
    if abs(zmax - round(zmax)) > 1e-9 and cb_tickvals:
        cb_tickvals.append(zmax)
        cb_ticktext.append(f'{end_v:g}')
    fig.update_layout(
        map_style="white-bg",
        map_layers=[{"below": 'traces', "sourcetype": "raster",
                     "source": ['https://mt1.google.com/vt/lyrs=s&x={x}&y={y}&z={z}']}],
        map=dict(zoom=zoom, center=center),
        coloraxis_colorbar=dict(
            orientation='h', y=-0.145, x=0.5, xanchor='center', yanchor='top',
            len=0.85, thickness=22,
            title=dict(text='Resistivity [Ohm.m]', side='bottom', font=dict(size=13)),
            tickmode='array', tickvals=cb_tickvals, ticktext=cb_ticktext),
        showlegend=False,
    )
    # UTM axes, compact scale bar, horizontal labels; extra top margin so the title clears the UTM numbers
    fig = add_map_decorations(fig, view, has_colorbar=True, n_xticks=6, n_yticks=5,
                              scale_frac=0.15, scale_zone_frac=0.07, label_angle=0, compact_scale=True,
                              north_style='arrow', round_grid=True,
                              plot_width=plot_w, plot_height=plot_h_cb)
    fig.update_layout(margin=BASIC_MAP_MARGIN_CB)
    # black border around the map plot area
    fig.add_shape(type='rect', x0=0, x1=1, y0=0, y1=1, xref='paper', yref='paper',
                  fillcolor='rgba(0,0,0,0)', line=dict(color='black', width=2))
    # axis titles: Easting [m] directly below the map (above the colour bar), Northing [m] on the left
    fig.layout.coloraxis.colorbar.title.text = 'Resistivity [Ohm.m]'
    fig.add_annotation(text='Easting [m]', x=0.5, y=-0.038, xref='paper', yref='paper',
                       showarrow=False, font=dict(size=13), xanchor='center', yanchor='top')
    fig.add_annotation(text='Northing [m]', x=0.0, y=0.5, xref='paper', yref='paper', xshift=-58,
                       showarrow=False, font=dict(size=13), textangle=-90, xanchor='right', yanchor='middle')
    # title as in the PDF: 'Mean Resistivity Elevation Map : <top> - <bot> m'
    fig.update_layout(title=dict(
        text=f'Mean Resistivity Elevation Map : {top:g} - {bot:g} m',
        x=0.5, xanchor='center', y=0.99, yanchor='top', font=dict(size=16, weight='bold')))
    return fig


def auto_line(sites, line_id=1, radius=100.):
    """Synthesize a line through the sites when the user drew none: the sites' principal axis (PCA in UTM
    metres), with the sites themselves as the line nodes sorted along that axis — a clean line following the
    site distribution. Returns (line_df, xcol, ycol, sites_with_projection)."""
    import utm
    from map import Profile
    from pandas import DataFrame
    lat, lon = sites['latitude'].to_numpy(float), sites['longitude'].to_numpy(float)
    x, y, zone, letter = utm.from_latlon(lat, lon)
    x = np.asarray(x) - np.mean(x)
    y = np.asarray(y) - np.mean(y)
    # first principal component
    cov = np.cov(np.vstack([x, y]))
    evals, evecs = np.linalg.eigh(cov)
    d = evecs[:, np.argmax(evals)]     # (dx, dy) unit vector
    proj = x * d[0] + y * d[1]
    order = np.argsort(proj)
    line_df = DataFrame({'latitude': lat[order], 'longitude': lon[order], 'line': line_id,
                         'node': np.arange(len(order)), 'radius': radius})
    sec = Profile(line_df['latitude'].values, line_df['longitude'].values)
    line_df['length'] = sec.cumulative_length
    line_df['total_length'] = sec.length
    # project all sites onto the auto line
    sx, sy = sec(lat, lon)
    out = sites.copy()
    xcol, ycol = f'_line_{line_id:.0f}_x', f'_line_{line_id:.0f}_y'
    out[xcol] = sx
    out[ycol] = sy
    return line_df, xcol, ycol, out


def project_models_to_line(models, sites_with_line, line_id):
    """a copy of the models table with the auto line's _line_<id>_x/_y columns (from the site table)"""
    xcol, ycol = f'_line_{line_id:.0f}_x', f'_line_{line_id:.0f}_y'
    if models is None:
        return None
    cols = [c for c in (xcol, ycol) if c in sites_with_line.columns]
    if not cols or 'site_id' not in models.columns:
        return models
    return models.merge(sites_with_line[['site_id'] + cols], on='site_id', how='left')


def build_basic_report_items(options=None, camera=None):
    """
    The basic report's contents: per drawn line a map figure (satellite, line, TEM points, distance labels)
    followed by its resistivity profile underneath, then mean-resistivity elevation maps.
    Returns the same item dicts as build_report_items.
    """
    from __main__ import sesh, m1 as live_m1
    m1 = panel_copy(live_m1)
    opts = report_options(options)
    zoom_offset = opts['zoom_offset']
    markersize = opts['markersize']

    items = []
    heading = lambda text, level: items.append(dict(kind='heading', text=text, level=level))
    paragraph = lambda text: items.append(dict(kind='paragraph', text=text))
    fig_counter = [0]
    def figure(fig, caption, width_px=BASIC_MAP_WIDTH, height_px=BASIC_MAP_HEIGHT, img_w_in=6.0, img_h_in=None,
               pair_with_next=False):
        fig_counter[0] += 1
        items.append(dict(kind='figure', fig=fig, caption=f'Figure {fig_counter[0]}. {caption}',
                          width_px=width_px, height_px=height_px, img_w_in=img_w_in, img_h_in=img_h_in,
                          pair_with_next=pair_with_next))

    heading('Survey Report', 0)
    sites = sesh.site
    if sites is not None:
        sites = sites[sites['site_id'] != -1]
    has_models = sesh.models is not None and not sesh.models.empty
    has_lines = sesh.lines is not None and not sesh.lines.empty

    m1.lines = None
    m1.settings.markersize = markersize
    m1.settings.meanres_markersize = max(2, markersize // 2)
    m1.settings.legend = False
    m1.grid_buffer_pixel = REPORT_GRID_BUFFER_PIXEL
    m1.dataframe = sites
    # dynamic map figure size matching the data's aspect ratio (no dead space on either side), and one
    # shared view computed from ALL sites: every map in the report uses the same zoom and size
    shared_view = None
    shared_view_cb = None
    fig_w, fig_h, plot_w, plot_h, plot_h_cb = BASIC_MAP_WIDTH, BASIC_MAP_HEIGHT, None, None, None
    if sites is not None and not sites.empty:
        fig_w, fig_h, plot_w, plot_h, plot_h_cb = basic_map_fig_size(sites)
        shared_view = _fit_view(sites['latitude'], sites['longitude'], zoom_offset=zoom_offset,
                                padding=0.04, pad_lon=0.01, pad_top=0.09, bottom_reserve=0.06,
                                plot_width=plot_w, plot_height=plot_h)
        shared_view_cb = _fit_view(sites['latitude'], sites['longitude'], has_colorbar=True, zoom_offset=zoom_offset,
                                   padding=0.04, pad_lon=0.01, pad_top=0.09, bottom_reserve=0.06,
                                   plot_width=plot_w, plot_height=plot_h_cb)
        m1.settings.view = shared_view_cb

    chapter = 1
    # per drawn line: pages of a buffer of sites along the line — each page a map zoomed to the buffer
    # (line + white TEM dots + distance labels) followed by the resistivity profile of that buffer.
    # buffers split at natural gaps in the line (gap > 3x the median spacing) and cap at MAX_PAGE sites,
    # so a 50-site line is one page and a 1000-site line becomes clean pages along the line
    MAX_PAGE = 50
    # if the user drew no lines, synthesize one through the sites (principal axis) so the detailed
    # map+profile pages are still produced
    models_line = None
    auto_xcol = None
    saved_lines = None
    if not has_lines and has_models and sites is not None and not sites.empty:
        line_df_auto, xcol_auto, ycol_auto, sites = auto_line(sites)
        sesh_lines = line_df_auto
        has_lines = True
        models_line = project_models_to_line(sesh.models, sites, 1)
        auto_xcol = xcol_auto
        # the profile render reads sesh.lines for the line's x range; lend it the auto line for the build
        saved_lines = sesh.lines
        sesh.lines = line_df_auto
    else:
        sesh_lines = sesh.lines
    if has_lines and has_models and sites is not None and not sites.empty:
        # one chapter for all lines, each line a sub-heading under it (so several lines nest in the TOC)
        heading(f'{chapter}. Resistivity Profiles', 1)
        for line_id in sorted(sesh_lines['line'].unique()):
            line_df = sesh_lines[sesh_lines['line'] == line_id]
            line_name = _line_label(line_id)
            xcol, ycol = f'_line_{line_id:.0f}_x', f'_line_{line_id:.0f}_y'
            try:
                heading(line_name.replace('line ', 'Line '), 2)
                if xcol in sites.columns:
                    near = sites[np.isfinite(sites[xcol]) & (np.abs(sites[ycol]) < 100)].copy()
                    near = near.sort_values(xcol)
                else:
                    near = sites
                total_len = float(line_df['total_length'].max()) if 'total_length' in line_df.columns else 0.0
                if len(near) == 0:
                    near = sites
                # split into buffers at gaps along the line
                buffers = []
                if xcol in near.columns and len(near) > 1:
                    xs = near[xcol].to_numpy(float)
                    gaps = np.diff(xs)
                    med = np.median(gaps[gaps > 0]) if (gaps > 0).any() else 0.
                    split = np.where(gaps > max(3 * med, 1.0))[0] + 1
                    bounds = [0, *split.tolist(), len(near)]
                else:
                    bounds = list(range(0, max(len(near), 1), MAX_PAGE)) + [len(near)]
                for b0, b1 in zip(bounds[:-1], bounds[1:]):
                    # cap very long gap-free stretches at MAX_PAGE sites
                    while b1 - b0 > MAX_PAGE:
                        buffers.append(near.iloc[b0:b0 + MAX_PAGE])
                        b0 += MAX_PAGE
                    if b1 > b0:
                        buffers.append(near.iloc[b0:b1])
                if not buffers:
                    buffers = [near]
                for buf in buffers:
                    d0 = float(buf[xcol].min()) if xcol in buf.columns else 0.0
                    d1 = float(buf[xcol].max()) if xcol in buf.columns else total_len
                    try:
                        map_fig, mw, mh = build_buffer_map_figure(line_df, buf, line_id, d0, d1,
                                                                 zoom_offset=zoom_offset)
                        # map sized by height so map + profile fit on one page; pair_with_next keeps
                        # the two figures (and their captions) together on the same page in Word
                        figure(map_fig, f'{line_name}: sites {d0:.0f}-{d1:.0f} m along the line.',
                               mw, mh, img_h_in=3.1, pair_with_next=True)
                        profile_fig = build_line_profile_figure(line_id, markersize=markersize,
                                                                x_range=(d0, d1),
                                                                models_df=models_line, xcol=auto_xcol)
                        figure(profile_fig, f'{line_name}: resistivity profile, {d0:.0f}-{d1:.0f} m.',
                               BASIC_PROFILE_WIDTH, BASIC_PROFILE_HEIGHT, img_w_in=6.0)
                    except Exception as e:
                        print(f'[basic report] line {line_id} buffer {d0:.0f}-{d1:.0f} m skipped: {e}')
            except Exception as e:
                print(f'[basic report] line {line_id} skipped: {e}')
        chapter += 1

    # mean resistivity elevation maps (site dots coloured by mean res, as in the PDF)
    if has_models and sites is not None and not sites.empty:
        intervals = [o['value'] for o in m1.mean_res_options('elevation')]
        if intervals:
            heading(f'{chapter}. Mean Resistivity Elevation Maps', 1)
            for interval in intervals:
                try:
                    fig = build_mean_res_elevation_map(sites, interval, zoom_offset=zoom_offset,
                                                       dot_size=max(8, markersize + 2),
                                                       shared_view=shared_view_cb,
                                                       fig_w=fig_w, fig_h=fig_h, plot_w=plot_w, plot_h_cb=plot_h_cb)
                    kind, top, bot = parse_mean_res(interval)
                    figure(fig, f'Mean resistivity, {top:g} to {bot:g} m elevation (blank below the DOI).', fig_w, fig_h)
                except Exception as e:
                    print(f'[basic report] mean res elevation {interval} skipped: {e}')
            chapter += 1

    # overview / quality-control figures, as in the advanced (QC) report. They are appended AFTER the mean
    # resistivity maps, so the line -> mean res order (the easy flip-through) is unchanged.
    n_sites = int(sites['site_id'].nunique()) if sites is not None and not sites.empty else 0
    status = ''
    if sites is not None and not sites.empty and 'gates_used' in sites.columns:
        n_off = int((sites['gates_used'] == 0).sum())
        status = f' Enabled {n_sites - n_off} out of {n_sites} sites, disabled {n_off} out of {n_sites} sites.'

    def add_qc_map(title, plot_by, caption, show_nodata=True, legend=False, colorbar=False, needs=None,
                   intro_text=None):
        nonlocal chapter
        if sites is None or sites.empty or (needs and needs not in sites.columns):
            return
        heading(f'{chapter}. {title}', 1)
        if intro_text:
            paragraph(intro_text)
        m1.settings.view = shared_view_cb if colorbar else shared_view
        m1.settings.plot_by, m1.show_nodata, m1.settings.legend = plot_by, show_nodata, legend
        figure(render_map(m1), caption, REPORT_IMG_WIDTH, REPORT_IMG_HEIGHT, img_w_in=6.0)
        m1.show_nodata, m1.settings.legend, m1.settings.plot_by = True, False, ''
        chapter += 1

    if sites is not None and not sites.empty:
        add_qc_map('Study Area Overview', '', f'Overview of the surveyed sites.{status}', show_nodata=False,
                   intro_text=f'The survey has {n_sites} TEM sites.')
        add_qc_map('Model Locations', '', f'Enabled (red) and disabled (grey) sites.{status}', legend=True)
        add_qc_map('Data Residual', 'misfit', 'Data residual (misfit).', colorbar=True, needs='misfit')
        add_qc_map('Depth of Investigation', 'doi', 'Depth of investigation.', colorbar=True, needs='doi')
    if has_models:
        heading(f'{chapter}. 3D Resistivity Model', 1)
        from __main__ import mod3d as live_mod3d
        mod3d = panel_copy(live_mod3d)
        mod3d.dataframe = sesh.models.copy()
        fig3d = clean_for_export(mod3d.render())
        if camera:
            fig3d.update_layout(scene_camera=camera)
        figure(fig3d, '3D resistivity model.', MODEL_3D_IMG_WIDTH, MODEL_3D_IMG_HEIGHT, img_w_in=6.0)
        chapter += 1

    if not any(item['kind'] == 'figure' for item in items):
        paragraph('Nothing to show: draw a line on the map and run the inversion first, or there is no data loaded yet.')
    if auto_xcol is not None:
        sesh.lines = saved_lines   # restore: the auto line was only lent for the build
    return items


def generate_basic_report(save_path, options=None, camera=None):
    """Write the basic report as a folder: a Word (.docx) and a PDF version side by side, plus a 'figures'
    subfolder with each figure as an individual PNG. save_path is the .docx path; the folder is its parent
    (or save_path minus the extension when no working directory is set).
    Returns (report_folder, dropped_maps_count)."""
    from docx import Document
    REPORT_PROGRESS.update(current=0, total=0, label='Preparing figures...', done=False, error=None)
    tmpdir = tempfile.mkdtemp(prefix='sea_anemone_basic_report_')
    try:
        items = build_basic_report_items(options, camera)
        # the export folder: next to the .docx, named after it
        folder = os.path.dirname(save_path) or tempfile.gettempdir()
        base = os.path.splitext(os.path.basename(save_path))[0]
        report_dir = os.path.join(folder, base)
        fig_dir = os.path.join(report_dir, 'figures')
        os.makedirs(fig_dir, exist_ok=True)
        docx_path = os.path.join(report_dir, f'{base}.docx')
        pdf_path = os.path.join(report_dir, f'{base}.pdf')

        # Aarhus University logo in the header (top-right), as in the PDF reports
        logo_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'assets', 'logo.png')
        doc = Document()
        _setup_doc_page(doc)
        _add_logo_header(doc, logo_path)
        pending = _build_docx(doc, items, 'basic')
        dropped = _insert_figures(pending,
                                  lambda start, n: [os.path.join(fig_dir, f'fig_{start + i:02d}.png') for i in range(n)],
                                  'Rendering figure')
        doc.save(docx_path)
        # PDF version from the same PNGs (fpdf2)
        try:
            _write_pdf(pdf_path, items, fig_dir, logo_path if os.path.exists(logo_path) else None)
        except Exception as e:
            print(f'[basic report] PDF generation skipped: {e}')
        REPORT_PROGRESS['label'] = 'Done'
        return report_dir, dropped
    except Exception as e:
        REPORT_PROGRESS['error'] = str(e)
        raise
    finally:
        REPORT_PROGRESS['done'] = True
        shutil.rmtree(tmpdir, ignore_errors=True)


def _pdf_figure_pages(fig_items, fig_dir, first_page):
    """the PDF page each figure lands on, by replaying the pagination of the figure loop below
    (a height-sized map shares its page with the following profile). Returns (fig_page, next_page)."""
    fig_page = [0] * len(fig_items)
    page = first_page
    i = 0
    while i < len(fig_items):
        if not os.path.exists(os.path.join(fig_dir, f'fig_{i:02d}.png')):
            i += 1
            continue
        fig_page[i] = page
        if fig_items[i].get('img_h_in') and i + 1 < len(fig_items):
            fig_page[i + 1] = page
            i += 2
        else:
            i += 1
        page += 1
    return fig_page, page


def _pdf_toc_entries(items, fig_page, intro_page, last_page):
    """(text, page, level) TOC entries from the report's headings: each section points at the page its first
    figure lands on (level-2 line sub-headings included, indented in the TOC)."""
    entries = [('Introduction', intro_page, 1)]
    pending = []   # headings waiting for their first figure
    fi = 0
    for it in items:
        if it['kind'] == 'heading':
            if it['level'] == 0:
                continue   # the title, not a TOC entry (Word's TOC \o "1-2" skips it too)
            pending.append([it['text'], None, it['level']])
        elif it['kind'] == 'figure':
            for h in pending:
                h[1] = fig_page[fi]
            entries.extend((h[0], h[1], h[2]) for h in pending)
            pending = []
            fi += 1
    entries.extend((h[0], last_page, h[2]) for h in pending)
    return entries


def _write_pdf(pdf_path, items, fig_dir, logo_path, kind='basic'):
    """assemble a PDF from the report's figures (one per page, captioned) with fpdf2: a title page, a table
    of contents with page numbers, an introduction, then the figures (a map and its profile share a page)"""
    from fpdf import FPDF
    pdf = FPDF(orientation='P', unit='mm', format='A4')
    pdf.set_auto_page_break(auto=True, margin=15)
    page_w, page_h = 210, 297   # A4 portrait
    margin = 15
    from PIL import Image
    title = next((it['text'] for it in items if it['kind'] == 'heading' and it['level'] == 0), 'Survey Report')
    fig_items = [it for it in items if it['kind'] == 'figure']
    # front matter: 1 title page, 2 table of contents, 3 introduction — figures start on page 4
    fig_page, next_page = _pdf_figure_pages(fig_items, fig_dir, first_page=4)
    toc_entries = _pdf_toc_entries(items, fig_page, intro_page=3, last_page=next_page)
    # title page with the logo
    pdf.add_page()
    if logo_path:
        try:
            pdf.image(logo_path, x=page_w - 45, y=10, w=35)
        except Exception:
            pass
    pdf.set_font('helvetica', 'B', 24)
    pdf.cell(0, 20, title, align='C', new_x='LMARGIN', new_y='NEXT')
    # table of contents
    pdf.add_page()
    pdf.set_font('helvetica', 'B', 16)
    pdf.cell(0, 10, 'Table of Contents', new_x='LMARGIN', new_y='NEXT')
    pdf.set_font('helvetica', '', 11)
    for text, pg, level in toc_entries:
        pdf.set_x(margin + (8 if level >= 2 else 0))
        pdf.cell(pdf.get_string_width(text) + 2, 7, text)
        pdf.cell(0, 7, str(pg), align='R', new_x='LMARGIN', new_y='NEXT')
    # introduction
    pdf.add_page()
    pdf.set_font('helvetica', 'B', 16)
    pdf.cell(0, 10, 'Introduction', new_x='LMARGIN', new_y='NEXT')
    pdf.set_font('helvetica', '', 11)
    for text in _introduction_texts(items, kind):
        pdf.multi_cell(0, 6, text)
        pdf.ln(2)
    # figures, as before
    i = 0
    while i < len(fig_items):
        item = fig_items[i]
        png = os.path.join(fig_dir, f'fig_{i:02d}.png')
        if not os.path.exists(png):
            i += 1
            continue
        pdf.add_page()
        with Image.open(png) as im:
            iw, ih = im.size
        if item.get('img_h_in') and i + 1 < len(fig_items):
            # height-sized figure (buffer map) shares the page with the next figure (profile)
            nxt = fig_items[i + 1]
            png2 = os.path.join(fig_dir, f'fig_{i + 1:02d}.png')
            h1 = item['img_h_in'] * 25.4
            w1 = iw * h1 / ih
            avail_w = page_w - 2 * margin
            if w1 > avail_w:
                w1 = avail_w
                h1 = ih * w1 / iw
            y = margin
            pdf.image(png, x=(page_w - w1) / 2, y=y, w=w1, h=h1)
            pdf.set_xy(margin, y + h1 + 2)
            pdf.set_font('helvetica', 'I', 10)
            pdf.cell(0, 6, item.get('caption', ''), align='C')
            if os.path.exists(png2):
                with Image.open(png2) as im2:
                    iw2, ih2 = im2.size
                y2 = y + h1 + 10
                avail_h2 = page_h - margin - 8 - y2
                scale = min(avail_w / iw2, avail_h2 / ih2)
                w2, h2 = iw2 * scale, ih2 * scale
                pdf.image(png2, x=(page_w - w2) / 2, y=y2, w=w2, h=h2)
                pdf.set_xy(margin, y2 + h2 + 2)
                pdf.set_font('helvetica', 'I', 10)
                pdf.cell(0, 6, nxt.get('caption', ''), align='C')
            i += 2
        else:
            avail_w = page_w - 2 * margin
            avail_h = page_h - 2 * margin - 12
            scale = min(avail_w / iw, avail_h / ih)
            w, h = iw * scale, ih * scale
            pdf.image(png, x=(page_w - w) / 2, y=margin, w=w, h=h)
            pdf.set_xy(margin, page_h - margin - 8)
            pdf.set_font('helvetica', 'I', 10)
            pdf.cell(0, 6, item.get('caption', ''), align='C')
            i += 1
    pdf.output(pdf_path)


def generate_report(save_path, options=None, camera=None):
    """write the report to save_path (.docx); returns the number of maps without their satellite background"""
    from docx import Document
    REPORT_PROGRESS.update(current=0, total=0, label='Preparing figures...', done=False, error=None)
    tmpdir = tempfile.mkdtemp(prefix='sea_anemone_report_')
    try:
        items = build_report_items(options, camera)
        logo_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'assets', 'logo.png')
        doc = Document()
        _setup_doc_page(doc)
        _add_logo_header(doc, logo_path)
        pending = _build_docx(doc, items, 'qc')
        dropped = _insert_figures(pending,
                                  lambda start, n: [os.path.join(tmpdir, f'fig_{start + i}.png') for i in range(n)],
                                  'Rendering figure')
        doc.save(save_path)
        REPORT_PROGRESS['label'] = 'Done'
        return dropped
    except Exception as e:
        REPORT_PROGRESS['error'] = str(e)
        raise
    finally:
        REPORT_PROGRESS['done'] = True
        shutil.rmtree(tmpdir, ignore_errors=True)
