"""
Interpret tab exports:
- the current view as a picture: map above the model section (or the 3D view), .png, plus a .kmz for Google Earth
  with the section's sites as a line whose balloon shows the picture
- shapefiles for QGIS (WGS84): sites (attributes, enabled/disabled, misfit, DOI), drawn profiles, boreholes
Files go to the working directory (the current folder without one).
"""
import io
import os
from datetime import datetime

import numpy as np
import pandas as pd


def session_name():
    """the working directory's name (safe for file names), or 'session'"""
    from __main__ import sesh
    if not sesh.save_dir:
        return 'session'
    name = os.path.basename(os.path.normpath(sesh.save_dir))
    return ''.join(c if c.isalnum() or c in '-_.' else '_' for c in name) or 'session'


def output_folder():
    from __main__ import sesh
    folder = sesh.save_dir or os.getcwd()
    os.makedirs(folder, exist_ok=True)
    return folder


def shown_sites(mod2):
    """lat/lon of the sites in the model section as it is shown (the buffer window, if any), in section order"""
    from __main__ import sesh
    site_x = getattr(mod2, '_site_buffer_site_x', None)
    if site_x is None or len(site_x) == 0 or sesh.site is None:
        return pd.DataFrame(columns=['latitude', 'longitude'])
    ids = list(site_x.index)
    if mod2.buffer is not None:
        window = set(mod2.buffer.window())
        ids = [s for s in ids if s in window] or ids
    return sesh.site.set_index('site_id').loc[ids, ['latitude', 'longitude']].dropna()


def export_view(export_3d=False, camera=None):
    """picture of the Interpret view (and a .kmz unless it's the 3D view); returns (png, kmz or None, basemap lost)"""
    from PIL import Image
    import report
    from __main__ import m1, mod2, mod3d
    folder = output_folder()
    base = f"interpret_export_{datetime.now():%Y%m%d_%H%M%S}" + ('_3D' if export_3d else '')
    png_path = os.path.join(folder, base + '.png')

    map_fig = report.render_map(m1)
    map_png, dropped = report.figure_to_png(map_fig, report.REPORT_IMG_WIDTH, report.REPORT_IMG_HEIGHT)
    if export_3d:
        second = report.clean_for_export(mod3d.render())
        if camera:
            second.update_layout(scene_camera=camera)
        size = (1200, 650)
    else:
        second = report.clean_for_export(mod2.render())
        size = (report.PROFILE_IMG_WIDTH, report.PROFILE_IMG_HEIGHT)
    second_png, _ = report.figure_to_png(second, *size)
    top, bottom = Image.open(io.BytesIO(map_png)).convert('RGB'), Image.open(io.BytesIO(second_png)).convert('RGB')
    width = max(top.width, bottom.width)
    combined = Image.new('RGB', (width, top.height + bottom.height), 'white')
    combined.paste(top, ((width - top.width) // 2, 0))
    combined.paste(bottom, ((width - bottom.width) // 2, top.height))
    combined.save(png_path)
    if export_3d:
        return png_path, None, dropped

    import simplekml
    kmz_path = os.path.join(folder, base + '.kmz')
    kml = simplekml.Kml()
    balloon = f'<![CDATA[<img src="{kml.addfile(png_path)}" width="1000" />]]>'
    sites = shown_sites(mod2)
    if len(sites) >= 2:
        feature = kml.newlinestring(name='Interpret view', coords=list(zip(sites['longitude'], sites['latitude'])))
        feature.style.linestyle.width = 4
        feature.style.linestyle.color = simplekml.Color.red
    elif len(sites) == 1:
        feature = kml.newpoint(name='Interpret view', coords=[(sites['longitude'].iloc[0], sites['latitude'].iloc[0])])
    else:
        feature = None
    if feature is not None:
        feature.description = balloon
    kml.savekmz(kmz_path)
    return png_path, kmz_path, dropped


def _write(gdf, path):
    """write a shapefile, replacing an earlier export of the same name"""
    if len(os.path.abspath(path)) > 255:
        raise ValueError(f'the folder path is too long for Windows ({len(os.path.abspath(path))} characters incl. file name, '
                         'max ~255); save the session in a shorter folder and export again')
    stem = os.path.splitext(path)[0]
    for ext in ('.shp', '.shx', '.dbf', '.prj', '.cpg'):
        if os.path.exists(stem + ext):
            os.remove(stem + ext)
    gdf.to_file(path, driver='ESRI Shapefile', engine='pyogrio')
    return path


def export_shapefiles(folder=None, name=None):
    """
    Shapefiles for QGIS, WGS84 (EPSG:4326); dBase field names are at most 10 characters:
      <name>_Sites.shp      site_id, date, daytime, lat/lon, elev, utm, instrument, gates (enabled), status,
                            misfit and doi (after an inversion)
      <name>_Profiles.shp   the drawn lines, one line feature each, with their length [m]
      <name>_Boreholes.shp  one point per borehole, with its depth and log (as text)
    Returns (written paths, skipped names with the reason).
    """
    import geopandas as gpd
    from shapely.geometry import LineString
    from __main__ import sesh
    folder = folder or output_folder()
    name = name or session_name()
    written, skipped = [], []

    site = sesh.overview if sesh.data is not None else None
    if site is not None and not site.empty:
        site = site[site['site_id'] != -1].dropna(subset=['latitude', 'longitude']).copy()
        site['gates'] = site.get('gates_used', pd.Series(0, index=site.index)).fillna(0).astype(int)
        site['status'] = np.where(site['gates'] > 0, 'Enabled', 'Disabled')
        # daytime (yyyymmddhh.hh) is too long for a dBase number field: hour of the day on its own
        if 'daytime' in site.columns and 'date' in site.columns:
            site['hour'] = (site['daytime'] - site['date'] * 100).round(4)
        cols = [c for c in ('site_id', 'date', 'hour', 'latitude', 'longitude', 'elevation', 'utm_x', 'utm_y',
                            'instrument', 'gates', 'status', 'misfit', 'doi') if c in site.columns]
        table = site[cols].rename(columns={'elevation': 'elev', 'instrument': 'instrumen', 'latitude': 'lat', 'longitude': 'lon'})
        gdf = gpd.GeoDataFrame(table, geometry=gpd.points_from_xy(site['longitude'], site['latitude']), crs='EPSG:4326')
        written.append(_write(gdf, os.path.join(folder, f'{name}_Sites.shp')))
    else:
        skipped.append('Sites (no data loaded)')

    if sesh.lines is not None and len(sesh.lines):
        rows = []
        for line_id, line in sesh.lines.groupby('line'):
            line = line.sort_values('node')
            if len(line) >= 2:
                rows.append({'line': int(line_id), 'length_m': float(line['total_length'].max()),
                             'geometry': LineString(zip(line['longitude'], line['latitude']))})
        if rows:
            written.append(_write(gpd.GeoDataFrame(rows, crs='EPSG:4326'), os.path.join(folder, f'{name}_Profiles.shp')))
    else:
        skipped.append('Profiles (no lines drawn)')

    bh = getattr(sesh, 'boreholes', None)
    if bh is not None and len(bh):
        import boreholes
        sites = boreholes.borehole_sites(bh)
        sites['log'] = [('; '.join(f'{t:g}-{b:g} {d}' for t, b, d in bh.loc[bh['bh_id'] == i, ['top', 'bottom', 'description']].values))[:254]
                        for i in sites['bh_id']]
        table = sites.rename(columns={'elevation': 'elev', 'latitude': 'lat', 'longitude': 'lon', 'depth': 'depth_m'})
        gdf = gpd.GeoDataFrame(table, geometry=gpd.points_from_xy(sites['longitude'], sites['latitude']), crs='EPSG:4326')
        written.append(_write(gdf, os.path.join(folder, f'{name}_Boreholes.shp')))
    else:
        skipped.append('Boreholes (none loaded)')
    return written, skipped
