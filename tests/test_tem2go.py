import os
import sys
import zipfile

import numpy as np
import pytest

from app import usf, temframe

sys.modules.setdefault("usf", usf)
sys.modules.setdefault("temframe", temframe)
from app import tem2go

SAMPLE = os.path.join(os.path.dirname(__file__), '..', 'Data', 'TEM2Go_sample.zip')


@pytest.fixture(scope='module')
def files():
    with zipfile.ZipFile(SAMPLE) as z:
        return {name: z.read(name).decode() for name in z.namelist()}


def test_read_gex_system_description(files):
    gex = tem2go.read_gex(next(t for n, t in files.items() if n.endswith('.gex')))
    assert np.isclose(np.ptp(gex['loop'][:, 0]), 0.63)
    assert gex['turns'] == {0: 4, 1: 4}
    assert len(gex['gates'][0]) == 9 and len(gex['gates'][1]) == 16
    assert gex['channels'][0]['gate_factor'] == 1.05 and gex['channels'][1]['gate_factor'] == 1.08
    assert gex['channels'][0]['uniform_std'] == 0.03
    assert gex['rx_filters'] == [(1.0, 450000.0)]
    # the whole bipolar period, ending with the turn-off at 0
    assert gex['waveform'][1][:, 0].min() < -1e-3 and gex['waveform'][1][-1, 1] == 0


def test_from_files_averages_records_into_soundings(files):
    data, fwds, names = tem2go.from_files(files)
    assert names == ['TEM2Go 0.63x0.63 m loop, 9/16 gates'] and len(fwds) == 2
    sites = data.groupby('site_id')
    assert 15 < data['site_id'].nunique() < 30          # a 0.22 km run, a sounding every 10 m
    assert sites['moment'].nunique().eq(2).all()
    assert sites['daytime'].first().is_monotonic_increasing
    assert (data['error'] >= 3).all()                    # at least the uniform 3 %
    assert set(data['system_id']) == {0, 1}
    # scaled per amp and turn: LM (1 A) and HM (10 A) at the same order of magnitude where their gates overlap
    lm = data[(data.moment == 0) & data.time.between(2e-5, 3.6e-5)]['dbdt'].median()
    hm = data[(data.moment == 1) & data.time.between(2e-5, 3.6e-5)]['dbdt'].median()
    assert 0.2 < lm / hm < 5
    # early gates mostly kept, the noisy last ones mostly not
    early = data[(data.moment == 1) & (data.gate_id < 3)]['inuse_auto'].mean()
    late = data[(data.moment == 1) & (data.gate_id > 13)]['inuse_auto'].mean()
    assert early > 0.8 and late < 0.5


def test_forwards_give_one_value_per_gate(files):
    data, fwds, _ = tem2go.from_files(files)
    dmfwr = fwds[0] + fwds[1]
    depth = np.cumsum(np.logspace(0, 1.3, 31))
    response = np.asarray(dmfwr([50.] * 31, depth).exp())
    assert response.shape == (25,) and np.all(response > 0)
