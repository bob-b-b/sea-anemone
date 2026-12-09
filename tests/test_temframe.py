import sys
from types import SimpleNamespace

import numpy as np
import pytest

from app import usf

sys.modules["usf"] = usf
from app import temframe


def make_sweep(points, data, daytime, longitude, date=20261013, loop=3.0, first_time=1e-5):
    sweep = usf.Sweep(
        data=np.asarray(data, dtype=float),
        time=np.array([first_time, 2 * first_time]),
        error=np.array([5.0, 5.0]),
        quality=np.array([True, True]),
        tx_ramp=np.array([0.0, 1.0, 0.0]),
        tx_ramp_time=np.array([0.0, 1e-5, 2e-5]),
        current=1.0,
        frequency=25.0,
        is_noise=False,
        field_shift_factor=1.0,
        time_delay=0.0,
        ramp_time=1e-5,
        tx_turnontime=1e-5,
        ramp_time_on=2e-5,
        number=1,
        channel=1,
        low_pass=np.array([1000.0, 2.0]),
        points=points,
    )
    sweep.date = date
    sweep.daytime = daytime
    sweep.location = np.array([longitude, 56.0, 10.0])
    sweep.loop_size = np.array([loop, loop])
    return sweep


@pytest.fixture
def fake_forwards(monkeypatch):
    monkeypatch.setattr(
        usf,
        "sweep2fwr",
        lambda sweeps: [SimpleNamespace(source=None, receiver=None, filterfunc=None, points=s.points) for s in sweeps],
    )


def sounding(daytime, longitude, date=20261013, loop=3.0, lm_points=2, hm_points=3, scale=1.0):
    """the two sweeps (low, high moment) of one USF file"""
    return [
        make_sweep(lm_points, np.arange(1, 3) * scale, daytime, longitude, date=date, loop=loop, first_time=1e-6),
        make_sweep(hm_points, np.arange(1, 3) * scale * 100, daytime, longitude, date=date, loop=loop, first_time=1e-5),
    ]


def test_combine_sweeps_stacks_site_data():
    first = make_sweep(2, [10, 20], daytime=100, longitude=10.0)
    second = make_sweep(2, [30, 40], daytime=200, longitude=10.001)

    combined = usf.Sweep.combine_sweeps([first, second])

    assert combined.data.shape == (2, 2)
    np.testing.assert_array_equal(combined.data, [[10, 20], [30, 40]])
    np.testing.assert_array_equal(combined.time, [[1e-5, 2e-5], [1e-5, 2e-5]])
    np.testing.assert_array_equal(combined.daytime, [100, 200])


def test_from_sweeps_preserves_measurement_table_invariants(fake_forwards):
    sweeps = [
        make_sweep(2, [10, 20], daytime=100, longitude=10.0),
        make_sweep(2, [30, 40], daytime=200, longitude=10.001),
        make_sweep(3, [100, 200], daytime=100, longitude=10.0),
        make_sweep(3, [300, 400], daytime=200, longitude=10.001),
    ]

    data, forwards, names = temframe.from_sweeps(sweeps)

    assert len(forwards) == 2
    assert len(names) == 1
    assert len(data) == 8
    assert set(data["site_id"]) == {0, 1}
    assert set(data["system_id"]) == {0, 1}
    assert set(data["gate_id"]) == {0, 1}
    assert not data.duplicated(["site_id", "system_id", "gate_id"]).any()
    assert data.groupby(["site_id", "system_id"]).size().eq(2).all()

    values = data.set_index(["site_id", "system_id", "gate_id"])["dbdt"]
    np.testing.assert_array_equal(values.loc[0, 0].to_numpy(), [10, 20])
    np.testing.assert_array_equal(values.loc[1, 0].to_numpy(), [30, 40])
    np.testing.assert_array_equal(values.loc[0, 1].to_numpy(), [100, 200])
    np.testing.assert_array_equal(values.loc[1, 1].to_numpy(), [300, 400])


def test_sites_are_numbered_in_measurement_order_across_days(fake_forwards):
    # a later day measured earlier in the day must still come after the first day
    files = {
        "day2_early.usf": sounding(daytime=5.5, longitude=10.002, date=20251113),
        "day1_late.usf": sounding(daytime=7.5, longitude=10.001, date=20251105),
        "day1_early.usf": sounding(daytime=7.0, longitude=10.000, date=20251105),
    }
    data, _, _ = temframe.from_instruments(temframe.group_by_instrument(files))
    order = data.groupby("site_id")["longitude"].first()
    np.testing.assert_allclose(order.to_numpy(), [10.000, 10.001, 10.002])
    assert data.groupby("site_id")["date"].first().is_monotonic_increasing


def test_instruments_with_different_loops_get_their_own_forwards(fake_forwards):
    files = {
        "small_a.usf": sounding(daytime=7.0, longitude=10.000, loop=3.0),
        "big_a.usf": sounding(daytime=7.5, longitude=10.001, loop=40.0, lm_points=4, hm_points=5),
        "small_b.usf": sounding(daytime=8.0, longitude=10.002, loop=3.0),
    }
    data, forwards, names = temframe.from_instruments(temframe.group_by_instrument(files))

    assert len(names) == 2 and len(forwards) == 4
    for i, name in enumerate(names):
        rows = data[data["instrument"] == name]
        assert set(rows["system_id"]) == {2 * i, 2 * i + 1}
        assert set(rows.loc[rows["moment"] == 0, "system_id"]) == {2 * i}
    assert data["site_id"].nunique() == 3
    assert data.groupby("site_id")["instrument"].nunique().eq(1).all()
    # the 40 m loop sounding is the second one measured
    assert "40x40" in data.loc[data["site_id"] == 1, "instrument"].iloc[0]


def test_moments_with_the_same_number_of_gates_are_told_apart(fake_forwards):
    files = {"a.usf": sounding(daytime=7.0, longitude=10.0, lm_points=2, hm_points=2)}
    data, forwards, names = temframe.from_instruments(temframe.group_by_instrument(files))
    assert len(forwards) == 2
    lm = data[data["moment"] == 0]
    hm = data[data["moment"] == 1]
    assert lm["time"].min() < hm["time"].min()
    assert (hm["dbdt"].to_numpy() > lm["dbdt"].to_numpy()).all()


def test_files_without_both_moments_are_ignored(fake_forwards):
    files = {
        "good.usf": sounding(daytime=7.0, longitude=10.0),
        "lm_only.usf": sounding(daytime=7.5, longitude=10.1)[:1],
    }
    data, _, _ = temframe.from_instruments(temframe.group_by_instrument(files))
    assert data["site_id"].nunique() == 1


def test_clean_doi_fills_invalid_values_from_the_nearest_site():
    xy = np.array([[0, 0], [10, 0], [100, 0], [110, 0]], dtype=float)
    bottom = np.array([180, 180, 180, 180], dtype=float)
    doi = temframe.clean_doi([50, np.nan, 120_000, 250], bottom, xy)
    # NaN -> nearest valid (site 0); absurd value -> nearest valid (site 3); a DOI a bit past the model bottom is capped
    np.testing.assert_allclose(doi, [50, 50, 180, 180])


def test_clean_doi_replaces_a_doi_far_deeper_than_its_neighbours():
    xy = np.column_stack([np.arange(8) * 10., np.zeros(8)])
    doi = temframe.clean_doi([40, 42, 38, 170, 41, 39, 40, 43], np.full(8, 180.), xy)
    assert doi[3] < 50
    np.testing.assert_allclose(np.delete(doi, 3), [40, 42, 38, 41, 39, 40, 43])


def test_site_misfit_uses_enabled_gates_only():
    import pandas as pd
    df = pd.DataFrame({
        "site_id": [0, 0, 0],
        "misfit": [1.0, 3.0, 100.0],
        "inuse_auto": [True, True, True],
        "inuse_manual": pd.array([pd.NA, pd.NA, False], dtype="boolean"),
    })
    assert temframe.site_misfit(df).loc[0] == 2.0


def test_from_usf_folder_reads_plain_and_subfolders(tmp_path, fake_forwards, monkeypatch):
    """a plain (unzipped) folder of .usf files loads like a zip: recursively, one sounding per lm+hm pair"""
    import os
    day1 = tmp_path / "day1"
    day1.mkdir()
    (tmp_path / "a.usf").write_bytes(b"x")
    (day1 / "b.usf").write_bytes(b"x")
    (tmp_path / "notes.txt").write_text("not data")

    by_name = {"a.usf": sounding(100, 10.0), "b.usf": sounding(200, 10.001)}
    monkeypatch.setattr(usf.Sweep, "from_buffer",
                        lambda f, combine=False: by_name[os.path.basename(f.name)])

    data, forwards, names = temframe.from_usf_folder(str(tmp_path))

    assert len(names) == 1
    assert len(forwards) == 2
    assert set(data["site_id"]) == {0, 1}
    assert not data.duplicated(["site_id", "system_id", "gate_id"]).any()
