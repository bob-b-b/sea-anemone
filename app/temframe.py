from pandas import DataFrame
import pandas as pd
import numpy as np
import usf
import inspect
import torch
import os

def silence(s):
    pass

from anemone.inversion import LogResistivity
from anemone.inversion import fastJac, SCI

def make_log():
    from __main__ import sesh
    sesh.inv_status = []

    

def write_log(message):
    from __main__ import sesh
    sesh.inv_status.append(message)
    

def overview(temdf):
    values = ['date', 'daytime', 'latitude', 'longitude', 'elevation', 'utm_x', 'utm_y', 'distance']
    if 'instrument' in temdf.columns:
        values.append('instrument')
    df = temdf.pivot_table(index=['site_id'], values=values, aggfunc='first')
    if 'misfit' in temdf.columns:
        df['misfit'] = df.index.map(site_misfit(temdf))
    return df


def site_misfit(temdf):
    """mean data misfit of each site over its included (enabled) gates only, indexed by site_id. The map, the
    site table and the model rows all use this, so a site shows the same misfit everywhere."""
    misfit = temdf['misfit'].where(include_mask(temdf))
    return misfit.groupby(temdf['site_id']).mean()


def gate_misfit(temdf):
    """per-gate data misfit: |observed - predicted| / absolute data error"""
    dbdt = temdf['dbdt'].abs()
    return (dbdt - temdf['dbdt_syn'].abs()).abs() / (dbdt * temdf['error'] / 100.)


def clean_doi(doi, bottom, xy):
    """
    Make every DOI usable by the plots. calc_doi gives NaN (or an extreme value) for a site whose data has ~no
    sensitivity, e.g. with most of its gates disabled; plotted as-is that flips the model section's depth axis,
    breaks the below-DOI blanking and sends 'auto scale' to 100+ km. Invalid values (not finite, <= 0 or below the
    model bottom) are taken from the nearest site with a valid DOI, and every DOI is capped at its model's bottom.

    doi, bottom: one value per site; xy: (n_sites, 2) UTM positions in the same order.
    """
    doi = np.asarray(doi, dtype=float).copy()
    bottom = np.asarray(bottom, dtype=float)
    xy = np.asarray(xy, dtype=float)
    # a DOI just past the model bottom is only capped; one far beyond it is an extrapolation artefact
    valid = np.isfinite(doi) & (doi > 0) & (doi <= 1.5 * bottom)
    have_xy = np.isfinite(xy).all(axis=1)
    # also an outlier: far deeper than the DOIs around it (a sounding 4x deeper than its neighbours had no data to
    # support that)
    if (valid & have_xy).sum() > 5:
        from scipy.spatial import cKDTree
        pts = np.flatnonzero(valid & have_xy)
        k = min(6, len(pts))
        _, near = cKDTree(xy[pts]).query(xy[pts], k=k)
        neighbour_median = np.median(doi[pts][near[:, 1:]], axis=1)
        valid[pts[doi[pts] > 2.5 * neighbour_median]] = False
    source, target = valid & have_xy, ~valid & have_xy
    if source.any() and target.any():
        from scipy.spatial import cKDTree
        _, nearest = cKDTree(xy[source]).query(xy[target])
        doi[target] = doi[source][nearest]
    # nothing to borrow from: show the whole model as unresolved rather than as fully resolved
    doi[~np.isfinite(doi)] = 0.
    return np.minimum(doi, bottom)


def apply_slope_filter(temdf, threshold=1.0, min_points=5):
    """
    Disable datapoints after a large slope change in log-log space.

    Parameters
    ----------
    threshold : float
        Maximum allowed absolute change in slope between adjacent segments.
        If exceeded, all subsequent gates are disabled.
    min_points : int
        Minimum number of valid points required before slope checking begins.
    """

    if 'inuse_auto' not in temdf.columns:
        raise ValueError("Column 'inuse_auto' not found.")

    # high moment of every instrument (system_id is 2*instrument + moment)
    for (site, system), df_grp in temdf[moment_of(temdf) == 1].groupby(['site_id', 'system_id']):

        df_grp = df_grp.sort_values('time')

        # Remove invalid rows
        df_valid = df_grp[
            (df_grp['dbdt'] > 0) &
            np.isfinite(df_grp['time']) &
            np.isfinite(df_grp['dbdt'])
        ]

        if len(df_valid) < min_points:
            continue

        log_t = np.log10(df_valid['time'].values)
        log_y = np.log10(np.abs(df_valid['dbdt'].values))

        # Compute segment slopes
        dt = np.diff(log_t)
        dy = np.diff(log_y)

        # Avoid divide-by-zero
        valid = dt != 0
        slopes = np.zeros_like(dy)
        slopes[valid] = dy[valid] / dt[valid]

        # Change in slope
        dslopes = np.abs(np.diff(slopes))

        # Find first large slope jump
        bad_idx = np.where(dslopes > threshold)[0]

        if len(bad_idx) == 0:
            continue

        # Index in original group where breakdown begins
        cutoff_local = bad_idx[0] + 2  # +2 due to double diff

        cutoff_index = df_valid.index[cutoff_local]

        # Disable all later points
        mask = (temdf.index >= cutoff_index) & \
            (temdf['site_id'] == site) & \
            (temdf['system_id'] == system)

        temdf.loc[mask, 'inuse_manual'] = False

    return temdf

def from_usfzip(zip_path):
    with open(zip_path, 'rb') as f:
        zip_bytes = f.read()
    return from_zip_content(zip_bytes)


# --------------------------------------------------------------------------
# Instruments
# --------------------------------------------------------------------------
# A survey can mix soundings made with different loop sizes (e.g. the 3x3 m sTEM profiler and a 40x40 m loop) or
# gate configurations. Gate times, waveform and loop geometry are baked into the forward operators, so each such
# instrument gets its own pair of operators (low and high moment) and is inverted on its own. In the data table an
# instrument's moments are system_id 2*i (low) and 2*i+1 (high), i being its index in the instrument list.

def instrument_name(lm, hm):
    loop = np.atleast_1d(getattr(lm, 'loop_size', [np.nan])).astype(float)
    side = f'{loop[0]:g}x{loop[-1]:g} m loop' if np.isfinite(loop).all() else 'unknown loop'
    return f'{side}, {int(lm.points)}/{int(hm.points)} gates'


def split_moments(sweeps):
    """Low and high moment sweeps of one USF file, as two lists: grouped by gate count, or, when both moments have
    the same number of gates, paired in file order. The moment with the earlier first gate is the low moment.
    Returns None if the file is not made of low + high moment pairs."""
    groups = {}
    for swp in sweeps:
        groups.setdefault(int(swp.points), []).append(swp)
    if len(groups) == 1 and len(sweeps) % 2 == 0 and len(sweeps) > 0:
        groups = {0: sweeps[0::2], 1: sweeps[1::2]}
    if len(groups) != 2:
        return None
    first, second = groups.values()
    if len(first) != len(second):
        return None
    if np.nanmin(second[0].time) < np.nanmin(first[0].time):
        first, second = second, first
    return first, second


def group_by_instrument(files):
    """{instrument name: ([low moment sweeps], [high moment sweeps])} from {file name: sweeps of that file}"""
    instruments = {}
    for fname, sweeps in files.items():
        moments = split_moments(sweeps)
        if moments is None:
            print(f'Ignoring {fname}: expected low + high moment sweep pairs, found {len(sweeps)} sweep(s).')
            continue
        lm, hm = moments
        name = instrument_name(lm[0], hm[0])
        group = instruments.setdefault(name, ([], []))
        group[0].extend(lm)
        group[1].extend(hm)
    return instruments


def from_zip_content(zip_content):
    """(data, forwards, instrument_names) from a zip of USF files, as uploaded (base64 data URL) or as bytes"""
    import zipfile
    import io
    import base64

    if isinstance(zip_content, str):
        zip_bytes = base64.b64decode(zip_content.split(',')[-1])
    else:
        zip_bytes = zip_content

    files = {}
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as z:
        for fname in [x for x in z.namelist() if x.lower().endswith('.usf')]:
            with z.open(fname, 'r') as f:
                files[fname] = usf.Sweep.from_buffer(f, combine=False)
    return from_instruments(group_by_instrument(files))


def from_usf_folder(folder_path):
    """(data, forwards, instrument_names) from a plain folder of .usf files (the unzipped data), searched
    recursively like a zip's namelist, so per-day subfolders are picked up too"""
    files = {}
    for root, _dirs, names in os.walk(folder_path):
        for fname in [f for f in names if f.lower().endswith('.usf')]:
            path = os.path.join(root, fname)
            with open(path, 'rb') as f:
                files[path] = usf.Sweep.from_buffer(f, combine=False)
    return from_instruments(group_by_instrument(files))


def from_sweeps(sweeps, folder_path=None):
    """(data, forwards, instrument_names) from the sweeps of one instrument (low and high moment, any order)"""
    return from_instruments(group_by_instrument({folder_path or 'sweeps': sweeps}))


def from_instruments(instruments):
    """
    One data table for all instruments, plus their forward operators.

    Sites are numbered in the order they were measured, across days and instruments (date, then time of day), so
    site_id follows the survey however the files were named or split.

    Returns (data, forwards, instrument_names): forwards holds the low and high moment operators of every
    instrument back to back ([inst0_lm, inst0_hm, inst1_lm, ...]), instrument_names the instrument of each pair.
    """
    if not instruments:
        raise ValueError('No low + high moment sounding data found.')
    tables, forwards, names = [], [], []
    for i, name in enumerate(sorted(instruments)):
        lm_sweeps, hm_sweeps = instruments[name]
        table, fwr_lm, fwr_hm = _instrument_table(lm_sweeps, hm_sweeps, name, system_offset=2 * i)
        tables.append(table)
        forwards += [fwr_lm, fwr_hm]
        names.append(name)
    data = pd.concat(tables, ignore_index=True)

    # chronological site ids over all instruments ('daytime' is date*100 + hour of day)
    keys = data.groupby(['instrument', 'site_id'])['daytime'].first().sort_values(kind='stable')
    new_id = pd.Series(np.arange(len(keys)), index=keys.index)
    data['site_id'] = new_id.reindex(pd.MultiIndex.from_arrays([data['instrument'], data['site_id']])).values

    data.sort_values(by=['site_id', 'system_id', 'gate_id'], inplace=True, kind='stable')
    data.reset_index(drop=True, inplace=True)
    data['data_id'] = np.arange(len(data))
    add_utm_and_distance(data)
    data = apply_slope_filter(data, threshold=1.2)
    return data, forwards, names


def _instrument_table(lm_sweeps, hm_sweeps, name, system_offset=0):
    """data table and (low, high moment) forward operators of one instrument's soundings"""
    lm = usf.Sweep.combine_sweeps(lm_sweeps)
    hm = usf.Sweep.combine_sweeps(hm_sweeps)
    lm.data, hm.data = np.atleast_2d(lm.data), np.atleast_2d(hm.data)
    lm.time, hm.time = np.atleast_2d(lm.time), np.atleast_2d(hm.time)
    lm.error, hm.error = np.atleast_2d(lm.error), np.atleast_2d(hm.error)

    # sites whose high moment starts out negative were recorded with flipped polarity
    flip = np.nanmean(hm.data[:, :10], axis=1) < 0
    lm.data[flip] *= -1
    hm.data[flip] *= -1
    print(f'[{name}] Flipped signs for {np.sum(flip)} sites based on HM polarity.')

    date = np.atleast_1d(lm.date).astype(float)
    daytime = date * 100 + np.atleast_1d(lm.daytime).astype(float)   # sortable across days
    site_id = np.empty(len(daytime), dtype=int)
    site_id[np.argsort(daytime, kind='stable')] = np.arange(len(daytime))
    location = np.atleast_2d(lm.location)

    def moment_table(swp, moment):
        n_sites, n_gates = swp.data.shape
        rep = lambda values: np.repeat(np.asarray(values), n_gates)
        return DataFrame({
            'site_id': rep(site_id),
            'dbdt': swp.data.flatten(),
            'error': swp.error.flatten(),
            'inuse_auto': True,
            'inuse_manual': np.nan,
            'time': swp.time.flatten(),
            'gate_id': np.tile(np.arange(n_gates), n_sites),
            'system_id': system_offset + moment,
            'moment': moment,
            'instrument': name,
            'date': rep(date.astype(int)),
            'latitude': rep(location[:, 1]),
            'longitude': rep(location[:, 0]),
            'elevation': rep(location[:, 2]),
            'daytime': rep(daytime),
        })

    df_data = pd.concat([moment_table(lm, 0), moment_table(hm, 1)], ignore_index=True)
    # no manual flag yet (NA); the nullable dtype keeps NA next to True/False
    df_data['inuse_manual'] = df_data['inuse_manual'].astype('boolean')
    df_data.loc[df_data['dbdt'] <= 0, 'inuse_manual'] = False
    df_data['error_lb'] = df_data['dbdt'] - df_data['dbdt'] / (1. + df_data['error'] / 100.)
    df_data['error_ub'] = df_data['dbdt'] * (1. + df_data['error'] / 100.) - df_data['dbdt']
    with np.errstate(divide='ignore'):
        df_data['log10_dbdt'] = np.log10(np.abs(df_data['dbdt']))
    df_data['sys_gate'] = df_data['system_id'] + df_data['gate_id'] / 1e6

    # each moment's operator from its own sweep: sweep2fwr groups by gate count, so a combined call would merge
    # low and high moment when they have the same number of gates
    fwr_lm, = usf.sweep2fwr([lm_sweeps[0]])
    fwr_hm, = usf.sweep2fwr([hm_sweeps[0]])
    fwr_lm.source, fwr_lm.receiver, fwr_lm.filterfunc = fwr_hm.source, fwr_hm.receiver, fwr_hm.filterfunc
    return df_data, fwr_lm, fwr_hm


def add_utm_and_distance(df_data):
    """utm_x/utm_y/zone (one zone for the whole survey) and the distance travelled along the survey, in site order"""
    import utm
    ok = (~np.isnan(df_data['latitude']) & ~np.isnan(df_data['longitude'])).values
    df_data['utm_x'] = np.nan
    df_data['utm_y'] = np.nan
    df_data['zone_number'] = np.nan
    df_data['zone_letter'] = None
    df_data['distance'] = np.nan
    if not ok.any():
        return df_data
    utmx, utmy, zone_number, zone_letter = utm.from_latlon(df_data['latitude'].values[ok], df_data['longitude'].values[ok])
    df_data.loc[ok, 'utm_x'] = np.round(utmx, 1)
    df_data.loc[ok, 'utm_y'] = np.round(utmy, 1)
    df_data.loc[ok, 'zone_number'] = zone_number
    df_data.loc[ok, 'zone_letter'] = zone_letter
    sites = df_data.loc[ok].groupby('site_id')[['utm_x', 'utm_y']].first()
    step = np.hypot(sites['utm_x'].diff().fillna(0), sites['utm_y'].diff().fillna(0))
    df_data['distance'] = df_data['site_id'].map(pd.Series(np.round(np.cumsum(step.values), 1), index=sites.index))
    return df_data


def moment_of(df):
    """0 for low moment, 1 for high moment rows (sessions saved before the 'moment' column: system_id 0/1)"""
    if 'moment' in df.columns:
        return df['moment']
    return df['system_id'] % 2

def include_mask(df):
    """whether each data point is used: the manual flag where one is set (inuse_manual, nullable 'boolean': True,
    False or NA), otherwise the automatic processing flag"""
    return df['inuse_manual'].astype('boolean').fillna(df['inuse_auto'].astype(bool)).astype(bool)

def disable(temdf, data_ids):
    temdf['inuse_manual'] = temdf['inuse_manual'].mask(temdf['data_id'].isin(data_ids), False)
    return temdf

def enable(temdf, data_ids):
    temdf['inuse_manual'] = temdf['inuse_manual'].mask(temdf['data_id'].isin(data_ids), True)
    return temdf

@classmethod
def from_pandas(cls, dataframe, **kwargs):
    return cls(dataframe, **kwargs)

@classmethod
def load(cls, file_path):
    df = pd.read_csv(file_path)
    return cls.from_pandas(df)

def invert_individually(temdf, dmfwr, res_start, vc=0.4, hc=0.4, max_iterations=50):
    df_data = temdf.copy()
    df_overview = overview(df_data)

    df_data['include'] = include_mask(df_data)

    df_data['dbdt_syn'] = df_data['dbdt']*np.nan
    pivot_multi = df_data[(df_data['site_id']>-1)*(df_data['gate_id']>-1)].pivot_table(
        index=['site_id'],
        columns=['sys_gate'],
        values=['dbdt', 'error', 'include', 'data_id'],
    )
    pivot_multi['site_id'] = pivot_multi.index

    pivot_multi.columns = [f'{val}_{col}' for val, col in pivot_multi.columns]

    assert len(pivot_multi) == len(df_overview), "Expected 4 columns in pivot_multi"

    pivot_multi.sort_values(by='site_id', inplace=True)
    df_overview.sort_values(by='site_id', inplace=True)        
    results = []
    for i,((id_row, row), (id_meta, row_meta)) in enumerate(zip(pivot_multi.iterrows(), df_overview.iterrows())):
        assert id_meta == id_row, "Site ID mismatch between row and metadata"

        dbdt_values  = row.filter(like='dbdt_').values
        error_values = row.filter(like='error_').values
        include_values = row.filter(like='include_').values
        data_id = row.filter(like='data_id_').values

        d_obs = torch.from_numpy(dbdt_values).abs().log()
        d_err = torch.from_numpy(np.log1p(error_values/100.))
        included = include_values.astype(bool)
        d_err[~included] = torch.inf  # Set error to zero for included measurements

        inv = fastJac(d_obs, d_err, res_start, dmfwr, logger=print)
        inv.data_misfit_acceptance_threshold = 0.95
        res_mod = inv.invert(iter_cap=10)



        d_syn = inv.forward(*res_mod.mod).exp()
        df_data.loc[data_id, 'dbdt_syn'] = d_syn.numpy()

        rho,thick = res_mod.mod
        row_meta['site_id'] = id_meta
        row_meta['resistivity'] = rho.detach().cpu().numpy().tolist()
        row_meta['thickness'] = thick.detach().cpu().numpy().tolist()
        results.append(row_meta.to_dict())
        print(f'{i+1:02d} of {len(pivot_multi):02d}', flush=True, end='\r')

    df_resmod = pd.DataFrame(results)

    rows = []
    for _, row in df_resmod.iterrows():
        site_id = row['site_id']
        resistivities = row['resistivity']
        thicknesses = row['thickness']
        tops = np.concatenate([[0], np.cumsum(thicknesses)[:-1]])
        bottoms = np.cumsum(thicknesses)
        bottoms[-1] = bottoms[-1]*1.1
        for i, (rho, top, bottom) in enumerate(zip(resistivities, tops, bottoms)):
            rows.append({
                'site_id': site_id,
                'daytime': row['daytime'],
                'date': row['date'],
                'latitude': row['latitude'],
                'longitude': row['longitude'],
                'elevation': row['elevation'],
                'layer': i,
                'resistivity': rho,
                'top_depth': top,
                'bottom_depth': bottom,
                'center_depth': (top + bottom) / 2
            })

        df_layers = DataFrame(rows)
    return df_layers, df_data


class NoDataError(ValueError):
    """raised when a site (or every site) has no enabled data left to invert"""


def get_site_data(temdf, site_id):
    df_data     = temdf[temdf['site_id']==site_id].copy()
    df_data     = df_data[df_data['gate_id']>-1]
    df_data['include'] = include_mask(df_data)
    df_data.sort_values('data_id', inplace=True)
    dbdt=df_data['dbdt'].values
    d_obs = torch.from_numpy(np.abs(dbdt)).log()
    d_err = torch.from_numpy(np.log1p(df_data['error'].values/100))
    include_values = torch.from_numpy(df_data['include'].values.astype(bool))

    d_err[include_values==0] = torch.inf
    d_err[dbdt<0] = torch.inf
    return d_obs, d_err, df_data


def layer_rows(meta, rho, thick, misfit, doi):
    """model table rows (one per layer) of one site"""
    misfit = round(float(misfit), 2)  # as in the site table (session.rounded_nanmean), so the map shows the same value
    rho = np.asarray(rho, dtype=float)
    bottoms = np.cumsum(np.asarray(thick, dtype=float))
    tops = np.concatenate([[0.], bottoms[:-1]])
    return [{
        'site_id': meta['site_id'],
        'daytime': meta['daytime'],
        'date': meta['date'],
        'latitude': meta['latitude'],
        'longitude': meta['longitude'],
        'elevation': meta['elevation'],
        'doi': doi,
        'layer': i,
        'resistivity': r,
        'misfit': misfit,
        'top_depth': top,
        'bottom_depth': bottom,
        'center_depth': (top + bottom) / 2,
    } for i, (r, top, bottom) in enumerate(zip(rho, tops, bottoms))]


def invert(temdf, dmfwr, res_start, vc=0.5, hc=0.8, max_iterations=50):
    """
    Spatially constrained inversion of all sites of one instrument (dmfwr is that instrument's forward operator).
    Sites without any enabled data are left out: they have nothing to fit, and given to SCI they would only get a
    model interpolated from their neighbours that looks like a real result. They get no model rows and no
    dbdt_syn. Returns (model table, data table with dbdt_syn/misfit, site overview).
    """
    make_log()
    df_data = temdf.copy()
    df_data['include'] = include_mask(df_data)
    df_data['dbdt_syn'] = np.nan
    usable = df_data[(df_data['site_id'] > -1) & (df_data['gate_id'] > -1)]
    has_data = usable.groupby('site_id')['include'].any()
    sites = has_data.index[has_data.values]
    if len(sites) == 0:
        raise NoDataError('No site has enabled data to invert.')
    skipped = has_data.index[~has_data.values].tolist()
    if skipped:
        print(f'Skipping {len(skipped)} site(s) without enabled data: {skipped}')

    pivot = usable[usable['site_id'].isin(sites)].pivot_table(
        index='site_id', columns='sys_gate', values=['dbdt', 'error', 'include', 'data_id'])
    df_overview = overview(df_data).loc[pivot.index]

    inv_list = []
    for site_id, row in pivot.iterrows():
        # a gate this site lacks (NaN) gets a dummy value; its infinite error below gives it no weight
        d_obs = torch.from_numpy(np.nan_to_num(row['dbdt'].values.astype(float), nan=1.)).abs().log()
        d_err = torch.from_numpy(np.log1p(row['error'].values.astype(float) / 100.))
        d_err[~(row['include'].values == 1)] = torch.inf  # disabled (or missing) gates carry no weight
        inv_list.append(fastJac(d_obs, d_err, res_start.copy(), dmfwr.copy(), logger=silence))

    inv = SCI(inv_list, x=df_overview['utm_x'].values, y=df_overview['utm_y'].values, log=write_log)
    inv.reuse_jac = True
    inv.vertical_smoothness = vc
    inv.horizontal_smoothness = hc
    res_mods = inv.invert(iter_cap=max_iterations)

    for i, (site_id, row) in enumerate(pivot.iterrows()):
        data_id = row['data_id'].values
        ok = np.isfinite(data_id)
        df_data.loc[data_id[ok].astype(int), 'dbdt_syn'] = inv._dpredgrid[i].exp().numpy()[ok]

    df_data['misfit'] = gate_misfit(df_data)
    misfit = site_misfit(df_data)

    # one DOI per site, in site order (SCI.invert keeps them in the order of inv_list)
    models = [res_mod.mod for res_mod in res_mods]
    thick = [m[1].detach().cpu().numpy() for m in models]
    doi = clean_doi([float(d) for d in inv.doi], [t.sum() for t in thick], df_overview[['utm_x', 'utm_y']].values)

    rows = []
    for i, site_id in enumerate(pivot.index):
        meta = df_overview.loc[site_id].to_dict()
        meta['site_id'] = site_id
        rows += layer_rows(meta, models[i][0].detach().cpu().numpy(), thick[i], misfit.get(site_id, np.nan), doi[i])
        print(f'Inversion for site {site_id} completed.')

    df_overview = overview(df_data)
    df_overview['doi'] = df_overview.index.map(pd.Series(doi, index=pivot.index))
    return DataFrame(rows), df_data, df_overview


def invert_site(temdf, dmfwr, site_id, vc=0.4, res_start=100., max_iterations=20):
    d_obs, d_err, df_site = get_site_data(temdf, site_id)
    if not np.isfinite(d_err.numpy()).any():
        raise NoDataError(f'Site {site_id} has no enabled data: all of its gates were disabled in Process.')

    if res_start is None or isinstance(res_start, float):
        t_max = df_site['time'].max()
        d_max = (t_max*4e6)**0.5
        n_layers = 30
        thk = 1.+torch.logspace(-0.5, np.log10(d_max-n_layers+1), n_layers).diff()
        res_start = LogResistivity.smooth(torch.ones(n_layers)*(40. if res_start is None else res_start), thk.cumsum(0))

    inv1 = fastJac(d_obs, d_err, res_start, dmfwr)
    inv1.vertical_smoothness=vc

    res_mod=inv1.invert(iter_cap=max_iterations)
    d_syn = inv1.data_predicted.exp()
    df_site.loc[:, 'dbdt_syn'] = d_syn.numpy()
    df_site['misfit'] = gate_misfit(df_site)
    misfit = site_misfit(df_site).get(site_id, np.nan)

    rho, thick = [x.detach().cpu().numpy() for x in res_mod.mod]
    meta = df_site.iloc[0].to_dict()
    xy = df_site[['utm_x', 'utm_y']].values[:1] if {'utm_x', 'utm_y'} <= set(df_site.columns) else np.zeros((1, 2))
    doi = clean_doi([float(inv1.doi)], [thick.sum()], xy)[0]
    return DataFrame(layer_rows(meta, rho, thick, misfit, doi)), df_site, inv1
