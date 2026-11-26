"""
TEM2Go (towed / walked TEM) data, as exported by stb2xyz for Aarhus Workbench: per run a .xyz (raw records) and a
.gex (system description: loop, turns, waveforms, gate times, filters, gate factors, uniform data error).

Raw records (one LM or HM stack about every 0.5 s) are far too noisy and too many to invert one by one, so they
are averaged into soundings along the track the way Aarhus Workbench processes TEM2Go data (its 2026 defaults):
  - a sounding every 10 m of track, within each run
  - per gate, the records within a window around it whose width grows with gate time (trapezoid filter: 10 m at
    10 µs, 15 m at 0.1 ms, 20 m at 1 ms), with records required on both sides of the sounding
  - the 15 % most extreme values (7.5 % at each end) left out of the mean (spike filter; Workbench uses 10 %)
  - a gate is disabled (automatic processing; it can be re-enabled by hand) when its relative standard error is
    above STD max - 1 (LM 1.2, HM 1.3), or from where the curve's 2nd log-log derivative leaves +-0.7 (LM) /
    +-0.8 (HM), plus 1 (LM) / 3 (HM) gates before it; non-positive data are disabled too
Data are divided by transmitter current and number of turns, so they match the forward model of a one-turn loop
at 1 A, and multiplied by the channel's gate factor. Data error: the averaged mean's standard error and the
.gex's uniform error (3 %) added in quadrature.
"""
import io
import os
import re
import numpy as np
import pandas as pd

DEFAULTS = {
    'sounding_distance': 10.0,                                # m
    'widths': ((1e-5, 10.0), (1e-4, 15.0), (1e-3, 20.0)),    # (gate time [s], averaging width [m])
    'spike_fraction': 0.15,   # Workbench's default is 10 %
    'std_max': {0: 1.2, 1: 1.3},
    'std_from': {0: 1e-5, 1: 2e-5},
    'slope_limits': {0: 0.7, 1: 0.8},
    'slope_from': {0: 1e-5, 1: 2e-5},
    'back_step': {0: 1, 1: 3},
    'min_records': 3,
}


# ---------------------------------------------------------------- reading

def read_gex(text):
    """system description from a .gex file"""
    def values(key):
        return [np.array([float(v) for v in m.split()]) for m in re.findall(rf'^\s*{key}\d*\s*=\s*(.*?)\s*$', text, flags=re.M)]

    def single(key, default=None, cast=float):
        m = re.search(rf'^\s*{key}\s*=\s*(.*?)\s*$', text, flags=re.M)
        return cast(m.group(1).split()[0]) if m else default

    channels = {}
    for block in re.split(r'^\s*\[Channel\d+\]\s*$', text, flags=re.M)[1:]:
        moment = 0 if re.search(r'TransmitterMoment\s*=\s*LM', block) else 1
        get = lambda key, default: float(re.search(rf'^\s*{key}\s*=\s*(\S+)', block, flags=re.M).group(1)) \
            if re.search(rf'^\s*{key}\s*=', block, flags=re.M) else default
        tib = re.search(r'^\s*TiBLowPassFilter\s*=\s*(\S+)\s+(\S+)', block, flags=re.M)
        channels[moment] = dict(gate_factor=get('GateFactor', 1.0), uniform_std=get('UniformDataSTD', 0.03),
                                n_gates=int(get('NoGates', 0)), time_shift=get('GateTimeShift', 0.0),
                                tib_filter=(float(tib.group(1)), float(tib.group(2))) if tib else None)
    loop = np.array(values('TxLoopPoint'))
    rx = values('RxCoilPosition')
    rx_filters = [(v[0], v[1]) for v in values('RxCoilLPFilter')]
    return {
        'datatype': (re.search(r'Datatype\s*=\s*(\S+)', text, flags=re.I) or [None, 'TEM'])[1],
        'loop': loop,
        'turns': {0: single('NumberOfTurnsLM', 1), 1: single('NumberOfTurnsHM', 1)},
        'rx': rx[0][:2] if rx else np.zeros(2),
        'waveform': {0: np.array(values('WaveformLMPoint')), 1: np.array(values('WaveformHMPoint'))},
        'gates': {0: np.array(values('GateTimeLM')), 1: np.array(values('GateTimeHM'))},
        'rx_filters': rx_filters,
        'channels': channels,
    }


def read_xyz(text):
    """raw records of a stb2xyz .xyz file (the date column itself holds '/', so the header is skipped by line)"""
    lines = text.splitlines()
    header_lines = [l for l in lines if l.startswith('/')]
    columns = header_lines[-1][1:].split()
    df = pd.read_csv(io.StringIO('\n'.join(lines[len(header_lines):])), sep=r'\s+', names=columns, na_values=['nan', 'NaN'])
    df['timestamp'] = pd.to_datetime(df['Date'] + ' ' + df['Time'], format='%Y/%m/%d %H:%M:%S.%f')
    return df


def signature(gex):
    """what makes two runs the same instrument (same forward operators)"""
    side = np.ptp(gex['loop'][:, 0]) if len(gex['loop']) else np.nan
    return (round(side, 3), tuple(len(gex['gates'][m]) for m in (0, 1)),
            tuple(np.round(gex['gates'][0][:, 0], 9)), tuple(np.round(gex['gates'][1][:, 0], 9)),
            tuple(gex['turns'].values()))


def instrument_name(gex):
    loop = gex['loop']
    sx, sy = np.ptp(loop[:, 0]), np.ptp(loop[:, 1])
    return f"{gex['datatype']} {sx:.2f}x{sy:.2f} m loop, {len(gex['gates'][0])}/{len(gex['gates'][1])} gates"


def forwards(gex):
    """(low, high moment) forward operators: the .gex loop, central (or offset) receiver, the whole bipolar waveform
    period (so the previous pulse's effect on late gates is modelled), gate centre times and the filters"""
    from anemone.forwards import Forward
    from anemone.system import Loop, Receiver, Waveform, FilterChain, ButterworthFilter
    loop = gex['loop']
    sx, sy = np.ptp(loop[:, 0]), np.ptp(loop[:, 1])
    if np.isclose(sx, sy) and np.allclose(np.abs(loop), sx / 2, rtol=1e-3):
        source = Loop.square(sx)
    else:
        x, y = np.r_[loop[:, 0], loop[0, 0]], np.r_[loop[:, 1], loop[0, 1]]
        source = Loop(x, y, np.zeros_like(x))
        source.area = 0.5 * abs(np.dot(x[:-1], y[1:]) - np.dot(x[1:], y[:-1]))
    out = []
    for moment in (0, 1):
        filters = [ButterworthFilter(f, int(order)) for order, f in gex['rx_filters']]
        tib = gex['channels'].get(moment, {}).get('tib_filter')
        if tib:
            filters.append(ButterworthFilter(tib[1], int(tib[0])))
        w = gex['waveform'][moment]
        times = gex['gates'][moment][:, 0] + gex['channels'].get(moment, {}).get('time_shift', 0.)
        out.append(Forward(source, Receiver(x=float(gex['rx'][0]), y=float(gex['rx'][1])), times,
                           Waveform(w[:, 0], w[:, 1]), FilterChain(filters or [ButterworthFilter(1e7, 1)]),
                           tolerance=1e-6, do_setup=False, log_scale=True))
    return out


# ---------------------------------------------------------------- averaging

def averaging_width(time, widths):
    """width [m] of the averaging window at a gate time: linear in log(time) between the given points"""
    t, w = np.array([p[0] for p in widths]), np.array([p[1] for p in widths])
    return np.interp(np.log10(time), np.log10(t), w)


def track_distance(lat, lon):
    import utm
    x, y, _, _ = utm.from_latlon(np.asarray(lat), np.asarray(lon))
    return np.r_[0., np.cumsum(np.hypot(np.diff(x), np.diff(y)))]


def trimmed_mean(values, fraction):
    values = np.sort(values)
    cut = int(np.floor(len(values) * fraction / 2))
    kept = values[cut:len(values) - cut] if len(values) - 2 * cut >= 2 else values
    return kept.mean(), kept.std(ddof=1) / np.sqrt(len(kept)) if len(kept) > 1 else np.nan, len(kept)


def average_run(raw, gex, settings):
    """soundings (one row per sounding and gate) from one run's raw records"""
    raw = raw.dropna(subset=['Latitude', 'Longitude']).reset_index(drop=True)
    if len(raw) < 2:
        return pd.DataFrame()
    raw['dist'] = track_distance(raw['Latitude'].values, raw['Longitude'].values)
    step = float(settings['sounding_distance'])
    centres = np.arange(0., raw['dist'].iloc[-1] + 1e-9, step)
    rows = []
    for moment, channel in ((0, 1), (1, 2)):
        rec = raw[raw['Moment'] == moment]
        if rec.empty:
            continue
        cols = [c for c in rec.columns if re.fullmatch(rf'dbdt\d+_Ch{channel}', c)]
        gates = gex['gates'][moment][:len(cols), 0]
        turns = gex['turns'][moment]
        current = rec[f'TxCur_Ch{channel}'].to_numpy(float)
        factor = gex['channels'].get(moment, {}).get('gate_factor', 1.0)
        data = rec[cols].to_numpy(float) / (current[:, None] * turns) * factor
        dist = rec['dist'].to_numpy()
        half = averaging_width(gates, settings['widths']) / 2
        for k, c in enumerate(centres):
            for g in range(len(cols)):
                lo, hi = np.searchsorted(dist, c - half[g], 'left'), np.searchsorted(dist, c + half[g], 'right')
                seg_d, seg_v = dist[lo:hi], data[lo:hi, g]
                ok = np.isfinite(seg_v)
                if ok.sum() < settings['min_records'] or not ((seg_d < c).any() and (seg_d >= c).any()):
                    continue
                mean, sem, n = trimmed_mean(seg_v[ok], settings['spike_fraction'])
                rows.append((k, moment, g, gates[g], mean, sem, n))
    df = pd.DataFrame(rows, columns=['sounding', 'moment', 'gate_id', 'time', 'dbdt', 'sem', 'n_records'])
    if df.empty:
        return df
    # sounding position / time: the records within the narrowest window
    pos = []
    narrow = float(settings['widths'][0][1]) / 2
    for k in df['sounding'].unique():
        sel = raw[(raw['dist'] >= centres[k] - narrow) & (raw['dist'] <= centres[k] + narrow)]
        if sel.empty:
            sel = raw.iloc[[int(np.argmin(np.abs(raw['dist'] - centres[k])))]]
        t = sel['timestamp'].mean()
        pos.append((k, sel['Latitude'].mean(), sel['Longitude'].mean(), sel['Elevation'].mean(), t))
    pos = pd.DataFrame(pos, columns=['sounding', 'latitude', 'longitude', 'elevation', 'timestamp'])
    df = df.merge(pos, on='sounding')
    # a sounding needs both moments
    both = df.groupby('sounding')['moment'].nunique()
    return df[df['sounding'].isin(both.index[both == 2])]


def apply_filters(df, gex, settings):
    """automatic processing: inuse_auto False for gates failing the STD or slope filter, or non-positive data"""
    floor = {m: gex['channels'].get(m, {}).get('uniform_std', 0.03) for m in (0, 1)}
    rel = (df['sem'] / df['dbdt'].abs()).fillna(np.inf)
    df['error'] = 100 * np.sqrt(rel.clip(upper=10) ** 2 + df['moment'].map(floor) ** 2)
    use = df['dbdt'] > 0
    std_limit = df['moment'].map(lambda m: settings['std_max'][m] - 1)
    std_from = df['moment'].map(settings['std_from'])
    use &= ~((rel > std_limit) & (df['time'] >= std_from))
    df['inuse_auto'] = use.to_numpy()
    for (_, moment), grp in df.groupby(['sounding', 'moment']):
        grp = grp.sort_values('time')
        time = grp['time'].to_numpy()
        from_time = settings['slope_from'][moment]
        # a sounding curve is used down to its first bad late gate: what follows is noise, even where it passes
        use = grp['inuse_auto'].to_numpy()
        failed = np.where(~use & (time >= from_time))[0]
        if len(failed):
            use[failed[0]:] = False
        ok = use & (grp['dbdt'].to_numpy() > 0)
        if ok.sum() >= 3:
            # slope filter: the change of the log-log slope from one gate to the next must stay within the limit,
            # allowing for its own uncertainty (from the gates' errors; gates 0.1 decade apart make the slope of a
            # 10-record average uncertain by several tenths)
            lt = np.log10(time[ok])
            ly = np.log10(grp['dbdt'].to_numpy()[ok])
            s_ly = np.log1p(grp['error'].to_numpy()[ok] / 100.) / np.log(10)
            dt = np.diff(lt)
            slope = np.diff(ly) / dt
            s_slope = np.hypot(s_ly[:-1], s_ly[1:]) / dt
            d2, s_d2 = np.diff(slope), np.hypot(s_slope[:-1], s_slope[1:])
            limit = settings['slope_limits'][moment]
            bad = np.where((np.abs(d2) > limit + 2 * s_d2) & (time[ok][2:] >= from_time))[0]
            if len(bad):
                positions = np.where(ok)[0]
                start = positions[bad[0] + 2] - settings['back_step'][moment]
                start = max(start, int(np.searchsorted(time, from_time)))   # never back before the filter's start time
                use[start:] = False
        df.loc[grp.index, 'inuse_auto'] = use
    return df


# ---------------------------------------------------------------- whole survey

def from_files(files, settings=None):
    """
    (data, forwards, instrument_names) from {file name: text} holding .xyz and .gex files of TEM2Go runs; a run's
    .gex has the same name as its .xyz (or the only .gex is used for all). Same table layout as
    temframe.from_instruments, plus 'run' (the run's file name).
    """
    import temframe
    settings = {**DEFAULTS, **(settings or {})}
    gex_files = {os.path.splitext(os.path.basename(n))[0]: read_gex(t) for n, t in files.items() if n.lower().endswith('.gex')}
    xyz_files = {os.path.splitext(os.path.basename(n))[0]: t for n, t in files.items() if n.lower().endswith('.xyz')}
    if not xyz_files:
        raise ValueError('no .xyz files')
    if not gex_files:
        raise ValueError('no .gex file (the system description) next to the .xyz files')
    instruments, tables = {}, []
    for stem, text in sorted(xyz_files.items()):
        gex = gex_files.get(stem) or (next(iter(gex_files.values())) if len(gex_files) == 1 else None)
        if gex is None:   # stb2xyz names the .gex after the .stb, which can be a few seconds off the .xyz name
            gex = gex_files[min(gex_files, key=lambda g: abs(_stamp(g) - _stamp(stem)))]
        raw = read_xyz(text)
        df = apply_filters(average_run(raw, gex, settings), gex, settings)
        if df.empty:
            print(f'[TEM2Go] {stem}: no soundings')
            continue
        key = signature(gex)
        instruments.setdefault(key, (instrument_name(gex), gex))
        df['instrument'] = instruments[key][0]
        df['run'] = stem
        tables.append(df)
        print(f'[TEM2Go] {stem}: {len(raw)} records -> {df["sounding"].nunique()} soundings')
    if not tables:
        raise ValueError('no soundings could be made from the .xyz files')
    data = pd.concat(tables, ignore_index=True)

    names = sorted({name for name, _ in instruments.values()})
    fwds = []
    for name in names:
        gex = next(g for n, g in instruments.values() if n == name)
        fwds += forwards(gex)
    system = {name: 2 * i for i, name in enumerate(names)}
    data['system_id'] = data['instrument'].map(system) + data['moment']

    # chronological site ids over all runs
    data['sounding_key'] = data['run'] + ':' + data['sounding'].astype(str)
    first = data.groupby('sounding_key')['timestamp'].first().sort_values(kind='stable')
    data['site_id'] = data['sounding_key'].map(pd.Series(np.arange(len(first)), index=first.index))
    ts = data['timestamp']
    data['date'] = (ts.dt.year * 10000 + ts.dt.month * 100 + ts.dt.day).astype(int)
    hours = ts.dt.hour + ts.dt.minute / 60 + ts.dt.second / 3600
    data['daytime'] = data['date'] * 100 + hours
    data['inuse_manual'] = pd.array([pd.NA] * len(data), dtype='boolean')
    data['error_lb'] = data['dbdt'] - data['dbdt'] / (1. + data['error'] / 100.)
    data['error_ub'] = data['dbdt'] * (1. + data['error'] / 100.) - data['dbdt']
    with np.errstate(divide='ignore', invalid='ignore'):
        data['log10_dbdt'] = np.log10(np.abs(data['dbdt']))
    data['sys_gate'] = data['system_id'] + data['gate_id'] / 1e6
    data = data.drop(columns=['sounding', 'sounding_key', 'sem', 'timestamp'])
    data.sort_values(['site_id', 'system_id', 'gate_id'], inplace=True, kind='stable')
    data.reset_index(drop=True, inplace=True)
    data['data_id'] = np.arange(len(data))
    temframe.add_utm_and_distance(data)
    return data, fwds, names


def _stamp(stem):
    """seconds of the day from a 'yyyy_mmdd_hhmmss' file name (for pairing .xyz and .gex), else 0"""
    m = re.search(r'(\d{2})(\d{2})(\d{2})$', stem)
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3)) if m else 0
