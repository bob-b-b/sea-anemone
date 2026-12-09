import os
import sys

import pandas as pd
from pandas.testing import assert_frame_equal

from app import usf

sys.modules.setdefault("usf", usf)
from app import temframe

sys.modules.setdefault("temframe", temframe)
from app import basepanel

sys.modules.setdefault("basepanel", basepanel)
from app.session import Session


def test_session_save_and_load_round_trip(tmp_path):
    data = pd.DataFrame(
        {
            "site_id": [0, 0],
            "system_id": [0, 0],
            "gate_id": [0, 1],
            "dbdt": [1.25, 2.5],
            "error": [5.0, 6.0],
            "time": [1e-5, 2e-5],
            "inuse_auto": [True, True],
            "inuse_manual": [False, True],
            "date": [20261013, 20261013],
            "daytime": [1010.0, 1010.0],
            "latitude": [56.0, 56.0],
            "longitude": [10.0, 10.0],
            "elevation": [12.0, 12.0],
            "utm_x": [562000.0, 562000.0],
            "utm_y": [6210000.0, 6210000.0],
            "distance": [0.0, 0.0],
        }
    )
    models = pd.DataFrame(
        {
            "site_id": [0],
            "doi": [100.0],
            "layer": [0],
            "resistivity": [50.0],
        }
    )
    session = Session(data=data, models=models)
    folder = str(tmp_path) + os.sep

    session.save(folder)
    loaded = Session.from_folder(folder)

    assert_frame_equal(loaded.data, data, check_dtype=False)
    assert_frame_equal(loaded.models, models, check_dtype=False)
    assert loaded.site.loc[0, "site_id"] == 0
    assert loaded.site.loc[0, "doi"] == 100.0
    assert loaded.site.loc[0, "gates_used"] == 1


def upload(daytimes, date, instrument, longitude0):
    """data shaped like temframe.from_instruments output, one instrument, one gate per moment"""
    rows = []
    for site_id, daytime in enumerate(daytimes):
        for moment in (0, 1):
            rows.append({
                "site_id": site_id, "system_id": moment, "moment": moment, "gate_id": 0,
                "sys_gate": float(moment), "instrument": instrument, "dbdt": 1.0, "error": 5.0,
                "time": 1e-5, "inuse_auto": True, "inuse_manual": pd.NA, "date": date,
                "daytime": date * 100 + daytime, "latitude": 56.0, "longitude": longitude0 + site_id * 1e-3,
                "elevation": 0.0, "data_id": len(rows),
            })
    data = pd.DataFrame(rows)
    data["inuse_manual"] = data["inuse_manual"].astype("boolean")
    temframe.add_utm_and_distance(data)
    return data, [f"{instrument}-lm", f"{instrument}-hm"], [instrument]


def test_merge_upload_orders_sites_by_time_and_keeps_instruments_apart():
    session = Session()
    session.merge_upload(*upload([7.0, 8.0], 20251113, "3x3 m loop", 10.0))
    session.merge_upload(*upload([7.0], 20251105, "40x40 m loop", 11.0))   # an earlier day, another loop
    session.merge_upload(*upload([9.0], 20251113, "3x3 m loop", 12.0))     # same loop as the first upload

    data = session.data
    assert session.instrument_names == ["3x3 m loop", "40x40 m loop"]
    assert session.forwards == ["3x3 m loop-lm", "3x3 m loop-hm", "40x40 m loop-lm", "40x40 m loop-hm"]
    assert sorted(data["site_id"].unique()) == [0, 1, 2, 3]
    assert data.groupby("site_id")["daytime"].first().is_monotonic_increasing
    assert data.loc[data["site_id"] == 0, "instrument"].iloc[0] == "40x40 m loop"
    assert set(data.loc[data["instrument"] == "40x40 m loop", "system_id"]) == {2, 3}
    assert set(data.loc[data["instrument"] == "3x3 m loop", "system_id"]) == {0, 1}
    assert data["data_id"].is_unique
    assert session.instruments == ["3x3 m loop", "40x40 m loop"]