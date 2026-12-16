import sys

import numpy as np
import pandas as pd

from app import basepanel

sys.modules.setdefault("basepanel", basepanel)
from app import usf

sys.modules.setdefault("usf", usf)
from app import temframe

sys.modules.setdefault("temframe", temframe)
from app import session

sys.modules.setdefault("session", session)
from app import map

sys.modules.setdefault("map", map)
from app import model

sys.modules.setdefault("model", model)
from app import inversion_panels

sys.modules.setdefault("inversion_panels", inversion_panels)
from app import panels

sys.modules.setdefault("panels", panels)


def _sounding_df():
    rows = []
    for s in (1, 2):
        for sys_id in (0, 1):
            for g in range(5):
                rows.append(dict(site_id=s, system_id=sys_id, gate_id=g,
                                 time=1e-4 * (g + 1) * (1 if sys_id == 0 else 10),
                                 dbdt=1e-6 * (g + 1), dbdt_syn=1e-6 * (g + 1), error=5.,
                                 error_lb=0., error_ub=0.,
                                 inuse_auto=True, inuse_manual=pd.NA, data_id=len(rows)))
    return pd.DataFrame(rows)


def test_rhoa_defaults_to_resistivity_with_clickable_y_title():
    rhoa = panels.rhoaSounding(dataframe=_sounding_df())
    assert rhoa.settings.quantity == 'resistivity'
    fig = rhoa.render()
    title = fig.layout.yaxis.title.text
    assert 'resistivity' in title.lower() and 'Ω·m' in title
    assert '▾' in title   # clickable, as axismenu.js expects
    menus = (fig.layout.meta or {}).get('menus', {})
    assert 'y' in menus and 'x' in menus
    assert menus['y']['target'] == {'type': 'settings-rhoa', 'key': 'quantity'}
    assert {o['value'] for o in menus['y']['options']} == {'resistivity', 'conductivity'}


def test_rhoa_conductivity_toggle():
    rhoa = panels.rhoaSounding(dataframe=_sounding_df())
    fig_rho = rhoa.render()
    y_rho = np.asarray(fig_rho.data[0].y, dtype=float)

    rhoa.settings.quantity = 'conductivity'   # what the axis menu sets via the settings component
    fig_sig = rhoa.render()
    assert 'conductivity' in fig_sig.layout.yaxis.title.text.lower()
    assert 'mS/m' in fig_sig.layout.yaxis.title.text
    y_sig = np.asarray(fig_sig.data[0].y, dtype=float)
    # apparent conductivity = 1000 / apparent resistivity [mS/m]
    assert np.allclose(y_rho * y_sig, 1000., rtol=1e-9)
    # the log y range flips around 3 (= log10 1000): log10(1000/rhoa) = 3 - log10(rhoa)
    r_rho = fig_rho.layout.yaxis.range
    r_sig = fig_sig.layout.yaxis.range
    assert r_sig[0] < r_sig[1]
    assert abs((r_sig[0] + r_sig[1]) - (6. - (r_rho[0] + r_rho[1]))) < 0.3
