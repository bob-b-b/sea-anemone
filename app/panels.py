from dataclasses import field
from basepanel import *
from map import Map, MapSettings
from inversion_panels import MultiInversion, MultiInversionSettings, SimpleInversion, Single_site, SinglesiteSettings
from model import ModelGraph, ModelGraphSettings, ModelSection, ModelSectionSettings

from dash import dash_table, ctx, no_update
from temframe import include_mask, moment_of
import plotly.io as pio

import numpy as np
import os
import re

# Define a custom template
custom_template = {
    "layout": {
        "font": {"family": "Arial", "size": 14, "color": "black"},
        "plot_bgcolor": "white",
        "paper_bgcolor": "white",
        "margin": {"l": 50, "r": 50, "t": 50, "b": 50},
        "xaxis": {
            "showgrid": True,
            "gridcolor": "#e5e5e5",
            "zeroline": False,
            "showline": True,
            "linecolor": "black",
            "ticks": "outside",
            "exponentformat": "power",  # 10⁻⁶ rather than 1µ
            "showexponent": "all",
        },
        "yaxis": {
            "showgrid": True,
            "gridcolor": "#e5e5e5",
            "zeroline": False,
            "showline": True,
            "linecolor": "black",
            "ticks": "outside",
            "exponentformat": "power",  # 10⁻⁶ rather than 1µ
            "showexponent": "all",
        },
    }
}
pio.templates["custom"] = custom_template
pio.templates.default = "custom"


@nosj
class dbdtSoundingSettings(PanelSettings):
    lm_color: str = '#2D81FF'
    hm_color: str = '#ff0000'
    lm_factor: float = 20.0
    hm_factor: float = 1.0
    plot_error: bool = False
    x_axis: Literal['time', 'gate_id'] = 'time'  # or 'site_id', 'longitude', 'latitude'
    dbdt_max: float = -3
    dbdt_min: float = -12

class dbdtSounding(Panel):
    def add_axis_menus(self, fig):
        fig.update_layout(xaxis_title=axis_title(self.settings.x_axis)+' ▾',
                          meta={'menus': {'x': axis_menu({'type': f'settings-{self.id}', 'key': 'x_axis'}, ['time', 'gate_id'], self.settings.x_axis)}})

    dataframe = None


    def __init__(self, **kwargs):
        settings = kwargs.pop('settings', dbdtSoundingSettings(id='sounding'))
        super().__init__(id='sounding', settings=settings)
        for key, value in kwargs.items():
            setattr(self, key, value)
        
        # if self.dataframe is not None:
        #     self.settings.dbdt_min = np.abs(self.dataframe['dbdt'].values).min()
        #     self.settings.dbdt_max = np.abs(self.dataframe['dbdt'].values).max()

    def compare_synthetic(self):

        y_axis                                             = 'dbdt_syn'

        df_tmp                                             = self.dataframe.sort_values(['site_id', 'system_id',  self.settings.x_axis])
        df_tmp['include'] = include_mask(df_tmp)
        # lm_factor = compute_lm_scaling(self.dataframe, self.settings.lm_factor)
        lm_factor = self.settings.lm_factor
        hm_factor = self.settings.hm_factor
        df_tmp.loc[moment_of(df_tmp) == 0, 'dbdt_syn']  *= lm_factor
        df_tmp.loc[moment_of(df_tmp) == 0, 'dbdt']      *= lm_factor
        df_tmp.loc[moment_of(df_tmp) == 1, 'dbdt_syn']  *= hm_factor
        df_tmp.loc[moment_of(df_tmp) == 1, 'dbdt']      *= hm_factor
        df_tmp.loc[df_tmp['site_id'] == -1, 'include']  = False
        df_tmp.loc[df_tmp['dbdt']<=0, 'dbdt'] = np.nan

        df_tmp['system_id']                                = moment_of(df_tmp).map({0: 'lm', 1: 'hm'})

        error_ub,error_lb = 'error_ub', 'error_lb'
        # if True:
        #     error_ub = None
        #     error_lb = None
        # title = "Sounding curve"
        # if df_tmp['site_id'].nunique()==1:
        #     title += f" site {df_tmp['site_id'].iloc[0]}"
        fig = px.scatter(
            df_tmp,
            x=self.settings.x_axis,
            y='dbdt',
            color_discrete_sequence=["gray", "gray"],
            color="system_id",
            # title=title,
            custom_data=["system_id", "data_id", "site_id"],
            error_y=error_ub,
            error_y_minus=error_lb,
            # range_y=[self.settings.dbdt_min, self.settings.dbdt_max]

        )

        df_tmp.loc[df_tmp['site_id'] == -1, 'include'] = True
        df_tmp.loc[(~df_tmp['include']), 'dbdt']       = np.nan
        df_tmp.loc[(~df_tmp['include']), 'dbdt_syn']   = np.nan


        
        fig3 = px.scatter(
            df_tmp,
            x=self.settings.x_axis,
            y='dbdt',
            color_discrete_sequence=["black", "black"],
            custom_data=["system_id", "data_id", "site_id"],   # so enabled points can be selected / highlighted too
            color="system_id",
            # title="dbdt vs time by site_id",
            # custom_data=["system_id", "data_id"],
            error_y=error_ub,
            error_y_minus=error_lb,
            # range_y=[self.settings.dbdt_min, self.settings.dbdt_max]

        )

        fig2 = px.line(
            df_tmp,
            x=self.settings.x_axis,
            y='dbdt_syn',
            color="system_id",
            line_group="site_id",
            color_discrete_map={'lm': self.settings.lm_color, 'hm': self.settings.hm_color},
            # title="dbdt vs time by site_id",
            custom_data=["system_id", "data_id", "site_id"],
            # range_y=[self.settings.dbdt_min, self.settings.dbdt_max]

        )
        fig2.update_traces(line_width=2)


        for trace in fig3.data:
            fig.add_trace(trace)

        for trace in fig2.data:
            fig.add_trace(trace)

        # fig.update_layout(yaxis_range=[self.settings.dbdt_min, self.settings.dbdt_max])


        return fig    

    def observed_only(self):

        y_axis                                             = 'dbdt_syn'
        df_tmp                                             = self.dataframe.sort_values(['site_id', 'system_id',  self.settings.x_axis])
        df_tmp['include'] = include_mask(df_tmp)
        # lm_factor = compute_lm_scaling(self.dataframe, self.settings.lm_factor)
        lm_factor = self.settings.lm_factor
        hm_factor = self.settings.hm_factor
        df_tmp.loc[moment_of(df_tmp) == 0, 'dbdt']      *= lm_factor
        df_tmp.loc[moment_of(df_tmp) == 1, 'dbdt']      *= hm_factor
        df_tmp.loc[df_tmp['site_id'] == -1, 'include']  = False

        df_tmp['system_id']                                = moment_of(df_tmp).map({0: 'lm', 1: 'hm'})

        error_ub,error_lb = 'error_ub', 'error_lb'
        # if True:
        #     error_ub = None
        #     error_lb = None
        # title = "Sounding curve"
        # if df_tmp['site_id'].nunique()==1:
        #     title += f" site {df_tmp['site_id'].iloc[0]}"
        fig = px.scatter(
            df_tmp,
            x=self.settings.x_axis,
            y='dbdt',
            color_discrete_sequence=["gray", "gray"],
            color="system_id",
            # title=title,
            custom_data=["system_id", "data_id", "site_id"],
            error_y=error_ub,
            error_y_minus=error_lb,
            range_y=[self.settings.dbdt_min, self.settings.dbdt_max]
        )

        df_tmp.loc[df_tmp['site_id'] == -1, 'include'] = True
        df_tmp.loc[(~df_tmp['include']), 'dbdt'] = np.nan


        
        fig2 = px.scatter(
            df_tmp,
            x=self.settings.x_axis,
            y='dbdt',
            color_discrete_sequence=["black", "black"],
            custom_data=["system_id", "data_id", "site_id"],   # so enabled points can be selected / highlighted too
            color="system_id",
            # title="dbdt vs time by site_id",
            # custom_data=["system_id", "data_id"],
            error_y=error_ub,
            error_y_minus=error_lb,
            range_y=[self.settings.dbdt_min, self.settings.dbdt_max]
        )

        fig3 = px.line(
            df_tmp,
            x=self.settings.x_axis,
            y='dbdt',
            color="system_id",
            line_group="site_id",   # one curve per sounding; without it the line zig-zagged between soundings
            color_discrete_map={'lm': self.settings.lm_color, 'hm': self.settings.hm_color},
            # title="dbdt vs time by site_id",
            custom_data=["system_id", "data_id", "site_id"],
            range_y=[self.settings.dbdt_min, self.settings.dbdt_max]
        )
        fig3.update_traces(line_width=2)
        for trace in fig2.data:
            fig.add_trace(trace)

        for trace in fig3.data:
            fig.add_trace(trace)



        return fig     

    def render(self):
        if self.dataframe is None: return self.empty_render()


        if 'dbdt_syn' in self.dataframe.columns:
            fig = self.compare_synthetic()
        else:
            fig = self.observed_only()
        
        vals = np.abs(self.dataframe["dbdt"].values)
        vals = vals[np.isfinite(vals) & (vals > 0)]

        if len(vals) > 0:
            logvals = np.log10(vals)
            ymin = np.floor(logvals.min()) - 0.2
            ymax = np.ceil(logvals.max()) + 0.2 + np.log10(self.settings.lm_factor)
        else:
            ymin, ymax = -12, -3
        self.settings.dbdt_min = ymin
        self.settings.dbdt_max = ymax
        fig.update_layout(
            yaxis_type="log",
            yaxis_range=[self.settings.dbdt_min, self.settings.dbdt_max],
            xaxis_type="log" if self.settings.x_axis == 'time' else "linear",
            xaxis_title=axis_title(self.settings.x_axis),
            yaxis_title = 'dB/dt [V/m²]',
            margin={"l": 75, "r": 50, "t": 10, "b": 50},
            dragmode='select',
            xaxis=dict(
            showline=True,
            mirror=True,
            linewidth=1,
            linecolor="black"
            ),
            yaxis=dict(
                showline=True,
                mirror=True,
                linewidth=1,
                linecolor="black"
            ))

        shown_groups = set()

        for trace in fig.data:

            # ----- LINES -----
            if trace.mode == "lines":
                if trace.name == "lm":
                    trace.name = "LM lines"
                    trace.legendgroup = "lm_lines"
                elif trace.name == "hm":
                    trace.name = "HM lines"
                    trace.legendgroup = "hm_lines"

            # ----- MARKERS -----
            elif trace.mode == "markers":

                if trace.marker.color == "black":
                    trace.name = "Enabled"
                    trace.legendgroup = "enabled_points"

                elif trace.marker.color == "gray":
                    trace.name = "Disabled"
                    trace.legendgroup = "disabled_points"

            # ---- SHOW LEGEND ONLY ONCE PER GROUP ----
            if trace.legendgroup not in shown_groups:
                trace.showlegend = True
                shown_groups.add(trace.legendgroup)
            else:
                trace.showlegend = False

        # ---- REMOVE LEGEND TITLE ----
        fig.update_layout(legend_title_text=None)
        self.add_axis_menus(fig)
        # no hover labels (they covered the data); 'none' still sends hover events, unlike 'skip'
        fig.update_traces(hoverinfo='none', hovertemplate=None)
        return apply_gate_selection(fig, self)


@nosj
class rhoaSoundingSettings(dbdtSoundingSettings):
    # what the y axis shows: apparent resistivity [Ω·m], or apparent conductivity [mS/m] (1000/rhoa);
    # toggled by clicking the y-axis title (axis menu), like the other '▾' titles
    quantity: Literal['resistivity', 'conductivity'] = field(default='resistivity', metadata={'title': 'Show'})


class rhoaSounding(dbdtSounding):

    @staticmethod
    def to_rhoa(time, dbdt, area=1., current=1.):
        from numpy import pi
        from __main__ import sesh
        # x = sesh.data.dmfwr.source.x
        # area = (x.max() - x.min())**2
        area=1
        mu0 = 4 * pi * 1e-7
        if dbdt.ndim > time.ndim:
            t = time[np.newaxis, :]
        else:
            t = time
        rho_a = ((current*area)**(2/3) * (mu0**(5/3))) / ((20 * dbdt)**(2/3) * (pi**(1/3)) * time**(5/3))
        return rho_a


    def rhoa_range(self):
        """log10 y range of the shown apparent resistivities: all enabled points and the model curves, and the bulk
        (5-95 %) of the disabled ones, so a few wild noisy gates don't squash the rest"""
        df = self.dataframe[self.dataframe['site_id'] != -1] if self.dataframe is not None else None
        if df is None or df.empty:
            return [-1, 2.7]
        with np.errstate(divide='ignore', invalid='ignore'):
            rhoa = np.log10(self.to_rhoa(df['time'].values, np.abs(df['dbdt'].values)))
            syn = np.log10(self.to_rhoa(df['time'].values, np.abs(df['dbdt_syn'].values))) if 'dbdt_syn' in df.columns else np.array([])
        include = include_mask(df).to_numpy()
        keep = np.r_[rhoa[include], syn]
        keep = keep[np.isfinite(keep)]
        rest = rhoa[~include]
        rest = rest[np.isfinite(rest)]
        if len(rest):
            keep = np.r_[keep, np.percentile(rest, [5, 95])]
        if not len(keep):
            return [-1, 2.7]
        lo, hi = keep.min(), keep.max()
        pad = max(0.1, 0.05 * (hi - lo))
        if self.settings.quantity == 'conductivity':
            # log10(1000/rhoa) = 3 - log10(rhoa): the range flips around 3
            return [3. - hi - pad, 3. - lo + pad]
        return [lo - pad, hi + pad]

    def _add_site_lines(self, fig, dataframe, y_axis):
        colors = {'lm': self.settings.lm_color, 'hm': self.settings.hm_color}
        custom_data = ['system_id', 'data_id', 'site_id']
        x_axis = self.settings.x_axis

        for system_id, system_data in dataframe.groupby('system_id', sort=False):
            x_values = []
            y_values = []
            point_data = []
            for _, site_data in system_data.groupby('site_id', sort=False):
                if x_values:
                    x_values.append(None)
                    y_values.append(None)
                    point_data.append([None, None, None])
                x_values.extend(site_data[x_axis].tolist())
                y_values.extend(site_data[y_axis].tolist())
                point_data.extend(site_data[custom_data].to_numpy().tolist())

            fig.add_trace(go.Scatter(
                x=x_values,
                y=y_values,
                customdata=point_data,
                mode='lines',
                line=dict(color=colors.get(system_id), width=2),
                name=system_id,
                connectgaps=False,
                hovertemplate=(
                    f'system_id={system_id}<br>{x_axis}=%{{x}}<br>'
                    f'{y_axis}=%{{y}}<extra></extra>'
                ),
            ))


    def __init__(self, **kwargs):
        settings = kwargs.pop('settings', rhoaSoundingSettings(id='rhoa'))
        super().__init__(id='rhoa', settings=settings)
        for key, value in kwargs.items():
            setattr(self, key, value)
        self.settings.dbdt_min = 0
        self.settings.dbdt_max = 3

    def _apply_quantity(self, df_tmp):
        """conductivity instead of resistivity on the y axis: sigma_a = 1000 / rho_a [mS/m]"""
        if self.settings.quantity == 'conductivity':
            with np.errstate(divide='ignore', invalid='ignore'):
                df_tmp['rhoa'] = 1000. / df_tmp['rhoa']
                if 'rhoa_syn' in df_tmp.columns:
                    df_tmp['rhoa_syn'] = 1000. / df_tmp['rhoa_syn']
        return df_tmp


    def compare_synthetic(self):

        df_tmp                                             = self.dataframe.sort_values(['site_id', 'system_id',  self.settings.x_axis])
        df_tmp['rhoa'] = self.to_rhoa(df_tmp['time'].values, np.abs(df_tmp['dbdt'].values))
        df_tmp['rhoa_syn'] = self.to_rhoa(df_tmp['time'].values, np.abs(df_tmp['dbdt_syn'].values))
        self._apply_quantity(df_tmp)
        df_tmp['include'] = include_mask(df_tmp)
        df_tmp.loc[df_tmp['site_id'] == -1, 'include']  = False


        df_tmp['system_id']                                = moment_of(df_tmp).map({0: 'lm', 1: 'hm'})

        error_ub,error_lb = 'error_ub', 'error_lb'
        # if True:
        #     error_ub = None
        #     error_lb = None
        # title = "Apparent Resistivity"
        # if df_tmp['site_id'].nunique()==1:
        #     title += f" site {df_tmp['site_id'].iloc[0]}"
        fig = px.scatter(
            df_tmp,
            x=self.settings.x_axis,
            y='rhoa',
            color_discrete_sequence=["gray", "gray"],
            color="system_id",
            # title=title,
            custom_data=["system_id", "data_id", "site_id"],
            error_y=error_ub,
            error_y_minus=error_lb
        )

        df_tmp.loc[df_tmp['site_id'] == -1, 'include'] = True
        df_tmp.loc[(~df_tmp['include']), 'rhoa']       = np.nan
        df_tmp.loc[(~df_tmp['include']), 'rhoa_syn']   = np.nan


        
        fig3 = px.scatter(
            df_tmp,
            x=self.settings.x_axis,
            y='rhoa',
            color_discrete_sequence=["black", "black"],
            custom_data=["system_id", "data_id", "site_id"],   # so enabled points can be selected / highlighted too
            color="system_id",

            # custom_data=["system_id", "data_id"],
            error_y=error_ub,
            error_y_minus=error_lb,
        )

        for trace in fig3.data:
            fig.add_trace(trace)

        self._add_site_lines(fig, df_tmp, 'rhoa_syn')

        return fig    

    def observed_only(self):

        df_tmp                                             = self.dataframe.sort_values(['site_id', 'system_id',  self.settings.x_axis])
        df_tmp['rhoa'] = self.to_rhoa(df_tmp['time'].values, np.abs(df_tmp['dbdt'].values))
        self._apply_quantity(df_tmp)
        df_tmp['include'] = include_mask(df_tmp)
        df_tmp.loc[df_tmp['site_id'] == -1, 'include']  = False

        df_tmp['system_id']                                = moment_of(df_tmp).map({0: 'lm', 1: 'hm'})

        error_ub,error_lb = 'error_ub', 'error_lb'
        # if True:
        #     error_ub = None
        #     error_lb = None
        # title = "Apparent Resistivity"
        # if df_tmp['site_id'].nunique()==1:
        #     title += f" site {df_tmp['site_id'].iloc[0]}"
        fig = px.scatter(
            df_tmp,
            x=self.settings.x_axis,
            y='rhoa',
            color_discrete_sequence=["gray", "gray"],
            color="system_id",
            # title=title,
            custom_data=["system_id", "data_id", "site_id"],
            error_y=error_ub,
            error_y_minus=error_lb
        )

        df_tmp.loc[df_tmp['site_id'] == -1, 'include'] = True
        df_tmp.loc[(~df_tmp['include']), 'rhoa'] = np.nan


        
        fig2 = px.scatter(
            df_tmp,
            x=self.settings.x_axis,
            y='rhoa',
            color_discrete_sequence=["black", "black"],
            custom_data=["system_id", "data_id", "site_id"],   # so enabled points can be selected / highlighted too
            color="system_id",
            # custom_data=["system_id", "data_id"],
            error_y=error_ub,
            error_y_minus=error_lb,
        )

        for trace in fig2.data:
            fig.add_trace(trace)

        self._add_site_lines(fig, df_tmp, 'rhoa')

        return fig  

    def add_axis_menus(self, fig):
        super().add_axis_menus(fig)   # the x-axis menu (time / gate id)
        # the y-axis title opens the resistivity/conductivity menu (the '▾' marks it clickable, as axismenu.js expects)
        menus = dict((fig.layout.meta or {}).get('menus') or {})
        menus['y'] = axis_menu({'type': f'settings-{self.id}', 'key': 'quantity'},
                               [('Apparent resistivity', 'resistivity'), ('Apparent conductivity', 'conductivity')],
                               self.settings.quantity)
        title = axis_title(self.settings.quantity)          # 'Resistivity [Ω·m]' / 'Conductivity [mS/m]'
        fig.update_layout(meta={'menus': menus},
                          yaxis_title=f'Apparent {title[0].lower() + title[1:]} ▾')

    def render(self):
        fig = super().render()

        fig.update_layout(
            yaxis_type="log",
            yaxis_range=self.rhoa_range(),
            xaxis_type="log" if self.settings.x_axis == 'time' else "linear",
            xaxis_title=axis_title(self.settings.x_axis),
            yaxis_title=f'Apparent {axis_title(self.settings.quantity)[0].lower() + axis_title(self.settings.quantity)[1:]}',
            margin={"l": 75, "r": 50, "t": 10, "b": 50},
            dragmode='select',
            xaxis=dict(
            showline=True,
            mirror=True,
            linewidth=1,
            linecolor="black"
            ),
            yaxis=dict(
                showline=True,
                mirror=True,
                linewidth=1,
                linecolor="black"
            ))

        shown_groups = set()

        for trace in fig.data:

            # ----- LINES -----
            if trace.mode == "lines":
                if trace.name == "lm":
                    trace.name = "LM lines"
                    trace.legendgroup = "lm_lines"
                elif trace.name == "hm":
                    trace.name = "HM lines"
                    trace.legendgroup = "hm_lines"

            # ----- MARKERS -----
            elif trace.mode == "markers":

                if trace.marker.color == "black":
                    trace.name = "Enabled"
                    trace.legendgroup = "enabled_points"

                elif trace.marker.color == "gray":
                    trace.name = "Disabled"
                    trace.legendgroup = "disabled_points"

            # ---- SHOW LEGEND ONLY ONCE PER GROUP ----
            if trace.legendgroup not in shown_groups:
                trace.showlegend = True
                shown_groups.add(trace.legendgroup)
            else:
                trace.showlegend = False

        # ---- REMOVE LEGEND TITLE ----
        fig.update_layout(legend_title_text=None)
        self.add_axis_menus(fig)
        return fig

@nosj
class dbdtSectionSettings(PanelSettings):
    lm_color: str = '#2D81FF'
    hm_color: str = '#ff0000'
    lm_factor: float = 20.0
    hm_factor: float = 1.0
    x_axis: Literal['daytime', 'site_id', 'longitude', 'latitude', 'distance'] = 'site_id'
    y_axis: str = 'dbdt_syn'
    moments: Literal['LM and HM', 'LM only', 'HM only'] = 'LM and HM'
    plot_disabled: bool = True
    dbdt_max: float = -3
    dbdt_min: float = -12
    radius: float = 100.

    def __getattribute__(self, name):
        x_axis = super().__getattribute__(name)
        if name == 'x_axis':
            if x_axis.lower().startswith('line'):
                line_id = int(float(x_axis.split(' ')[-1]))
                x_axis = f'_line_{line_id:0.0f}_x'        
        return x_axis

class dbdtSection(Panel):
    dataframe = None
    highlighted: int = None
    buffer_start: int = 0
    buffer_len: int = 50
    buffer: SiteBuffer = None

    def __init__(self, **kwargs):
        settings = kwargs.pop('settings', dbdtSectionSettings(id='tTEM'))
        super().__init__(id='tTEM', settings=settings)
        for key, value in kwargs.items():
            setattr(self, key, value)

    def calc_xlim(self, site_ids):

        x_axis = self.settings.x_axis
        if x_axis.startswith('_line'):
            from __main__ import sesh
            self.dataframe = sesh.data.copy()
            self.dataframe = self.dataframe.loc[np.abs(self.dataframe[x_axis.replace('_x', '_y')])<self.settings.radius]

        new_df = self.dataframe[self.dataframe['site_id'].isin(site_ids)][x_axis].values
        if len(new_df) == 0:
            return None, None
        xmin, xmax = new_df.min(), new_df.max()
        dx = xmax-xmin
        xmax+= 0.1*dx
        xmin-= 0.1*dx
        return xmin,xmax
    
    def compare_synthetic(self):
        x_axis = self.settings.x_axis

        y_axis                                             = self.settings.y_axis
        df_tmp = self.dataframe.copy()
        df_tmp                                             = df_tmp.sort_values(['gate_id', x_axis])
        df_tmp['include'] = include_mask(df_tmp)

        # lm_factor = compute_lm_scaling(self.dataframe, self.settings.lm_factor)
        lm_factor = self.settings.lm_factor
        hm_factor = self.settings.hm_factor
        df_tmp.loc[moment_of(df_tmp) == 0, 'dbdt_syn']  *= lm_factor
        df_tmp.loc[moment_of(df_tmp) == 0, 'dbdt']      *= lm_factor
        df_tmp.loc[moment_of(df_tmp) == 1, 'dbdt_syn']  *= hm_factor
        df_tmp.loc[moment_of(df_tmp) == 1, 'dbdt']      *= hm_factor
        df_tmp['system_id']                                = moment_of(df_tmp).map({0: 'lm', 1: 'hm'})

        x_vals = np.sort(df_tmp[x_axis].unique())

        if x_axis == 'site_id':
            x_vals = x_vals[x_vals > -1]

        n_sites = len(x_vals)

        xmin = x_vals.min()
        xmax = x_vals.max()

        dx = xmax - xmin

        error_ub,error_lb = 'error_ub', 'error_lb'
        if True:
            error_ub = None
            error_lb = None
        
        fig = px.scatter(
            df_tmp,
            x=x_axis,
            y='dbdt',
            color_discrete_sequence=["gray", "gray"],
            color="system_id",
            custom_data=["system_id", "data_id", "site_id"],
            error_y=error_ub,
            error_y_minus=error_lb
        )

        df_tmp.loc[(~df_tmp['include']), 'dbdt'] = np.nan
        df_tmp.loc[(~df_tmp['include']), 'dbdt_syn'] = np.nan

        
        
        fig3 = px.scatter(
            df_tmp,
            x=x_axis,
            y='dbdt',
            color_discrete_sequence=["black", "black"],
            custom_data=["system_id", "data_id", "site_id"],   # so enabled points can be selected / highlighted too
            color="system_id",
            error_y=error_ub,
            error_y_minus=error_lb,
        )

        fig2 = px.line(
            df_tmp,
            x=x_axis,
            y='dbdt_syn',
            color="system_id",
            line_group="gate_id",
            color_discrete_map={'lm': self.settings.lm_color, 'hm': self.settings.hm_color},
            custom_data=["system_id", "data_id", "site_id"],
        )
        fig2.update_traces(line_width=1.5)

        for trace in fig3.data:
            fig.add_trace(trace)

        for trace in fig2.data:
            fig.add_trace(trace)

        shown_groups = set()

        for trace in fig.data:

            # ----- LINES -----
            if trace.mode == "lines":
                if trace.name == "lm":
                    trace.name = "LM lines"
                    trace.legendgroup = "lm_lines"
                elif trace.name == "hm":
                    trace.name = "HM lines"
                    trace.legendgroup = "hm_lines"

            # ----- MARKERS -----
            elif trace.mode == "markers":

                if trace.marker.color == "black":
                    trace.name = "Enabled"
                    trace.legendgroup = "enabled_points"

                elif trace.marker.color == "gray":
                    trace.name = "Disabled"
                    trace.legendgroup = "disabled_points"

            # ---- SHOW LEGEND ONLY ONCE PER GROUP ----
            if trace.legendgroup not in shown_groups:
                trace.showlegend = True
                shown_groups.add(trace.legendgroup)
            else:
                trace.showlegend = False
        dx = xmax - xmin
        fig.update_layout(legend_title_text=None)
        fig.update_xaxes(range=[xmin-0.01*dx, xmax+0.01*dx])


        dx = xmax - xmin
        fig.update_xaxes(range=[xmin-0.01*dx, xmax+0.01*dx])
        return fig    

    def observed_only(self):
        y_axis                                             = self.settings.y_axis
        x_axis = self.settings.x_axis

        df_tmp = self.dataframe[self.dataframe['gate_id']>-1]
        df_tmp                                             = df_tmp.sort_values(['gate_id', x_axis])
        df_tmp['include'] = include_mask(df_tmp)
        # lm_factor = compute_lm_scaling(self.dataframe, self.settings.lm_factor)
        lm_factor = self.settings.lm_factor
        hm_factor = self.settings.hm_factor
        df_tmp.loc[moment_of(df_tmp) == 0, 'dbdt']      *= lm_factor
        df_tmp.loc[moment_of(df_tmp) == 1, 'dbdt']      *= hm_factor
        df_tmp.loc[df_tmp['site_id'] ==  -1, 'include']  = False
        df_tmp['system_id']                                = moment_of(df_tmp).map({0: 'lm', 1: 'hm'})

        # x_axis = df_tmp[x_axis].unique()#.values
        # if x_axis == 'site_id':
        #     x_axis = x_axis[x_axis>-1]
        # xmin,xmax = np.nanmin(x_axis), np.nanmax(x_axis)

        x_vals = np.sort(df_tmp[x_axis].unique())

        if x_axis == 'site_id':
            x_vals = x_vals[x_vals > -1]

        n_sites = len(x_vals)

        plot_start = max(0, self.buffer_start)
        plot_end   = min(n_sites, self.buffer_start + self.buffer_len)

        x_slice = x_vals[plot_start:plot_end]

        if len(x_slice) > 0:
            xmin = x_slice.min()
            xmax = x_slice.max()
        else:
            xmin = x_vals.min()
            xmax = x_vals.max()

        dx = xmax - xmin

        error_ub,error_lb = 'error_ub', 'error_lb'
        if True:
            error_ub = None
            error_lb = None
        buffer_start = self.buffer_start
        buffer_len   = self.buffer_len

        x_values = df_tmp.columns.tolist()
        n_sites  = len(x_values)
        plot_start = max(0, buffer_start)
        plot_end   = min(n_sites, buffer_start + buffer_len)

        x_slice = x_values[plot_start:plot_end]
        
        fig = px.scatter(
            df_tmp,
            x=x_axis,
            y='dbdt',
            color_discrete_sequence=["gray", "gray"],
            color="system_id",
            # title="Manual processing",
            custom_data=["system_id", "data_id", "site_id"],
            error_y=error_ub,
            error_y_minus=error_lb,
        )

        df_tmp.loc[df_tmp['site_id'] == -1, 'include'] = True
        df_tmp.loc[(~df_tmp['include']), 'dbdt'] = np.nan
        
        fig3 = px.scatter(
            df_tmp,
            x=x_axis,
            y='dbdt',
            color_discrete_sequence=["black", "black"],
            custom_data=["system_id", "data_id", "site_id"],   # so enabled points can be selected / highlighted too
            color="system_id",
            # title="dbdt vs time by site_id",
            # custom_data=["system_id", "data_id"],
            error_y=error_ub,
            error_y_minus=error_lb,
        )

        fig2 = px.line(
            df_tmp,
            x=x_axis,
            y='dbdt',
            line_group="gate_id",
            color="system_id",
            color_discrete_map={'lm': self.settings.lm_color, 'hm': self.settings.hm_color},
            title="dbdt vs time by site_id",
            custom_data=["system_id", "data_id", "site_id"],
        )
        fig2.update_traces(line_width=1.5)

        for trace in fig3.data:
            fig.add_trace(trace)

        for trace in fig2.data:
            fig.add_trace(trace)

        shown_groups = set()

        for trace in fig.data:

            # ----- LINES -----
            if trace.mode == "lines":
                if trace.name == "lm":
                    trace.name = "LM lines"
                    trace.legendgroup = "lm_lines"
                elif trace.name == "hm":
                    trace.name = "HM lines"
                    trace.legendgroup = "hm_lines"

            # ----- MARKERS -----
            elif trace.mode == "markers":

                if trace.marker.color == "black":
                    trace.name = "Enabled"
                    trace.legendgroup = "enabled_points"

                elif trace.marker.color == "gray":
                    trace.name = "Disabled"
                    trace.legendgroup = "disabled_points"

            # ---- SHOW LEGEND ONLY ONCE PER GROUP ----
            if trace.legendgroup not in shown_groups:
                trace.showlegend = True
                shown_groups.add(trace.legendgroup)
            else:
                trace.showlegend = False
        dx = xmax - xmin
        fig.update_layout(legend_title_text=None)
        fig.update_xaxes(range=[xmin-0.01*dx, xmax+0.01*dx])
        
        return fig  

    def observed_by_gate_id(self):
        y_axis                                             = self.settings.y_axis
        x_axis = self.settings.x_axis

        df_tmp = self.dataframe.copy()
        df_tmp                                             = df_tmp.sort_values(['gate_id', x_axis])
        df_tmp['include'] = include_mask(df_tmp)
        # lm_factor = compute_lm_scaling(self.dataframe, self.settings.lm_factor)
        lm_factor = self.settings.lm_factor
        hm_factor = self.settings.hm_factor
        df_tmp.loc[moment_of(df_tmp) == 0, 'dbdt']      *= lm_factor
        df_tmp.loc[moment_of(df_tmp) == 1, 'dbdt']      *= hm_factor
        df_tmp.loc[df_tmp['site_id'] ==  -1, 'include']  = False
        df_tmp['system_id']                                = moment_of(df_tmp).map({0: 'lm', 1: 'hm'})

        error_ub,error_lb = 'error_ub', 'error_lb'
        if True:
            error_ub = None
            error_lb = None
        
        fig = px.scatter(
            df_tmp,
            x=x_axis,
            y='gate_id',
            color="log10_dbdt",
            custom_data=["system_id", "data_id", "site_id"],
        )
        #fig.update

        # df_tmp.loc[(~df_tmp['include']), 'dbdt'] = np.nan

        
        
        # fig3 = px.scatter(
        #     df_tmp,
        #     x='gate_id',
        #     y='dbdt',
        #     color_discrete_sequence=["black", "black"],
        #     color="system_id",
        #     error_y=error_ub,
        #     error_y_minus=error_lb,
        # )

        # fig2 = px.line(
        #     df_tmp,
        #     x='gate_id',
        #     y='dbdt',
        #     line_group="site_id",
        #     color="system_id",
        #     color_discrete_map={'lm': self.settings.lm_color, 'hm': self.settings.hm_color},
        #     title="dbdt vs time by site_id",

        return fig

    def render(self):
        print("Rendering section")
        if self.dataframe is None: return self.empty_render()
        x_axis = self.settings.x_axis
        from __main__ import sesh
        if x_axis.startswith('_line') and x_axis in sesh.data.columns:
            line_id = int(float(x_axis.split('_')[-2]))
            self.dataframe = sesh.data.copy()
            self.dataframe = self.dataframe.loc[np.abs(self.dataframe[x_axis.replace('_x', '_y')])<self.settings.radius]
            x_min = 0
            x_max = sesh.lines[sesh.lines.line==line_id].total_length.max()
        else:
            # back to all sites (the line branch narrows self.dataframe to those near the line)
            if sesh.data is not None:
                self.dataframe = sesh.data.copy()
            x_min = None
            x_max = None
        # LM / HM only (gear menu): hiding a moment through the legend left the other moment's data and range
        moment = moment_of(self.dataframe)
        show = {'LM and HM': (0, 1), 'LM only': (0,), 'HM only': (1,)}.get(self.settings.moments, (0, 1))
        self.dataframe = self.dataframe[moment.isin(show)]
        site_x = site_positions(self.dataframe, x_axis)
        self._site_buffer_site_x = site_x
        if len(site_x) == 0:
            fig = self.message_render(f'No sites within {self.settings.radius:g} m of {axis_label(x_axis)}' if x_axis.startswith('_line') else 'No sites')
            self.add_axis_menus(fig, x_axis)
            self._site_buffer_static_shapes = site_buffer_static_shapes(fig)
            return fig

        if self.settings.y_axis=='gate_id':
            fig = self.observed_by_gate_id()
            apply_site_buffer(fig, site_x, self.buffer)
            self.add_axis_menus(fig, x_axis)
            apply_gate_selection(fig, self)
            self._site_buffer_static_shapes = site_buffer_static_shapes(fig)
            return fig

        if 'dbdt_syn' in self.dataframe.columns:
            fig = self.compare_synthetic()
        else:
            fig = self.observed_only()

        # y range of the moments shown, with their LM/HM factors applied
        factor = np.where(moment_of(self.dataframe) == 0, self.settings.lm_factor, self.settings.hm_factor)
        vals = np.abs(self.dataframe["dbdt"].values * factor)
        vals = vals[np.isfinite(vals) & (vals > 0)]

        if len(vals) > 0:
            logvals = np.log10(vals)
            ymin = np.floor(logvals.min()) - 0.2
            ymax = np.ceil(logvals.max()) + 0.2
        else:
            ymin, ymax = -12, -3

        self.settings.dbdt_min = ymin
        self.settings.dbdt_max = ymax

        fig.update_layout(
            yaxis_type="log",
            yaxis_range=[self.settings.dbdt_min, self.settings.dbdt_max],
            yaxis_title="dB/dt [V/m²]",
            # the right margin grows to fit the legend, so it never covers the last sites
            margin={"l": 75, "r": 20, "t": 30, "b": 50, "autoexpand": True},
            dragmode='select',
            xaxis=dict(
            showline=True,
            mirror=True,
            linewidth=1,
            linecolor="black"
            ),
            yaxis=dict(
                showline=True,
                mirror=True,
                linewidth=1,
                linecolor="black",
                fixedrange=True
            ))
        fig.update_layout(
            # top right, outside the plot (as in the sounding and apparent resistivity plots)
            legend=dict(x=1.01, y=1, xanchor="left", yanchor="top", bgcolor="rgba(255,255,255,0)"),
            modebar=dict(add=['lasso'], remove=['zoomIn', 'zoomOut', 'toImage', 'plotly-logomark', 'autoScale', 'resetScale2d'])
        )
        if x_min is not None and x_max is not None:
            fig.update_xaxes(range=[x_min, x_max], autorange=False)
        apply_site_buffer(fig, site_x, self.buffer)
        self.add_axis_menus(fig, x_axis)
        # no hover labels; hover events still move the map's hover marker
        fig.update_traces(hoverinfo='none', hovertemplate=None)
        apply_gate_selection(fig, self)
        self._site_buffer_static_shapes = site_buffer_static_shapes(fig)
        return fig

    def add_axis_menus(self, fig, x_axis):
        menus = {'x': section_x_menu(),
                 'y': axis_menu({'type': f'settings-{self.id}', 'key': 'y_axis'}, [('dB/dt', 'dbdt_syn'), ('gate id', 'gate_id')], self.settings.y_axis)}
        fig.update_layout(xaxis_title=axis_title(x_axis)+' ▾', yaxis_title=axis_title(self.settings.y_axis)+' ▾',
                          meta={**site_lookup(self.dataframe, x_axis), 'menus': menus})
        if x_axis == 'daytime':
            fig.update_xaxes(tickformat='d')

@nosj
class AutoProcessing(PanelSettings):
    sign_correction:  bool = False
    remove_negatives: bool = False
    Slope_Filter: bool = False
    Slope_Filter_threshold: int = 5


class Upload(Panel):
    def __init__(self, **kwargs):
        settings = kwargs.pop('settings', AutoProcessing(id='upload', title='Auto Processing Settings'))
        super().__init__(id='upload', settings=settings)
        for key, value in kwargs.items():
            setattr(self, key, value)

    def render(self):
        return html.Div(
            [
                dcc.Upload(
                    id='upload-data',
                    children=html.Div([
                        'Drag and Drop \n or \n',
                        html.A('Select Files')
                    ], style={'height': '110px', 'lineHeight': '100px', 'textAlign': 'center'}),
                    style={
                        'borderWidth': '2px',
                        'borderStyle': 'dashed',
                        'borderRadius': '5px',
                        'textAlign': 'center',
                    },
                    multiple=True,
                    accept='.zip,.xyz,.gex',
                ),
                html.Small("Drop one or more .zip files of USF data (e.g. one per day), or TEM2Go data: the .xyz and .gex "
                           "files exported by stb2xyz (or a .zip of them). Soundings with different loop sizes are "
                           "recognised and inverted with their own system settings.",
                           style={'color': '#6c757d'}),
                dbc.Checkbox(id='upload-append', value=False, label='Add to the loaded data (instead of starting a new project)',
                             style={'marginTop': '6px'}),
                html.Div(id='output-data-upload'),
                html.Div(id='output-data-summary', style={'marginTop': '8px'}),
                dbc.Toast(
                    id='upload-toast',
                    header='Upload',
                    is_open=False,
                    dismissable=True,
                    duration=4000,
                    icon='primary',
                    style={'position': 'fixed', 'top': '70px', 'right': '20px', 'zIndex': 2000, 'minWidth': '280px'}
                ),
                html.Br(),
                html.Div(
                    [
                        dbc.Checkbox(
                            id='use-dem',
                            value=False,
                            label='Use DEM (optional)',
                            style={'marginLeft': '5px'}
                        ),
                        html.Div(
                            [
                                dcc.Upload(
                                    id='upload-dem',
                                    children=html.Div([
                                        'DEM: Drag and Drop \n or \n',
                                        html.A('Select DEM File')
                                    ], style={'height': '90px', 'lineHeight': '80px', 'textAlign': 'center'}),
                                    style={
                                        'borderWidth': '2px',
                                        'borderStyle': 'dashed',
                                        'borderRadius': '5px',
                                        'textAlign': 'center',
                                    },
                                    multiple=False,
                                    accept='.tif,.tiff,.asc,.bil,.dem,.xyz',
                                ),
                                html.Div(id='output-dem-upload'),
                                html.Hr(style={'marginTop': '12px', 'marginBottom': '8px'}),
                                html.Div(
                                    [
                                        html.Div('DEM download (WGS84 lon/lat bbox):', style={'fontWeight': '600', 'marginBottom': '6px'}),
                                        html.Div([
                                            html.Div([
                                                html.Label('Source', style={'fontSize': '12px'}),
                                                dcc.Dropdown(
                                                    id='dem-source',
                                                    options=[
                                                        {'label': 'OpenTopography (global)', 'value': 'opentopo'},
                                                        {'label': 'NCEI ETOPO 2022 (global GeoTIFF)', 'value': 'etopo'},
                                                    ],
                                                    value='opentopo',
                                                    clearable=False,
                                                )
                                            ], style={'width': '60%'}),
                                        ], style={'display': 'flex', 'gap': '10px', 'marginBottom': '8px'}),
                                        html.Div(
                                            [
                                                html.Label('OpenTopography API key', style={'fontSize': '12px'}),
                                                dcc.Input(
                                                    id='dem-api-key',
                                                    type='text',
                                                    value='',
                                                    placeholder='Paste API key (required for OpenTopography)',
                                                    list='dem-api-key-list',
                                                    className='form-control',
                                                    style={'width': '100%', 'borderRadius': '6px'}
                                                ),
                                                html.Datalist(id='dem-api-key-list'),
                                                dbc.Button(
                                                    'History ▼',
                                                    id='dem-api-key-history-toggle',
                                                    color='link',
                                                    size='sm',
                                                    style={'padding': '0', 'marginTop': '6px'}
                                                ),
                                                dbc.Collapse(
                                                    html.Div(
                                                        id='dem-api-key-history',
                                                        style={'marginTop': '6px'}
                                                    ),
                                                    id='dem-api-key-history-collapse',
                                                    is_open=False
                                                ),
                                            ],
                                            id='dem-api-key-container',
                                            style={'marginBottom': '8px'}
                                        ),
                                        html.Div([
                                            html.Div([
                                                html.Label('Min lon', style={'fontSize': '12px'}),
                                                dcc.Input(id='dem-bbox-minlon', type='number', placeholder='-180', debounce=True, style={'width': '100%'})
                                            ], style={'width': '24%'}),
                                            html.Div([
                                                html.Label('Min lat', style={'fontSize': '12px'}),
                                                dcc.Input(id='dem-bbox-minlat', type='number', placeholder='-90', debounce=True, style={'width': '100%'})
                                            ], style={'width': '24%'}),
                                            html.Div([
                                                html.Label('Max lon', style={'fontSize': '12px'}),
                                                dcc.Input(id='dem-bbox-maxlon', type='number', placeholder='180', debounce=True, style={'width': '100%'})
                                            ], style={'width': '24%'}),
                                            html.Div([
                                                html.Label('Max lat', style={'fontSize': '12px'}),
                                                dcc.Input(id='dem-bbox-maxlat', type='number', placeholder='90', debounce=True, style={'width': '100%'})
                                            ], style={'width': '24%'}),
                                        ], style={'display': 'flex', 'gap': '6px', 'marginBottom': '8px'}),
                                        html.Div(
                                            [
                                                dbc.Button('Use data extent', id='dem-bbox-from-data', color='secondary', outline=True, size='sm'),
                                            ],
                                            style={'marginBottom': '8px'}
                                        ),
                                        html.Div([
                                            html.Div([
                                                html.Label('Resolution', style={'fontSize': '12px'}),
                                                dcc.Dropdown(
                                                    id='dem-resolution',
                                                    options=[
                                                        {'label': 'Global Copernicus GLO-30 (~30 m)', 'value': 'opentopo_cop30'},
                                                        {'label': 'Global SRTMGL1 (~30 m)', 'value': 'opentopo_srtmgl1'},
                                                        {'label': 'Global SRTMGL3 (~90 m)', 'value': 'opentopo_srtmgl3'},
                                                        {'label': 'Global ALOS (~30 m)', 'value': 'opentopo_alos'},
                                                        {'label': 'ETOPO2022 30 arc-second (surface, global)', 'value': 'etopo_30s'},
                                                        {'label': 'ETOPO2022 60 arc-second (surface, global)', 'value': 'etopo_60s'},
                                                    ],
                                                    value='opentopo_cop30',
                                                    clearable=False,
                                                )
                                            ], style={'width': '60%'}),
                                            html.Div([
                                                dbc.Button(
                                                    'Download DEM',
                                                    id='download-dem',
                                                    color='primary',
                                                    style={'flex': '1', 'height': '42px'}
                                                ),
                                                dbc.Button(
                                                    'Save DEM + KML',
                                                    id='save-dem',
                                                    color='secondary',
                                                    outline=True,
                                                    disabled=True,
                                                    style={'flex': '1', 'height': '42px'}
                                                ),
                                            ], style={'width': '40%', 'display': 'flex', 'gap': '6px', 'marginTop': '18px', 'alignItems': 'flex-start'}),
                                        ], id='dem-resolution-container', style={'display': 'flex', 'gap': '10px', 'alignItems': 'flex-start'}),
                                        html.Div(
                                            [
                                                dbc.Button(
                                                    'Load DEM vs GPS',
                                                    id='load-dem-vs-gps',
                                                    color='secondary',
                                                    outline=False,
                                                    style={'width': '100%', 'backgroundColor': '#7B2CBF', 'borderColor': '#7B2CBF'}
                                                ),
                                            ],
                                            style={'marginTop': '8px'}
                                        ),
                                        html.Div(
                                            [
                                                dbc.Button(
                                                    'Restore GPS elevation',
                                                    id='restore-gps-elevation',
                                                    color='secondary',
                                                    outline=True,
                                                    style={'width': '100%'},
                                                    disabled=True
                                                ),
                                            ],
                                            style={'marginTop': '6px'}
                                        ),
                                        html.Div(id='output-dem-download', style={'marginTop': '6px'}),
                                        html.Div(id='output-dem-save', style={'marginTop': '6px'}),
                                        html.Div(id='output-dem-load', style={'marginTop': '6px'})
                                    ]
                                ),
                            ],
                            id='dem-upload-container',
                            style={'display': 'none', 'marginTop': '10px'}
                        ),
                    ],
                    id='dem-options-container',
                    style={'display': 'none'}
                ),
            html.Br(),
                html.Div(
                    [
                        dbc.Checkbox(
                            id='use-borehole',
                            value=False,
                            label='Use Borehole Data (optional)',
                            style={'marginLeft': '5px'}
                        ),
                        html.Div(
                            [
                                dcc.Upload(
                                    id='upload-borehole',
                                    children=html.Div([
                                        'Borehole: Drag and Drop .bor file or ',
                                        html.A('Select File')
                                    ], style={'height': '80px', 'lineHeight': '70px', 'textAlign': 'center'}),
                                    style={
                                        'borderWidth': '2px',
                                        'borderStyle': 'dashed',
                                        'borderRadius': '5px',
                                        'textAlign': 'center',
                                    },
                                    multiple=False,
                                    accept='.bor',
                                ),
                                html.Small("A .bor file: per borehole BoreholeNo=, XUTM=, YUTM=, Elevation=, UTMZone= (e.g. 32 or "
                                           "32S) and a table 'Top Bottom LayerDescription RockType'. Boreholes are shown on the "
                                           "map, in the model section and 3D view; click one to compare it with the nearest TEM models.",
                                           style={'color': '#6c757d'}),
                                html.Div(id='output-borehole-upload', style={'marginTop': '6px'}),
                            ],
                            id='borehole-upload-container',
                            style={'display': 'none', 'marginTop': '10px'}
                        ),
                    ],
                    id='borehole-options-container',
                    style={'display': 'block'}
                ),


        ],
        )
    
    def initialize(self):
        session_text = "### Recent sessions\n"
        if self.session_files is None or len(self.session_files) == 0:
            session_text += "no previous session:\n"
        else:
            for f in self.session_files:
                cfolder = f.strip().replace('\\', '/')
                session_text += f"- [{cfolder}](#load=\"{cfolder.replace(' ', '%20')}\")\n"
        session_text += "- [open session](#open_session)\n"
        return html.Div([
            html.Div([
                html.H1("Welcome to sea anemone", style={'textAlign': 'center', 'margin': 0}),
                html.Img(
                    src='/assets/logo.png',
                    alt='HydroGeophysics Group, Aarhus University',
                    style={'position': 'absolute', 'right': 0, 'top': '50%', 'transform': 'translateY(-50%)', 'width': '200px', 'maxWidth': '20%', 'height': 'auto'}
                )
            ], style={'position': 'relative', 'display': 'flex', 'justifyContent': 'center', 'alignItems': 'center', 'minHeight': '70px'}),
            dcc.Markdown("### Upload your data to get started."),
            self.render(),
            html.Div([
                html.Div(['Working directory: '], id="current-working-directory-label", style={"marginLeft":"10px", "marginTop": "10px", 'display': 'inline-block'}),
                html.A("Select directory", href="#change_working", id="current-working-directory", style={"cursor": "pointer", "color": "blue", "textDecoration": "underline", "marginLeft":"10px", "marginTop": "10px", 'display': 'inline-block'}, title='change directory')
            ]),
            dcc.Markdown("---"),
            dcc.Markdown(session_text),
            gear_maker(self.id),
            html.Div([
                html.Div(className='spinner-border text-primary', role='status'),
                html.Div('Loading data...', style={'marginTop': '10px', 'fontWeight': '600'}),
            ], id='data-loading-overlay', style={
                'position': 'absolute',
                'inset': 0,
                'zIndex': 2000,
                'display': 'none',
                'alignItems': 'center',
                'justifyContent': 'center',
                'flexDirection': 'column',
                'backgroundColor': 'rgba(255, 255, 255, 0.45)',
            })],
            style={'margin': '10px', 'position': 'relative', 'height': '100%'}
        )


class TableOverview(Panel):
    def __init__(self):
        super().__init__(id='table_overview')

    def initialize(self):
        return html.Div([
            # only the sites table is shown (the per-gate and per-layer tables were too long to be of use); the
            # selector stays, hidden, should the other tables come back
            dcc.Tabs(
                id='table-overview-source',
                value='sites',
                children=[dcc.Tab(label='Sites', value='sites')],
                style={'display': 'none'},
            ),
            html.Div([
                html.Span(id='table-overview-status', style={'color': '#6c757d'}),
                html.Span(id='table-selection-count', style={'fontWeight': 600, 'marginLeft': '12px'}),
                html.Div(style={'flex': 1}),
                dbc.Button('Select all', id='table-select-all', size='sm', color='secondary', outline=True),
                dbc.Button('Clear', id='table-select-none', size='sm', color='secondary', outline=True),
                dbc.Button('Disable', id='table-disable-selected', size='sm', color='danger'),
                dbc.Button('Enable', id='table-enable-selected', size='sm', color='success'),
            ], style={'display': 'flex', 'alignItems': 'center', 'gap': '8px', 'padding': '4px 6px 8px 6px',
                      'whiteSpace': 'nowrap', 'flexWrap': 'wrap'}),
            dcc.ConfirmDialog(id='table-disable-confirm'),
            dbc.Tooltip('Click rows to tick/untick them (shift-click ticks a range). Or type in a column\'s filter '
                        'box in the header (e.g. >5 for misfit) and press this to tick every row that passes the '
                        'filter, on all pages.', target='table-select-all', placement='top'),
            dbc.Tooltip('Switch off all gates of the ticked soundings (they turn grey on the map and are left out of '
                        'the next inversion).', target='table-disable-selected', placement='top'),
            dbc.Tooltip('Undo manual changes on the ticked soundings: their gates go back to what the automatic '
                        'processing kept.', target='table-enable-selected', placement='top'),
            dash_table.DataTable(
                id='table-overview-data',
                data=[],
                columns=[],
                page_size=50,
                sort_action='native',
                filter_action='native',
                row_selectable='multi',
                selected_row_ids=[],
                fixed_rows={'headers': True},
                # height/overflow are set in styles.css: the table fills the panel and only its body
                # scroller (dt-table-container__row-1) scrolls, with always-visible scrollbars
                style_table={'overflow': 'hidden'},
                style_cell={
                    'minWidth': '100px',
                    'width': '140px',
                    'maxWidth': '300px',
                    'overflow': 'hidden',
                    'textOverflow': 'ellipsis',
                    'textAlign': 'left',
                    'padding': '6px',
                },
                style_header={'fontWeight': 'bold'},
            ),
        ], id=self.id, style={'height': '100%', 'display': 'flex', 'flexDirection': 'column', 'padding': '8px'})

    def add_callbacks(self, app):
        super().add_callbacks(app)

        @app.callback(
            Output('table-overview-data', 'data'),
            Output('table-overview-data', 'columns'),
            Output('table-overview-status', 'children'),
            Input('table-overview-source', 'value'),
            Input('review_layout', 'n_clicks'),
            Input('table-overview-refresh', 'data'),
        )
        def update_table_overview(source, *_):
            from __main__ import sesh

            if source == 'sites':
                dataframe = sesh.overview if sesh.data is not None else None
            else:
                dataframe = sesh.data if source == 'input' else sesh.models
            if dataframe is None or dataframe.empty:
                status = {
                    'sites': 'No data have been loaded.',
                    'input': 'No input measurements have been loaded.',
                    'models': 'No inversion/model results are available yet.',
                }[source]
                return [], [], status

            # internal per-line columns out; rounded floats; NA/NaN as empty cells (pd.NA in the nullable manual flags
            # can't be sent to the browser, which left the table empty)
            columns = [c for c in dataframe.columns if not str(c).startswith('_')]
            first = [c for c in ('site_id', 'misfit') if c in columns]   # misfit right after the site id
            dataframe = dataframe[first + [c for c in columns if c not in first]].copy()
            for column in dataframe.columns:
                if pd.api.types.is_float_dtype(dataframe[column]):
                    dataframe[column] = dataframe[column].round(4)
            numeric = {c for c in dataframe.columns if pd.api.types.is_numeric_dtype(dataframe[c]) and not pd.api.types.is_bool_dtype(dataframe[c])}
            dataframe = dataframe.astype(object).where(dataframe.notna(), None)
            # numeric columns filter as numbers ('>5'), not as text
            columns = [{'name': str(column), 'id': str(column), **({'type': 'numeric'} if column in numeric else {})}
                       for column in dataframe.columns]
            records = dataframe.to_dict('records')
            if 'site_id' in dataframe.columns:
                for record in records:   # row id: the ticks stay on their sites through sorting, filtering, paging
                    record['id'] = record['site_id']
            return records, columns, f'{len(dataframe)} rows'
   
    
import dash_bootstrap_components as dbc

class HotKeyReminder(Panel):
    javascript =     """
        function(id) {
            document.addEventListener("keydown", function(event) {
                // Check if focus is on an input element
                const activeElement = document.activeElement;
                const isInputFocused = activeElement && (
                    activeElement.tagName === 'INPUT' || 
                    activeElement.tagName === 'TEXTAREA' || 
                    activeElement.contentEditable === 'true'
                );
                
                if (event.ctrlKey) {
                    if (event.key == 'd') {
                        document.getElementById('disableButton').click()
                        event.preventDefault()
                        event.stopPropagation()
                    }
                    if (event.key == 'e') {
                        document.getElementById('enableButton').click()
                        event.preventDefault()
                        event.stopPropagation()
                    }
                    if (event.key == 'b') {
                        document.getElementById('beginning-buffer').click()
                        event.preventDefault()
                        event.stopPropagation()
                    }   
                    if (event.key == 's') {
                        if (event.shiftKey) {
                            document.getElementById('saveAsButton').click()
                        } else {
                            document.getElementById('saveButton').click()
                        }
                        event.preventDefault()
                        event.stopPropagation()
                    }
                }
                
                // Arrow keys without Ctrl, but only if not typing in an input
                if (!isInputFocused) {
                    if (event.key == '<' && !event.ctrlKey && !event.metaKey && !event.altKey) {
                        document.getElementById('prev-buffer').click()
                        event.preventDefault()
                        event.stopPropagation()
                    }
                    if (event.key == '>' && !event.ctrlKey && !event.metaKey && !event.altKey) {
                        document.getElementById('next-buffer').click()
                        event.preventDefault()
                        event.stopPropagation()
                    }
                    if (event.key == 'ArrowLeft') {
                        document.getElementById('highlight_prev').click()
                        event.preventDefault()
                        event.stopPropagation()
                    }
                    if (event.key == 'ArrowRight') {
                        document.getElementById('highlight_next').click()
                        event.preventDefault()
                        event.stopPropagation()
                    }
                    if ((event.key == 'l' || event.key == 'L') && !event.ctrlKey && !event.metaKey) {
                        const drawButton = document.getElementById('map_drawline')
                        if (drawButton) drawButton.click()
                    }
                }
            });
            return window.dash_clientside.no_update       
        }
    """

    def __init__(self):
        super().__init__(id='processing_buttons')

    def initialize(self):
        x = html.Div([
            # dcc.Markdown(children='### buttons and hot keys'),
            html.Div(
                [
                    dbc.ButtonGroup([
                    dbc.Button("Disable [ctrl+d]", id='disableButton'),
                    html.Div(style={'width':'6px'}),
                    dbc.Button("Enable  [ctrl+e]", id='enableButton'),
                    ]),
                    html.Div([
                        dbc.Button("🖼️ Export view (.png / .kmz)", id='exportViewButton', color='success', style={"display": "none"}),
                        dbc.Button("🗺️ Export shapefiles (.shp)", id='exportShpButton', color='success', style={"display": "none"}),
                    ], style={'display': 'flex', 'gap': '8px'}),
                    html.Div(dbc.Toast(id="export-toast", header="Export", is_open=False, dismissable=True, duration=12000,
                                       icon="success", style={"position": "fixed", "top": "80px", "right": "20px", "width": 380, "zIndex": 9999})),
                    dbc.ButtonGroup([
                        dbc.Button("Beginning [ctrl+b]", id='beginning-buffer', style={}),
                        html.Div(style={'width':'6px'}),
                        dbc.Button("Previous buffer [shift + <]", id='prev-buffer', style={}),
                        html.Div(style={'width':'6px'}),
                        dbc.Button("Previous [<-]", id='highlight_prev', style={}),
                        html.Div(style={'width':'6px'}),
                        dbc.Button("Next [->]", id='highlight_next', style={}),
                        html.Div(style={'width':'6px'}),
                        dbc.Button("Next buffer [shift + >]", id='next-buffer', style={}),
                        html.Div(style={'width':'12px'}),
                        html.Div(
                            [
                                html.Small(
                                    "Buffer length:",
                                    style={
                                        "color": "#555",
                                        "fontSize": "12px",
                                    }, id="buffer-length-label"
                                ),
                                html.Div(style={'width':'6px'}),
                                dcc.Input(
                                    id='buffer-length-input',
                                    type='number',
                                    min=1,
                                    step=1,
                                    value=50,
                                    style={
                                        "width": "70px",
                                        "height": "32px",
                                        "fontSize": "13px"
                                    }
                                ),
                            html.Div(style={'width':'12px'}),
                            dbc.Progress(id="buffer-progress",value=0,max=100,style={"height": "18px", "width": "120px"}),
                            html.Div(style={'width':'6px'}),
                            html.Div(id="buffer-progress-text", style={"fontSize": "14px"}),
                            ],
                            style={
                                "display": "flex",
                                "alignItems": "center",
                            }
                        )
                    ]),
                    html.Div(dbc.Toast(id="save-session-toast",header="Session Saved",is_open=False,dismissable=True,duration=8000,icon="success", 
                        style={"position": "fixed","top": "80px","right": "20px","width": 350,"zIndex": 9999})),
                    dbc.ButtonGroup([
                        dbc.Button("Save session [ctrl+s]", id='saveButton'),
                    ]),
                    html.Div(style={'width':'30px'}),
                    dbc.Tooltip("Save the current session to the default location or select a folder", target='saveButton', placement='top'),
                    dbc.Tooltip("Disable the gates selected in the sounding, apparent resistivity or transect plot.", target='disableButton', placement='top'),
                    dbc.Tooltip("Enable the gates selected in the sounding, apparent resistivity or transect plot.", target='enableButton', placement='top'),
                    dbc.Tooltip("Save the map with the model section (or the 3D view, when it is the tab shown) as a picture, and a .kmz for Google Earth, in the working directory.", target='exportViewButton', placement='top'),
                    dbc.Tooltip("Save sites, drawn profiles and boreholes as shapefiles for QGIS in the working directory.", target='exportShpButton', placement='top'),
                    dbc.Tooltip("Go to the first collected data site.", target='beginning-buffer', placement='top'),
                    dbc.Tooltip("Go to the previous buffer of sites.", target='prev-buffer', placement='top'),
                    dbc.Tooltip("Go to the next buffer of sites.", target='next-buffer', placement='top'),
                    dbc.Tooltip("Go to previous.", target='highlight_prev', placement='top'),
                    dbc.Tooltip("Go to next", target='highlight_next', placement='top'),
                ], style={'padding': '10px', 'display': 'flex', 'alignItems': 'center', 'justifyContent': 'space-between'}
                ),
                dcc.Location(id='url_button'),
            ]
        , id='processing_buttons')
        return x
    
    def add_callbacks(self, app):
        super().add_callbacks(app)
        @app.callback(
            Output("buffer-progress", "value"),
            Output("buffer-progress-text", "children"),
            Input("data-buffer", "data"),
            Input("map", "figure"),   # ← triggers when upload completes
            Input({'type': 'settings-tTEM', 'key': 'x_axis'}, 'value'),  # sites are counted along the section axis
            prevent_initial_call=False
        )
        def update_buffer_progress(buffer_data, *_):
            from __main__ import sesh, buf

            if sesh.data is None or "site_id" not in sesh.data.columns:
                return 0, "No data loaded"

            # sites along the section x axis (fewer than all sites when it's a line)
            buffer_data = buf.store()
            total_sites = buffer_data['total']

            if total_sites == 0:
                return 0, "No sites"

            start = buffer_data.get("start_site", 0)
            length = buffer_data.get("length", 0)

            end = min(start + length, total_sites)
            percent = (end / total_sites) * 100

            return percent, f"{start+1}–{end} of {total_sites} sites"
        @app.callback(
            Output("save-session-toast", "is_open"),
            Output("save-session-toast", "children"),
            Input("session-save-complete", "data"),
            prevent_initial_call=True
        )
        def show_save_toast(save_data):
            if not save_data:
                raise PreventUpdate
            # from __main__ import sesh
            # save_dir = getattr(sesh, "session_path", "unknown")

            return True, f"Session saved to: {save_data.get('dir', 'unknown')}"
        @app.callback(
            Output("disableButton", "style"),
            Output("enableButton", "style"),

            Output("beginning-buffer", "style"),
            Output("prev-buffer", "style"),
            Output("next-buffer", "style"),
            Output("highlight_prev", "children"),
            Output("highlight_next", "children"),
            Output("buffer-length-input", "style"),
            Output("buffer-progress", "style"),
            Output("buffer-progress-text", "style"),
            Output('buffer-length-label', 'style'),
            Output('exportViewButton', 'style'),
            Output('exportShpButton', 'style'),

            Input("interpret_layout", "color"),
            prevent_initial_call=True
        )
        def interpret_mode_ui(color):
            # Interpret: no data processing (Disable / Enable) and no buffer paging, but the exports. What isn't
            # used is taken out of the bar (display none), so the buttons that stay have room and keep to one line.
            gone = {"display": "none"}
            if color != "primary":
                return (
                {},  # disableButton
                {},  # enableButton
                {},  # beginning-buffer
                {},  # prev-buffer
                {},  # next-buffer
                'Previous [<-]',  # highlight_prev
                'Next [->]',  # highlight_next
                {"width": "70px", "height": "32px", "fontSize": "13px"},  # buffer-length-input
                {"height": "18px", "width": "120px"},  # buffer-progress
                {"fontSize": "14px", "whiteSpace": "nowrap"},  # buffer-progress-text
                {"color": "#555", "fontSize": "12px", "whiteSpace": "nowrap"},  # buffer-length-label
                gone,
                gone,
            )
            return (
                gone,  # disableButton
                gone,  # enableButton
                gone,  # beginning-buffer
                gone,  # prev-buffer
                gone,  # next-buffer
                "◀ Previous sounding [←]",  # highlight_prev
                "Next sounding [→] ▶",  # highlight_next
                gone,  # buffer-length-input
                gone,  # buffer-progress
                gone,  # buffer-progress-text
                gone,  # buffer-length-label
                {},
                {},
            )
