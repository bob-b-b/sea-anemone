import os
import sys

import pandas as pd
import pytest

from app import exports

sys.modules.setdefault("exports", exports)


def _fake_session(monkeypatch):
    """a minimal __main__.sesh with a site table and one drawn line"""
    import __main__
    site = pd.DataFrame({
        'site_id': [1, 2, 3, -1],
        'latitude': [56.0, 56.001, 56.002, 56.003],
        'longitude': [10.0, 10.001, 10.002, 10.003],
        'utm_x': [600000., 600100., 600200., 600300.],
        'utm_y': [6210000., 6210100., 6210200., 6210300.],
        'elevation': [20., 21., 22., 23.],
        'gates_used': [5, 0, 5, 5],
    })
    lines = pd.DataFrame({
        'line': [1, 1],
        'node': [0, 1],
        'latitude': [56.0, 56.002],
        'longitude': [10.0, 10.002],
        'total_length': [220., 220.],
    })
    monkeypatch.setattr(__main__.sesh, 'data', pd.DataFrame({'site_id': [1]}), raising=False)
    monkeypatch.setattr(__main__.sesh, 'overview', site, raising=False)
    monkeypatch.setattr(__main__.sesh, 'site', site, raising=False)
    monkeypatch.setattr(__main__.sesh, 'lines', lines, raising=False)
    monkeypatch.setattr(__main__.sesh, 'boreholes', None, raising=False)
    monkeypatch.setattr(__main__.sesh, 'save_dir', None, raising=False)


def test_export_site_table_excel(tmp_path, monkeypatch):
    _fake_session(monkeypatch)
    path = exports.export_site_table_excel(str(tmp_path / 'sites.xlsx'))
    assert os.path.exists(path)
    df = pd.read_excel(path)
    assert list(df.columns) == ['site_id', 'utm_x', 'utm_y', 'latitude', 'longitude']
    assert -1 not in df['site_id'].values   # the placeholder row is left out
    assert len(df) == 3


def test_export_shapefiles(tmp_path, monkeypatch):
    _fake_session(monkeypatch)
    written, skipped = exports.export_shapefiles(str(tmp_path), 'rep')
    names = {os.path.basename(p) for p in written}
    assert names == {'rep_Sites.shp', 'rep_Profiles.shp'}
    assert any('Boreholes' in s for s in skipped)
    for ext in ('.shp', '.shx', '.dbf', '.prj'):
        assert os.path.exists(str(tmp_path / f'rep_Sites{ext}'))


def test_export_gis_bundle(tmp_path, monkeypatch):
    _fake_session(monkeypatch)
    written, skipped = exports.export_gis_bundle(str(tmp_path), 'rep')
    names = {os.path.basename(p) for p in written}
    assert 'rep.gpkg' in names
    assert 'rep_Sites.shp' in names and 'rep_Profiles.shp' in names
    # simplekml is optional: the KMZ is written when installed, skipped (not failed) when not
    try:
        import simplekml  # noqa: F401
        assert 'rep.kmz' in names
    except ImportError:
        assert any('KMZ' in s for s in skipped)
    # the combined GeoPackage holds both layers
    import geopandas as gpd
    import pyogrio
    layers = pyogrio.list_layers(str(tmp_path / 'rep.gpkg'))[:, 0]
    assert set(layers) == {'Sites', 'Profiles'}
    gdf = gpd.read_file(str(tmp_path / 'rep.gpkg'), layer='Sites')
    assert len(gdf) == 3
    assert gdf.crs.to_epsg() == 4326


def test_export_gis_bundle_no_data(tmp_path, monkeypatch):
    import __main__
    monkeypatch.setattr(__main__.sesh, 'data', None, raising=False)
    monkeypatch.setattr(__main__.sesh, 'overview', None, raising=False)
    monkeypatch.setattr(__main__.sesh, 'lines', None, raising=False)
    monkeypatch.setattr(__main__.sesh, 'boreholes', None, raising=False)
    written, skipped = exports.export_gis_bundle(str(tmp_path), 'rep')
    assert written == []
    assert any(s.startswith('Sites') for s in skipped)
    assert any(s.startswith('Profiles') for s in skipped)
    assert any(s.startswith('Boreholes') for s in skipped)


def test_export_site_table_excel_no_data(tmp_path, monkeypatch):
    import __main__
    monkeypatch.setattr(__main__.sesh, 'site', None, raising=False)
    with pytest.raises(ValueError):
        exports.export_site_table_excel(str(tmp_path / 'sites.xlsx'))


def _fake_tem_session(monkeypatch):
    """a minimal __main__.sesh with TEM data (long table) and inverted models (long table)"""
    import __main__
    import numpy as np
    rows = []
    for s in (1, 2, 3):
        for sys_id, gates in ((0, 4), (1, 3)):
            for g in range(gates):
                rows.append({'site_id': s, 'system_id': sys_id, 'gate_id': g,
                             'time': 1e-4 * (g + 1), 'dbdt': 1e-6 * (g + 1), 'error': 5.0,
                             'dbdt_syn': 1e-6, 'misfit': 1.0, 'include': True,
                             'date': 20250227, 'daytime': 20250227.5,
                             'utm_x': 600000. + 100 * s, 'utm_y': 6210000. + 80 * s,
                             'latitude': 56.0 + 0.001 * s, 'longitude': 10.0 + 0.001 * s,
                             'elevation': 20. + s})
    data = pd.DataFrame(rows)
    mrows = [{'site_id': s, 'date': 20250227, 'daytime': 20250227.5,
              'latitude': 56.0 + 0.001 * s, 'longitude': 10.0 + 0.001 * s, 'elevation': 20. + s,
              'doi': 45.0, 'layer': k, 'resistivity': 10. * (k + 1), 'misfit': 1.1,
              'top_depth': t, 'bottom_depth': b, 'center_depth': (t + b) / 2}
             for s in (1, 2, 3) for k, (t, b) in enumerate([(0., 10.), (10., 25.), (25., 50.)])]
    models = pd.DataFrame(mrows)
    monkeypatch.setattr(__main__.sesh, 'data', data, raising=False)
    monkeypatch.setattr(__main__.sesh, 'models', models, raising=False)
    monkeypatch.setattr(__main__.sesh, 'save_dir', None, raising=False)


def test_export_gspy(tmp_path, monkeypatch):
    pytest.importorskip('gspy')
    import xarray as xr
    _fake_tem_session(monkeypatch)
    path = exports.export_gspy(str(tmp_path / 'rep.nc'), 'rep')
    assert os.path.exists(path)
    data = xr.open_dataset(path, group='survey/data/tem_data')
    assert {'site_id', 'time', 'dbdt', 'error', 'latitude', 'longitude'} <= set(data.variables)
    assert data.attrs['structure'] == 'tabular'
    assert data.attrs['method'] == 'electromagnetic, time domain'
    assert len(data['index']) == 21   # 3 sites x (4 + 3) gates
    models = xr.open_dataset(path, group='survey/models/inverted_models')
    assert models['resistivity'].dims == ('index', 'layer_depth')
    assert models.sizes['layer_depth'] == 3
    assert 'doi' in models.variables
    params = xr.open_dataset(path, group='survey/models/inverted_models/inversion_parameters')
    assert params.attrs['type'] == 'parameters'
    survey_attrs = xr.open_dataset(path, group='survey').attrs
    assert 'GS' in survey_attrs['conventions']


def test_export_gspy_data_only(tmp_path, monkeypatch):
    pytest.importorskip('gspy')
    import xarray as xr
    _fake_tem_session(monkeypatch)
    import __main__
    monkeypatch.setattr(__main__.sesh, 'models', None, raising=False)
    path = exports.export_gspy(str(tmp_path / 'rep.nc'), 'rep')
    assert 'dbdt' in xr.open_dataset(path, group='survey/data/tem_data').variables
    with pytest.raises(Exception):
        xr.open_dataset(path, group='survey/models/inverted_models')


def test_export_gspy_no_data(tmp_path, monkeypatch):
    pytest.importorskip('gspy')
    import __main__
    monkeypatch.setattr(__main__.sesh, 'data', None, raising=False)
    with pytest.raises(ValueError):
        exports.export_gspy(str(tmp_path / 'rep.nc'), 'rep')
