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


def _gis_layers():
    """
    The GIS layers of the session as (layer name, GeoDataFrame or None, skip reason), WGS84 (EPSG:4326);
    dBase field names are at most 10 characters:
      Sites      site_id, date, daytime, lat/lon, elev, utm, instrument, gates (enabled), status,
                 misfit and doi (after an inversion)
      Profiles   the drawn lines, one line feature each, with their length [m]
      Boreholes  one point per borehole, with its depth and log (as text)
    """
    import geopandas as gpd
    from shapely.geometry import LineString
    from __main__ import sesh
    layers = []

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
        layers.append(('Sites', gdf, None))
    else:
        layers.append(('Sites', None, 'no data loaded'))

    if sesh.lines is not None and len(sesh.lines):
        rows = []
        for line_id, line in sesh.lines.groupby('line'):
            line = line.sort_values('node')
            if len(line) >= 2:
                rows.append({'line': int(line_id), 'length_m': float(line['total_length'].max()),
                             'geometry': LineString(zip(line['longitude'], line['latitude']))})
        if rows:
            layers.append(('Profiles', gpd.GeoDataFrame(rows, crs='EPSG:4326'), None))
        else:
            layers.append(('Profiles', None, 'no lines drawn'))
    else:
        layers.append(('Profiles', None, 'no lines drawn'))

    bh = getattr(sesh, 'boreholes', None)
    if bh is not None and len(bh):
        import boreholes
        sites = boreholes.borehole_sites(bh)
        sites['log'] = [('; '.join(f'{t:g}-{b:g} {d}' for t, b, d in bh.loc[bh['bh_id'] == i, ['top', 'bottom', 'description']].values))[:254]
                        for i in sites['bh_id']]
        table = sites.rename(columns={'elevation': 'elev', 'latitude': 'lat', 'longitude': 'lon', 'depth': 'depth_m'})
        gdf = gpd.GeoDataFrame(table, geometry=gpd.points_from_xy(sites['longitude'], sites['latitude']), crs='EPSG:4326')
        layers.append(('Boreholes', gdf, None))
    else:
        layers.append(('Boreholes', None, 'none loaded'))
    return layers


def export_shapefiles(folder=None, name=None):
    """
    Shapefiles for QGIS, WGS84 (EPSG:4326), one per layer:
      <name>_Sites.shp, <name>_Profiles.shp, <name>_Boreholes.shp
    Returns (written paths, skipped names with the reason).
    """
    folder = folder or output_folder()
    name = name or session_name()
    written, skipped = [], []
    for layer, gdf, reason in _gis_layers():
        if gdf is None or len(gdf) == 0:
            skipped.append(f'{layer} ({reason})')
        else:
            written.append(_write(gdf, os.path.join(folder, f'{name}_{layer}.shp')))
    return written, skipped


def export_gis_bundle(folder, name):
    """
    The report's GIS export into `folder`: the per-layer shapefiles, one combined GeoPackage (<name>.gpkg,
    all layers in one file — easier to hand around than a shapefile set) and a <name>.kmz for Google Earth
    (sites as points, drawn lines as line strings). Returns (written paths, skipped names with the reason).
    """
    os.makedirs(folder, exist_ok=True)
    written, skipped = export_shapefiles(folder, name)

    layers = [(layer, gdf) for layer, gdf, _ in _gis_layers() if gdf is not None and len(gdf)]
    if layers:
        gpkg = os.path.join(folder, f'{name}.gpkg')
        if os.path.exists(gpkg):
            os.remove(gpkg)
        for i, (layer, gdf) in enumerate(layers):
            gdf.to_file(gpkg, layer=layer, driver='GPKG', engine='pyogrio', mode='w' if i == 0 else 'a')
        written.append(gpkg)

    try:
        import simplekml
        kmz = os.path.join(folder, f'{name}.kmz')
        kml = simplekml.Kml()
        for layer, gdf in layers:
            if layer == 'Sites':
                for _, row in gdf.iterrows():
                    p = kml.newpoint(name=str(row.get('site_id', '')), coords=[(row.geometry.x, row.geometry.y)])
                    p.description = f"site {row.get('site_id', '')}, {row.get('status', '')}"
            elif layer == 'Profiles':
                for _, row in gdf.iterrows():
                    line = kml.newlinestring(name=f"line {row['line']:g}",
                                             coords=[(x, y) for x, y in row.geometry.coords])
                    line.style.linestyle.width = 4
                    line.style.linestyle.color = simplekml.Color.red
        kml.savekmz(kmz)
        written.append(kmz)
    except ImportError:
        skipped.append('KMZ (simplekml not installed)')
    return written, skipped


def export_site_table_excel(path):
    """the site table as one Excel sheet — site_id, utm_x, utm_y, latitude, longitude — written to `path`"""
    from __main__ import sesh
    site = sesh.site
    if site is None or site.empty:
        raise ValueError('no site table (no data loaded)')
    site = site[site['site_id'] != -1]
    cols = [c for c in ('site_id', 'utm_x', 'utm_y', 'latitude', 'longitude') if c in site.columns]
    site[cols].to_excel(path, index=False)
    return path


def export_gspy(path, name=None):
    """
    The session's TEM data and inverted models in the USGS Geophysical Survey (GS) data standard (GSPy,
    netCDF with CF metadata): one file with a /survey/data leaf (processed TEM data, long table: one row per
    site x moment x gate) and, after an inversion, a /survey/models leaf (1-D resistivity models, one row per
    site, one column per layer). Written to `path` (.nc). Requires the `gspy` package.
    """
    import gspy
    from datetime import date as _date
    from __main__ import sesh
    name = name or session_name()
    data, models = sesh.data, sesh.models
    if data is None or data.empty:
        raise ValueError('no data loaded')

    today = f'{_date.today():%Y%m%d}'
    d0 = int(data['date'].min()) if 'date' in data.columns else today
    d1 = int(data['date'].max()) if 'date' in data.columns else today
    survey = gspy.Survey.from_dict({
        'dataset_attrs': {
            'title': f'Ground-based TEM survey: {name}',
            'institution': 'Aarhus University, Department of Geoscience',
            'source': f'tTEM data acquired, processed and inverted in sea-anemone (session "{name}")',
            'history': ('Processed TEM data and inverted 1-D resistivity models exported to the USGS Geophysical '
                        f'Survey (GS) data standard (netCDF) with GSPy {gspy.__version__}, {today}.'),
            'references': ('Foks, N.L., James, S.R. and Minsley, B.J., 2022, GSPy: A new toolbox and data standard '
                           'for geophysical datasets, Frontiers in Earth Science 10, doi:10.3389/feart.2022.907614'),
            'conventions': 'GS 2.0, CF-1.8',
        },
        'survey_information': {
            'survey_area_name': name,
            'country': 'Denmark',
            'acquisition_start': f'{d0}', 'acquisition_end': f'{d1}',
            'dataset_created': today,
        },
        'spatial_ref': {'wkid': 'EPSG:4326', 'authority': 'EPSG'},
    })

    def var(std, long, units, mv='not_defined'):
        return dict(standard_name=std, long_name=long, units=units, missing_value=mv)
    elevation_md = dict(standard_name='elevation', long_name='Elevation above sea level', units='m',
                        missing_value='not_defined', positive='up', datum='sea level')
    daytime_md = dict(standard_name='daytime', long_name='Acquisition date and time', units='yyyymmddhh.hh',
                      missing_value='not_defined', datum='UTC')

    # ---- /survey/data: the processed TEM data
    data_container = survey.gs.add_container('data', **dict(content='processed TEM data'))
    keep = ['site_id', 'system_id', 'gate_id', 'time', 'dbdt', 'error', 'dbdt_syn', 'misfit', 'include',
            'date', 'daytime', 'utm_x', 'utm_y', 'latitude', 'longitude', 'elevation']
    df = data[[c for c in keep if c in data.columns]].copy()
    data_md = {
        'dataset_attrs': {
            'content': 'processed TEM data', 'type': 'data', 'structure': 'tabular',
            'mode': 'ground', 'method': 'electromagnetic, time domain',
            'instrument': 'tTEM', 'property': 'dB/dt',
        },
        'coordinates': {'x': 'utm_x', 'y': 'utm_y', 'z': 'elevation', 't': 'daytime'},
        'variables': {
            'site_id': var('site_id', 'TEM site identifier', 'not_defined'),
            'system_id': var('system_id', 'Instrument moment (system) identifier', 'not_defined'),
            'gate_id': var('gate_id', 'Gate number within the moment', 'not_defined'),
            'time': var('time', 'Gate centre time after transmitter off', 'seconds'),
            'dbdt': var('dbdt', 'Measured dB/dt', 'V/m^2', -9999.0),
            'error': var('error', 'Relative data error', 'percent', -9999.0),
            'dbdt_syn': var('dbdt_syn', 'Synthetic (modelled) dB/dt from the inversion', 'V/m^2', -9999.0),
            'misfit': var('misfit', 'Data misfit of the inversion', 'not_defined', -9999.0),
            'include': var('include', 'Gate included in the inversion', 'not_defined'),
            'date': var('date', 'Acquisition date', 'yyyymmdd'),
            'daytime': daytime_md,
            'utm_x': var('utmx', 'Easting, Universal Transverse Mercator', 'm'),
            'utm_y': var('utmy', 'Northing, Universal Transverse Mercator', 'm'),
            'latitude': var('latitude', 'Latitude, WGS84', 'degrees_north'),
            'longitude': var('longitude', 'Longitude, WGS84', 'degrees_east'),
            'elevation': elevation_md,
        },
    }
    data_container.gs.add(key='tem_data', data=df, metadata_file=data_md)

    # ---- /survey/models: the inverted 1-D resistivity models (wide table: one row per site, one column per layer)
    if models is not None and not models.empty:
        model_container = survey.gs.add_container('models', **dict(content='inverted 1-D resistivity models'))
        n_layer = int(models['layer'].max()) + 1
        wide = models.pivot_table(index='site_id', columns='layer',
                                  values=['resistivity', 'top_depth', 'bottom_depth', 'center_depth'],
                                  aggfunc='first')
        wide.columns = [f'{v}[{c}]' for v, c in wide.columns]
        wide = wide.reindex(columns=[f'{v}[{k}]' for v in ('resistivity', 'top_depth', 'bottom_depth', 'center_depth')
                                     for k in range(n_layer)])
        first = models.groupby('site_id').first()
        for c in ('latitude', 'longitude', 'utm_x', 'utm_y', 'elevation', 'doi', 'misfit', 'date', 'daytime'):
            if c in first.columns:
                wide[c] = first[c]
        wide = wide.reset_index()
        dims2 = ['index', 'layer_depth']
        model_md = {
            'dataset_attrs': {
                'content': 'inverted 1-D resistivity models', 'type': 'model', 'structure': 'tabular',
                'mode': 'ground', 'method': 'electromagnetic, time domain',
                'instrument': 'tTEM', 'property': 'electrical resistivity',
            },
            'inversion_parameters': {
                'dataset_attrs': {'type': 'parameters', 'method': 'electromagnetic, time domain',
                                  'instrument': 'tTEM', 'mode': 'ground', 'property': 'electrical resistivity'},
                'variables': {
                    'inversion_software': 'sea-anemone',
                    'description': '1-D inversions of each TEM sounding, exported to the GS data standard.',
                },
            },
            'coordinates': {'x': 'utm_x' if 'utm_x' in wide.columns else 'longitude',
                            'y': 'utm_y' if 'utm_y' in wide.columns else 'latitude', 'z': 'elevation'},
            'dimensions': {
                'layer_depth': {'standard_name': 'layer_depth', 'long_name': 'Model layer number',
                                'units': 'not_defined', 'missing_value': 'not_defined', 'length': n_layer},
            },
            'variables': {
                'site_id': var('site_id', 'TEM site identifier', 'not_defined'),
                'doi': var('depth_of_investigation', 'Depth of investigation', 'm', -9999.0),
                'misfit': var('misfit', 'Sounding misfit of the inversion', 'not_defined', -9999.0),
                'date': var('date', 'Acquisition date', 'yyyymmdd'),
                'daytime': daytime_md,
                'latitude': var('latitude', 'Latitude, WGS84', 'degrees_north'),
                'longitude': var('longitude', 'Longitude, WGS84', 'degrees_east'),
                'elevation': elevation_md,
            },
        }
        if 'utm_x' in wide.columns:
            model_md['variables']['utm_x'] = var('utmx', 'Easting, Universal Transverse Mercator', 'm')
            model_md['variables']['utm_y'] = var('utmy', 'Northing, Universal Transverse Mercator', 'm')
        for base, std, long, units in (('resistivity', 'resistivity', 'Inverted layer resistivity', 'Ohm*m'),
                                       ('top_depth', 'depth_top', 'Top of model layers', 'm'),
                                       ('bottom_depth', 'depth_bottom', 'Bottom of model layers', 'm'),
                                       ('center_depth', 'depth_center', 'Centre of model layers', 'm')):
            model_md['variables'][base] = dict(standard_name=std, long_name=long, units=units,
                                               missing_value=-9999.0, dimensions=dims2)
        model_container.gs.add(key='inverted_models', data=wide, metadata_file=model_md)

    survey.gs.to_netcdf(path)
    return path
