import numpy as np
import pytest

from app import boreholes

BOR = """
BoreholeNo=B1
XUTM=531000.0
YUTM=6299000.0
Elevation=25.3
UTMZone=32
Datum=WGS84
Top  Bottom  LayerDescription  RockType
0    2.5     "Top soil"        Unspecified
2.5  10      "Clay"            Cl
10   31.2    "Sand"

BoreholeNo=B2
XUTM=531200
YUTM=6299100
Elevation=24
UTMZone=33S
Top Bottom LayerDescription RockType
0 4 "Clay" Cl

BoreholeNo=broken
XUTM=abc
"""


def test_read_bor_reads_every_layer_and_position():
    bh = boreholes.read_bor(BOR)
    assert sorted(bh['bh_id'].unique()) == ['B1', 'B2']
    b1 = bh[bh['bh_id'] == 'B1']
    assert b1['top'].tolist() == [0, 2.5, 10] and b1['bottom'].tolist() == [2.5, 10, 31.2]
    assert b1['description'].tolist() == ['Top soil', 'Clay', 'Sand']
    assert b1['rock_type'].iloc[2] == 'Unspecified'
    assert 56 < b1['latitude'].iloc[0] < 57 and 9 < b1['longitude'].iloc[0] < 10
    # zone 33S is in the southern hemisphere
    assert bh.loc[bh['bh_id'] == 'B2', 'latitude'].iloc[0] < 0


def test_read_bor_without_boreholes_raises():
    with pytest.raises(ValueError):
        boreholes.read_bor('nothing here')


def test_rock_colours_are_stable_and_distinct():
    bh = boreholes.read_bor(BOR)
    colours = boreholes.rock_colors(bh)
    assert set(colours) == {'Top soil', 'Clay', 'Sand'}
    assert len(set(colours.values())) == 3
    assert colours == boreholes.rock_colors(bh)


def test_borehole_sites_summarises_each_borehole():
    sites = boreholes.borehole_sites(boreholes.read_bor(BOR)).set_index('bh_id')
    assert sites.loc['B1', 'depth'] == 31.2
    assert np.isclose(sites.loc['B1', 'elevation'], 25.3)


DUPLICATE = """
$BOREHOLE
BoreholeNo=F1
XUTM=541919.66
YUTM=1358939.14
Elevation=596
UTMZone=37
Top Bottom LayerDescription RockType
0 2 "top soil" Tops

$BOREHOLE
BoreholeNo=F1
XUTM=534355.87
YUTM=1358945.93
Elevation=582
UTMZone=37
Top Bottom LayerDescription RockType
0 2 "top soil" Tops
2 69 "granite" Fres
"""


def test_the_same_name_twice_keeps_both_boreholes():
    sites = boreholes.borehole_sites(boreholes.read_bor(DUPLICATE)).set_index('bh_id')
    assert list(sites.index) == ['F1', 'F1 (2)']
    assert sites.loc['F1', 'depth'] == 2 and sites.loc['F1 (2)', 'depth'] == 69


def test_location_check_points_to_the_right_utm_zone():
    import utm
    bh = boreholes.read_bor(DUPLICATE)
    text, far = boreholes.location_check(bh)
    assert not far and 'UTM zone 37' in text
    # soundings where the boreholes would be in zone 34
    lat, lon = utm.to_latlon(bh['x'].values, bh['y'].values, 34, northern=True)
    text, far = boreholes.location_check(bh, lat, lon)
    assert far and 'UTMZone=34' in text
    _, far = boreholes.location_check(bh, bh['latitude'].values, bh['longitude'].values)
    assert not far
