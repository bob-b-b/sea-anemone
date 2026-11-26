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


def _fit_view(lat, lon, has_colorbar=False, zoom_offset=0.0, padding=0.08):
    """{'map.center', 'map.zoom'} fitting the points, with room at the bottom for the scale bar; zoom_offset > 0
    zooms in, < 0 out"""
    lat0, lat1, lon0, lon1 = float(np.min(lat)), float(np.max(lat)), float(np.min(lon)), float(np.max(lon))
    height = MAP_PLOT_HEIGHT_COLORBAR if has_colorbar else MAP_PLOT_HEIGHT
    lon_span = max(abs(lon1 - lon0), 1e-6) * (1 + 2 * padding)
    m0, m1 = _merc_y(lat0), _merc_y(lat1)
    m_span = max(m1 - m0, 1e-6)
    top, bottom = m1 + padding * m_span, m0 - (padding + BOTTOM_RESERVE_FRAC) * m_span
    zoom = min(math.log2(MAP_PLOT_WIDTH * 360.0 / (lon_span * MAPLIBRE_TILE_SIZE)),
               math.log2(height * 2 * math.pi / ((top - bottom) * MAPLIBRE_TILE_SIZE)))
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


def add_map_decorations(fig, view, has_colorbar=False, n_xticks=8, n_yticks=5):
    """north arrow, scale bar (on the map, in the strip _fit_view keeps free) and UTM coordinates along the edges"""
    if view is None:
        return fig
    import utm
    height = MAP_PLOT_HEIGHT_COLORBAR if has_colorbar else MAP_PLOT_HEIGHT
    fig.update_layout(margin=MAP_MARGIN_COLORBAR if has_colorbar else MAP_MARGIN)
    lat0, lat1, lon0, lon1 = _viewport_bounds(view, MAP_PLOT_WIDTH, height)
    mlat, mlon = (lat0 + lat1) / 2, (lon0 + lon1) / 2
    _, _, zone, letter = utm.from_latlon(mlat, mlon)
    east = lambda lat, lon: utm.from_latlon(lat, lon, force_zone_number=zone, force_zone_letter=letter)[0]
    north = lambda lat, lon: utm.from_latlon(lat, lon, force_zone_number=zone, force_zone_letter=letter)[1]

    fig.add_annotation(text="N<br>&#9650;", x=0.97, y=0.95, xref='paper', yref='paper', showarrow=False,
                       font=dict(size=20, color='black'), bgcolor='rgba(255,255,255,0.75)', borderpad=5)
    span = max(abs(east(mlat, lon1) - east(mlat, lon0)), 1.)
    bar = _nice_length(span * 0.25)
    frac = min(bar / span, 0.4)
    x1, x0 = 0.95, 0.95 - frac
    zone_y = lambda f: SCALE_ZONE_FRAC * (1 - f)
    tick = SCALE_ZONE_FRAC * 0.08
    fig.add_shape(type='rect', x0=x0 - 0.015, x1=x1 + 0.015, y0=zone_y(0.85), y1=zone_y(0.08), xref='paper', yref='paper',
                  fillcolor='rgba(255,255,255,0.85)', line=dict(width=0))
    fig.add_shape(type='line', x0=x0, x1=x1, y0=zone_y(0.35), y1=zone_y(0.35), xref='paper', yref='paper', line=dict(color='black', width=3))
    for xt in (x0, x1):
        fig.add_shape(type='line', x0=xt, x1=xt, y0=zone_y(0.35) - tick, y1=zone_y(0.35) + tick, xref='paper', yref='paper',
                      line=dict(color='black', width=2))
    fig.add_annotation(x=(x0 + x1) / 2, y=zone_y(0.72), xref='paper', yref='paper', showarrow=False, font=dict(size=12),
                       text=f'{bar / 1000:g} km' if bar >= 1000 else f'{bar:g} m')
    for i in range(n_xticks):
        f = i / (n_xticks - 1)
        fig.add_annotation(x=f, y=1.0, xref='paper', yref='paper', yanchor='bottom', yshift=4, showarrow=False,
                           text=f'{east(mlat, lon0 + f * (lon1 - lon0)):.0f}', font=dict(size=12), bgcolor='rgba(255,255,255,0.6)')
    y0m, y1m = _merc_y(lat0), _merc_y(lat1)
    for i in range(n_yticks):
        f = i / (n_yticks - 1)
        fig.add_annotation(x=0.0, y=f, xref='paper', yref='paper', xanchor='right', xshift=-4, textangle=-90, showarrow=False,
                           text=f'{north(_merc_y_inv(y0m + f * (y1m - y0m)), mlon):.0f}', font=dict(size=12),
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


def generate_report(save_path, options=None, camera=None):
    """write the report to save_path (.docx); returns the number of maps without their satellite background"""
    from docx import Document
    from docx.shared import Inches, Pt
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    REPORT_PROGRESS.update(current=0, total=0, label='Preparing figures...', done=False, error=None)
    tmpdir = tempfile.mkdtemp(prefix='sea_anemone_report_')
    try:
        items = build_report_items(options, camera)
        doc = Document()
        pending = []
        for item in items:
            if item['kind'] == 'heading':
                doc.add_heading(item['text'], level=item['level'])
            elif item['kind'] == 'paragraph':
                doc.add_paragraph(item['text'])
            else:
                placeholder = doc.add_paragraph()
                placeholder.alignment = WD_ALIGN_PARAGRAPH.CENTER
                caption = doc.add_paragraph()
                caption.alignment = WD_ALIGN_PARAGRAPH.CENTER
                run = caption.add_run(item['caption'])
                run.italic, run.font.size = True, Pt(9)
                pending.append((item, placeholder))
        dropped, total = 0, len(pending)
        REPORT_PROGRESS['total'] = total
        for start in range(0, total, FLUSH_CHUNK_SIZE):
            chunk = pending[start:start + FLUSH_CHUNK_SIZE]
            files = [os.path.join(tmpdir, f'fig_{start + i}.png') for i in range(len(chunk))]
            try:
                pio.write_images([it['fig'] for it, _ in chunk], files, format='png', width=[it['width_px'] for it, _ in chunk],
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
                placeholder.add_run().add_picture(path, width=Inches(6.0))
            REPORT_PROGRESS.update(current=start + len(chunk), label=f'Rendering figure {start + len(chunk)}/{total}...')
        doc.save(save_path)
        REPORT_PROGRESS['label'] = 'Done'
        return dropped
    except Exception as e:
        REPORT_PROGRESS['error'] = str(e)
        raise
    finally:
        REPORT_PROGRESS['done'] = True
        shutil.rmtree(tmpdir, ignore_errors=True)
