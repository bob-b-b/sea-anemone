from typing import List
import pandas as pd
import json_numpy
from anemone.forwards import Forward
import temframe
from nosj import nosj
from basepanel import PanelSettings

from numpy import nan as np_nan, array as np_array

def rounded_nanmean(x):
    return round(x.mean(), 2)

@nosj
class SessionSettings:
    sub: PanelSettings = None

def clean_table(df):
    """df without the per-line columns (_line_<id>_x/_y); a new table, df itself is left as it is (other callbacks
    may be reading it)"""
    if df is None:
        return None
    return df.drop(columns=[c for c in df.columns if str(c).startswith('_line')])


# the site table and the per-line columns are rebuilt by callbacks running in parallel threads (save, map, sections);
# one at a time, or two rebuilds append the same columns twice
import threading
_TABLE_LOCK = threading.RLock()

@nosj
class Session:
    data:   pd.DataFrame = None
    models: pd.DataFrame = None
    site:   pd.DataFrame = None
    lines:  pd.DataFrame = None
    forwards: List[Forward] = None
    # instrument of each (low, high moment) pair in forwards: instrument_names[i] goes with forwards[2i], forwards[2i+1]
    # and with system_id 2i/2i+1 in data. None in sessions saved before instruments were told apart (one instrument).
    instrument_names: List[str] = None
    settings: SessionSettings = None
    save_dir: str = None
    # borehole layers, one row per layer (boreholes.read_bor)
    boreholes: pd.DataFrame = None

    def __post_init__(self):
        self._dmfwr = None
        self._dmfwr_cache = {}

    @property
    def dmfwr(self):
        """forward operator of the first (or only) instrument"""
        if self._dmfwr is None:
            self._dmfwr = self.forwards[0] + self.forwards[1]
        return self._dmfwr

    @property
    def instruments(self):
        """instruments in the data, in forwards order ([None] for a session without an 'instrument' column)"""
        if self.data is None or 'instrument' not in self.data.columns or not self.instrument_names:
            return [None]
        present = set(self.data['instrument'].unique())
        return [name for name in self.instrument_names if name in present]

    def dmfwr_for(self, instrument):
        """combined low + high moment forward operator of one instrument"""
        if instrument is None or not self.instrument_names:
            return self.dmfwr
        if instrument not in self._dmfwr_cache:
            i = self.instrument_names.index(instrument)
            self._dmfwr_cache[instrument] = self.forwards[2 * i] + self.forwards[2 * i + 1]
        return self._dmfwr_cache[instrument]

    def instrument_data(self, instrument):
        """the data rows of one instrument (all data for None)"""
        if instrument is None or 'instrument' not in self.data.columns:
            return self.data
        return self.data[self.data['instrument'] == instrument]

    def merge_upload(self, data, forwards, instrument_names):
        """
        Add one temframe.from_zip_content result (data, forwards, instrument_names) to the session's data, e.g. a
        second day of the same survey or soundings made with another loop. Instruments already in the session keep
        their forwards and system_id pair; a new one is appended. Sites are renumbered so all sites, old and new,
        are in the order they were measured. Models and drawn lines are dropped, as they were made for other data.
        """
        if self.data is None:
            self.data, self.forwards, self.instrument_names = data, list(forwards), list(instrument_names)
        else:
            # inversion results don't carry over (the models are dropped below)
            old = self.data.drop(columns=['dbdt_syn', 'misfit'], errors='ignore')
            if 'instrument' not in old.columns:
                old['instrument'] = '(earlier upload)'
                old['moment'] = old['system_id'] % 2
            names = list(self.instrument_names or ['(earlier upload)'])
            forwards_all = list(self.forwards)
            new = data.copy()
            for i, name in enumerate(instrument_names):
                if name not in names:
                    names.append(name)
                    forwards_all += list(forwards[2 * i:2 * i + 2])
                rows = new['instrument'] == name
                new.loc[rows, 'system_id'] = 2 * names.index(name) + new.loc[rows, 'moment']
            new['sys_gate'] = new['system_id'] + new['gate_id'] / 1e6
            # keep the two uploads' sites apart while renumbering
            new['site_id'] = new['site_id'] + old['site_id'].max() + 1
            merged = pd.concat([clean_table(old), new], ignore_index=True)
            order = merged.groupby('site_id')['daytime'].first().sort_values(kind='stable')
            merged['site_id'] = merged['site_id'].map(pd.Series(range(len(order)), index=order.index))
            merged.sort_values(['site_id', 'system_id', 'gate_id'], inplace=True, kind='stable')
            merged.reset_index(drop=True, inplace=True)
            merged['data_id'] = range(len(merged))
            temframe.add_utm_and_distance(merged)
            self.data, self.forwards, self.instrument_names = merged, forwards_all, names
        self._dmfwr, self._dmfwr_cache = None, {}
        self.models = None
        self.lines = None
        self.data['include'] = temframe.include_mask(self.data)
        return self


    def save(self, folder=None, binary_threshold=100):
        self.update_site_table()
        other = self.copy()
        
        if folder is None and other.save_dir is None:
            from os import makedirs
            makedirs('anemone_backup', exist_ok=True)
            folder = 'anemone_backup/'
            other.save_dir = 'anemone_backup/'
            Warning('No folder specified for saving session, saving to default "anemone_backup/".')
        elif folder is None and other.save_dir is not None:
            folder = other.save_dir

        if other.data is not None:
            other.data = clean_table(other.data)
            other.data.to_csv(folder+'data.csv', index=False)
            other.data = 'data.csv'            
        if other.models is not None:
            other.models = clean_table(other.models)
            other.models.to_csv(folder+'models.csv', index=False)
            other.models = 'models.csv'
        if other.site is not None:
            other.site = clean_table(other.site)
            other.site.to_csv(folder+'site.csv', index=False)
            other.site = 'site.csv'                        
        if other.lines is not None:
            other.lines.to_csv(folder+'lines.csv', index=False)
            other.lines = 'lines.csv'
        if other.boreholes is not None:
            other.boreholes.to_csv(folder+'boreholes.csv', index=False)
            other.boreholes = 'boreholes.csv'

        if other.forwards is not None:
            for i in range(len(other.forwards)):
                other.forwards[i].save(folder + f'forward_{i}.json')
            other.forwards = [f'forward_{i}.json' for i in range(len(other.forwards))]

        other.__annotations__['data']   = str            
        other.__annotations__['site']   = str            
        other.__annotations__['models'] = str
        other.__annotations__['lines']   = str
        other.__annotations__['boreholes'] = str
        other.__annotations__['rock_map'] = str            
        other.__annotations__['forwards'] = List[str]
        res = json_numpy.dumps(other._to_nosj(binary_threshold=binary_threshold), indent=4)
        with open(folder+'session.json', 'wt') as f:
            f.write(res)        

    def load_dataframes(self):
        fwd_list = []
        if self.forwards is not None and isinstance(self.forwards, list):
            for fwd_path in self.forwards:
                fwd = Forward.load(self.save_dir+fwd_path).logify()
                fwd_list.append(fwd)
            self.forwards = fwd_list
        
        if self.data is not None and isinstance(self.data, str):
            self.data = pd.read_csv(self.save_dir+self.data)
            # CSV doesn't keep the nullable dtype: unset manual flags come back as NaN (older sessions may hold 0/1)
            self.data['inuse_manual']=self.data['inuse_manual'].astype('boolean')
            self.data['inuse_auto']=self.data['inuse_auto'].astype(bool)

        if self.models is not None and isinstance(self.models, str):
            self.models = pd.read_csv(self.save_dir+self.models)

        if self.lines is not None and isinstance(self.lines, str):
            self.lines = pd.read_csv(self.save_dir+self.lines)
        if self.boreholes is not None and isinstance(self.boreholes, str):
            self.boreholes = pd.read_csv(self.save_dir+self.boreholes, dtype={'bh_id': str})
        self.update_site_table()


    @classmethod
    def from_folder(cls, folder):
        obj = cls.load(folder+'session.json')
        obj.save_dir = folder
        obj.load_dataframes()
        return obj

    @property
    def overview(self):
        self.site = self.update_site_table()
        return self.site        

    def update_site_table(self):
        with _TABLE_LOCK:
            return self._update_site_table()

    def _update_site_table(self):
        site = None

        if self.data is not None:
            df = self.data.copy()
            df['include'] = temframe.include_mask(df)
            aggfunc = dict(                        
                        date=('date','first'),
                        daytime=('daytime','first'),
                        latitude=('latitude','first'),
                        longitude=('longitude','first'),
                        elevation=('elevation','first'),
                        utm_x=('utm_x','first'),
                        utm_y=('utm_y','first'),
                        distance=('distance','first'),
                        # enabled gates left after processing; 0 means nothing left to invert
                        gates_used=('include', 'sum'),
                        )
            if 'instrument' in df.columns:
                aggfunc['instrument'] = ('instrument', 'first')

            if 'misfit' in df.columns:
                # over enabled gates only, as temframe.site_misfit (the misfit in the model rows)
                aggfunc['misfit'] = ('misfit', rounded_nanmean)
                df.loc[df['include']==False, 'misfit'] = np_nan

            site = df.groupby('site_id', as_index=False).agg(**aggfunc)

            if self.models is not None:
                doi = self.models.groupby('site_id', as_index=False).agg(doi=('doi', 'first'))
                site = site.merge(doi, left_on='site_id', right_on='site_id', how='left')

        self.site = site
        self.line_update()
        return self.site

    def line_update(self):
        """distance along / across each drawn line (_line_<id>_x / _y) of every site, in the site, data and model
        tables; without lines those columns are removed"""
        with _TABLE_LOCK:
            if self.data is None or self.site is None:
                return
            has_lines = self.lines is not None and len(self.lines) > 0
            if not has_lines and not any(str(c).startswith('_line') for c in self.data.columns):
                return   # nothing to add or remove: the tables stay the same objects
            # built on clean copies and assigned at the end, so a reader never sees a half-built table
            site, data = clean_table(self.site), clean_table(self.data)
            models = clean_table(self.models)
            new_site_data = {}
            if has_lines:
                from map import Profile
                lines = self.lines.copy()
                for line_id in lines.line.unique():
                    rows = lines.line == line_id
                    c_line = lines[rows].sort_values('node') if 'node' in lines.columns else lines[rows]
                    sec = Profile(c_line['latitude'].values, c_line['longitude'].values)
                    lines.loc[c_line.index, 'length'] = sec.cumulative_length
                    lines.loc[rows, 'total_length'] = sec.length
                    x, y = sec(site['latitude'].values, site['longitude'].values)
                    new_site_data[f'_line_{line_id:0.0f}_x'] = x
                    new_site_data[f'_line_{line_id:0.0f}_y'] = y
                self.lines = lines
            if new_site_data:
                site = pd.concat([site, pd.DataFrame(new_site_data, index=site.index)], axis=1)
                site_cols = site.set_index('site_id')[list(new_site_data)]
                data = data.merge(site_cols, left_on='site_id', right_index=True, how='left')
                if models is not None:
                    models = models.merge(site_cols, left_on='site_id', right_index=True, how='left')
            self.site, self.data, self.models = site, data, models


    @classmethod
    def from_workbench(cls, fname):
        import os
        import numpy as np

        base = fname
        # derive base stem if a specific workbench file was given
        for suffix in ('_dat.xyz', '_syn.xyz', '_inv.xyz'):
            if fname.endswith(suffix):
                base = fname[:-len(suffix)]
                break

        dat_path = base + '_dat.xyz'
        syn_path = base + '_syn.xyz'
        mod_path = base + '_inv.xyz'

        def read_workbench_table(path):
            import re
            from io import StringIO

            if not os.path.exists(path):
                raise FileNotFoundError(path)

            with open(path, 'r', encoding='utf-8', errors='ignore') as f:
                lines = f.readlines()

            header_idx = None
            for i, line in enumerate(lines):
                s = line.strip()
                if not s:
                    continue
                if s.startswith('#'):
                    continue
                # prefer lines that contain likely column names
                tokens = re.split(r'\t|\s+', s)
                low = [t.lower() for t in tokens]
                if any(k in low for k in ('site_id', 'dbdt', 'dbdt_syn', 'latitude', 'layer', 'resistivity')):
                    header_idx = i
                    break

            if header_idx is None:
                # fallback to first non-empty non-comment line
                for i, line in enumerate(lines):
                    if line.startswith('/ LINE_NO '):
                        header_idx = i
                        break
                    # if line.strip() and not line.strip().startswith('#'):
                    #     header_idx = i
                    #     break

            text = ''.join([x.replace('/ ', '') for x in lines[header_idx:]])

            # try tab first, then whitespace
            try:
                df = pd.read_csv(StringIO(text), sep='\t')
                if df.shape[1] <= 1:
                    raise ValueError
            except Exception:
                df = pd.read_csv(StringIO(text), sep=r'\s+', engine='python')
            
            df['site_id'] = df.RECORD
            df.sort_values('site_id', inplace=True)

            return df


        def parse_gate_times(path):
            gates = None
            with open(path, 'r', encoding='utf-8', errors='ignore') as f:
                line = f.readline()
                while not line.startswith('/GATE TIMES'):
                    line = f.readline()
                gates = [float(x) for x in f.readline()[1:].strip().split()]
            if gates is None:
                raise ValueError("Gate times not found in file")
            return gates

        def parse_epsg(path):
            epsg = None
            with open(path, 'r', encoding='utf-8', errors='ignore') as f:
                line = f.readline()
                while 'epsg' not in line.lower():
                    line = f.readline()
                epsg = line.split(':')[1].strip()[:-1]
            if epsg is None:
                raise ValueError("EPSG not found in file")
            return epsg

        def epsg_to_utmzone(epsg):
            if isinstance(epsg, int):
                epsg = str(epsg)
            if epsg.startswith("326"):
                return int(epsg[3:]), 'N'
            elif epsg.startswith("327"):
                return int(epsg[3:]), 'S'
            else:
                raise ValueError("Invalid EPSG for UTM")

        times = parse_gate_times(dat_path)
        zone_number, zone_letter = epsg_to_utmzone(parse_epsg(dat_path))

        df_dat = read_workbench_table(dat_path)
        df_syn = read_workbench_table(syn_path)
        df_mod = read_workbench_table(mod_path)
        
        # df_dat[df_dat.dbdt==9999].inuse_auto = False

        
            # convert placeholder 9999 to NaN and remove placeholder rows
        # for df in (df_dat, df_syn, df_mod):
        #     try:
        #         df.replace(9999, np_nan, inplace=True)
        #     except Exception:
        #         pass
        #     # drop rows that are completely empty
        #     # try:
        #     #     df.dropna(how='all', inplace=True)
        #     # except Exception:
        #     #     pass
        #     # if site_id exists, drop rows where it's missing (placeholder)
        #     if 'site_id' in df.columns:
        #         try:
        #             df.dropna(subset=['site_id'], inplace=True)
        #         except Exception:
        #             pass

        # merge synthetic dbdt into measured data
        df1 = df_dat.copy()
        df_syn = df_syn.copy()


        # -------------------------
        # LOWERCASE COLUMNS
        # -------------------------
        df1.columns = df1.columns.str.lower()
        df_syn.columns = df_syn.columns.str.lower()

        # -------------------------
        # BUILD GATE MAPS
        # -------------------------
        gate_map = {f"data_{i+1}": times[i] for i in range(len(times))}
        std_map = {f"datastd_{i+1}": times[i] for i in range(len(times))}

        id_vars = ['site_id', 'x', 'y', 'date', 'time', 'elevation', 'segments']

        # -------------------------
        # RESHAPE OBSERVED DATA
        # -------------------------
        df_obs = df1.melt(
            id_vars=id_vars,
            value_vars=[c for c in df1.columns if c.startswith('data_') and not c.startswith('datastd')],
            var_name='gate',
            value_name='dbdt'
        )
        df_obs['time'] = df_obs['gate'].map(gate_map)

        df_std = df1.melt(
            id_vars=id_vars,
            value_vars=[c for c in df1.columns if c.startswith('datastd_')],
            var_name='gate',
            value_name='error_raw'
        )
        df_std['time'] = df_std['gate'].map(std_map)

        df_obs = df_obs.merge(
            df_std[['site_id', 'time', 'error_raw']],
            on=['site_id', 'time'],
            how='left'
        )

        # -------------------------
        # RESHAPE SYNTHETIC DATA
        # -------------------------
        df_syn_long = df_syn.melt(
            id_vars=id_vars,
            value_vars=[c for c in df_syn.columns if c.startswith('data_')],
            var_name='gate',
            value_name='dbdt_syn'
        )
        df_syn_long['time'] = df_syn_long['gate'].map(gate_map)

        # -------------------------
        # MERGE OBS + SYN
        # -------------------------
        df = df_obs.merge(
            df_syn_long[['site_id', 'time', 'dbdt_syn']],
            on=['site_id', 'time'],
            how='left'
        )

        # -------------------------
        # BUILD TARGET DF
        # -------------------------
        df_data = pd.DataFrame({
            'site_id': df['site_id'],
            'dbdt': df['dbdt'],
            'time': df['time'],
            'date': df['date'],
            'utm_x': df['x'],
            'utm_y': df['y'],
            'elevation': df['elevation'],
            'dbdt_syn': df['dbdt_syn'],
        })

        # system_id = numdata - 1
        df_data['system_id'] = df['segments'] - 1

        # error transformation
        df_data['error'] = (df['error_raw'] - 1.0) * 100.0
        del df['error_raw']

        # -------------------------
        # DERIVED COLUMNS
        # -------------------------
        df_data['error_lb'] = df_data['dbdt'] - df_data['dbdt'] / (1. + df_data['error'] / 100.)
        df_data['error_ub'] = df_data['dbdt'] * (1. + df_data['error'] / 100.) - df_data['dbdt']

        df_data['log10_dbdt'] = np.log10(df_data['dbdt'])

        # gate_id per site
        df_data['gate_id'] = df_data.groupby('site_id').cumcount()

        df_data['sys_gate'] = df_data['system_id'] + df_data['gate_id'] / 100.
        df_data['data_id'] = np.arange(len(df_data))

        # misfit
        df_data['misfit'] = df_data['dbdt'] - df_data['dbdt_syn']

        # flags
        df_data['inuse_auto'] = True
        df_data['inuse_manual'] = pd.array([True] * len(df_data), dtype='boolean')
        df_data['include'] = True
        df_data['daytime'] = 1
        df_data['zone_number'] = zone_number
        df_data['zone_letter'] = zone_letter


        df_data.replace(9999, np_nan, inplace=True)
        df_data = df_data[~df_data['dbdt'].isna()]

        # -------------------------
        # FINAL COLUMN ORDER
        # -------------------------
        df_data = df_data[
            ['site_id','dbdt','error','inuse_auto','inuse_manual','time',
            'gate_id','system_id','date','utm_x','utm_y','elevation',
            'daytime','error_lb','error_ub','log10_dbdt',
            'sys_gate','data_id','dbdt_syn','misfit','include',
            'zone_number','zone_letter']
        ]

        import utm
        lat,lon = utm.to_latlon(df_data['utm_x'].values, df_data['utm_y'].values, zone_number, zone_letter)
        df_data['latitude'] = lat
        df_data['longitude'] = lon

        df_data.sort_values(['site_id','system_id','gate_id'], inplace=True, kind='stable')
        df_data.reset_index(drop=True, inplace=True)

        df_data['misfit'] = (df_data['dbdt'] - df_data['dbdt_syn']).abs() / (df_data['dbdt'].abs() * df_data['error'] / 100.)
        df_data['distance'] = np.sqrt((df_data['utm_x'] - df_data['utm_x'].mean())**2 + (df_data['utm_y'] - df_data['utm_y'].mean())**2)

        # done
        df_data.head()

        system_time = []
        for system_id, group in df_data.groupby('system_id'):
            system_time.append(group['time'].unique())
        forwards = [Forward.example(times=stime, log_scale=True, do_setup=False) for stime in system_time]
        obj = cls()
        obj.data = df_data.copy()
        obj.forwards = forwards

        df = df_mod.copy()
        df.columns = df.columns.str.lower()

        # -------------------------
        # DETECT LAYERS DYNAMICALLY
        # -------------------------
        rho_cols = [c for c in df.columns if c.startswith('rho_') and not c.startswith('rho_std')]
        top_cols = [c for c in df.columns if c.startswith('dep_top_')]
        bot_cols = [c for c in df.columns if c.startswith('dep_bot_') and not c.startswith('dep_bot_std')]

        # sort properly (important!)
        rho_cols = sorted(rho_cols, key=lambda x: int(x.split('_')[-1]))
        top_cols = sorted(top_cols, key=lambda x: int(x.split('_')[-1]))
        bot_cols = sorted(bot_cols, key=lambda x: int(x.split('_')[-1]))

        id_vars = ['site_id','x','y','date','time','elevation','doi_standard']

        # -------------------------
        # MELT RESISTIVITY
        # -------------------------
        df_rho = df.melt(
            id_vars=id_vars,
            value_vars=rho_cols,
            var_name='layer',
            value_name='resistivity'
        )

        # -------------------------
        # MELT TOP DEPTH
        # -------------------------
        df_top = df.melt(
            id_vars=id_vars,
            value_vars=top_cols,
            var_name='layer',
            value_name='top_depth'
        )

        # -------------------------
        # MELT BOTTOM DEPTH
        # -------------------------
        df_bot = df.melt(
            id_vars=id_vars,
            value_vars=bot_cols,
            var_name='layer',
            value_name='bottom_depth'
        )

        # -------------------------
        # EXTRACT LAYER INDEX
        # -------------------------
        df_rho['layer'] = df_rho['layer'].str.extract('(\\d+)').astype(int) - 1
        df_top['layer'] = df_top['layer'].str.extract('(\\d+)').astype(int) - 1
        df_bot['layer'] = df_bot['layer'].str.extract('(\\d+)').astype(int) - 1

        # -------------------------
        # MERGE ALL
        # -------------------------
        df_long = df_rho.merge(
            df_top[['site_id','layer','top_depth']],
            on=['site_id','layer'],
            how='left'
        ).merge(
            df_bot[['site_id','layer','bottom_depth']],
            on=['site_id','layer'],
            how='left'
        )

        # -------------------------
        # BUILD TARGET
        # -------------------------
        df_data = pd.DataFrame({
            'site_id': df_long['site_id'],
            'date': df_long['date'],
            'utm_x': df_long['x'],
            'utm_y': df_long['y'],
            'elevation': df_long['elevation'],
            'doi': df_long['doi_standard'],
            'layer': df_long['layer'],
            'resistivity': df_long['resistivity'],
            'top_depth': df_long['top_depth'],
            'bottom_depth': df_long['bottom_depth'],
        })

        # -------------------------
        # DERIVED
        # -------------------------
        df_data['center_depth'] = (df_data['top_depth'] + df_data['bottom_depth']) / 2.0

        # placeholder misfit (no synthetic here unless you add it later)
        df_data['misfit'] = np.nan

        # flags / coords
        df_data['daytime'] = 1

        # UTM zone
        df_data['zone_number'] = zone_number
        df_data['zone_letter'] = zone_letter
        
        lat,lon = utm.to_latlon(df_data['utm_x'].values, df_data['utm_y'].values, zone_number, zone_letter)
        df_data['latitude'] = lat
        df_data['longitude'] = lon
        # -------------------------
        # OPTIONAL: LAT/LON (if needed)
        # -------------------------
        # (skipped for speed; can add utm.to_latlon vectorized if needed)

        # -------------------------
        # FINAL ORDER (matching your target)
        # -------------------------
        df_data = df_data[
            ['site_id','daytime','date',
            'utm_x','utm_y','elevation','doi',
            'layer','resistivity','misfit',
            'top_depth','bottom_depth','center_depth', 'latitude','longitude']
        ]

        df_data.head()    


        obj.models = df_data.copy()
        obj.models['site_id'] = obj.models['site_id'].astype(float)
        obj.save_dir = os.path.dirname(base) + os.sep if os.path.dirname(base) else ''

        # try to populate site table and lines
        try:
            obj.update_site_table()
        except Exception:
            pass

        return obj