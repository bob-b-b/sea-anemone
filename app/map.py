from basepanel import *
import plotly.io as pio
from typing import Literal
import plotly.express as px
import plotly.graph_objects as go
from dash import dash_table, ctx, no_update, Patch, ClientsideFunction
import numpy as np
from nosj import nosj
import utm
import pandas as pd
from pandas import DataFrame, concat
from session import clean_table


DEPTH_INTERVALS = ['0-5', '5-10', '10-15', '15-20', '20-30', '30-40', '40-50', '50-75', '75-100', '100-125', '125-150', '150-200', '200-250', '300-400', '400-500']

line_colors = [
    '#1f77b4',  # muted blue
    '#ff7f0e',  # safety orange
    '#2ca02c',  # cooked asparagus green
    '#d62728',  # brick red
    '#9467bd',  # muted purple
    '#8c564b',  # chestnut brown
    '#e377c2',  # raspberry yogurt pink
    '#7f7f7f',  # middle gray
    '#bcbd22',  # curry yellow-green
    '#17becf'   # blue-teal
]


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




def cdist(lat1,lon1,lat2,lon2):
    lat1rad = lat1/(180./np.pi)
    lon1rad = lon1/(180./np.pi)
    lat2rad = lat2/(180./np.pi)
    lon2rad = lon2/(180./np.pi)
    d = 3963. * np.arccos((np.sin(lat1rad)*np.sin(lat2rad))+ \
            np.cos(lat1rad)*np.cos(lat2rad)*np.cos(lon2rad-lon1rad)) * \
            1.609344 * 1000.
    return d


class ProjectionLine:
    def __init__(self, x, y):
        self.x = x
        self.y = y
        dx,dy = x[1]-x[0], y[1]-y[0]
        self.phi = -np.arctan2(dy,dx)
        self.R = np.array([[np.cos(self.phi), -np.sin(self.phi)],
                           [np.sin(self.phi), np.cos(self.phi)]])
        self.iR = np.array([[np.cos(-self.phi), -np.sin(-self.phi)],
                            [np.sin(-self.phi), np.cos(-self.phi)]])

        self.length = np.sqrt(dx**2 + dy**2)
        self.m = dy/dx
        self.b = y[0] - self.m*x[0]

    def inbounds(self, x, y, buffer=np.inf):
        xp,yp = self.to_line_coords(x,y)
        inbounds = (xp>=0) * (xp<=self.length)
        inbounds *= np.abs(yp) <= buffer
        return inbounds
        
    def to_line_coords(self, x, y):
        xt,yt = x-self.x[0], y-self.y[0]
        return np.dot(self.R, np.array([xt,yt]))
    
    def from_line_coords(self, xp, yp):
        xt,yt = np.dot(self.iR, np.array([xp,yp]))
        return xt+self.x[0], yt+self.y[0]
    

    
class Profile:
    def __init__(self, lat, lon):
        x,y,zone,letter = utm.from_latlon(lat, lon)
        self.x = x
        self.y = y
        self.zone = zone
        self.letter = letter
        self.n_segments = len(x)-1
        self.lines = [ProjectionLine(x[i:i+2], y[i:i+2]) for i in range(self.n_segments)]
        self.cumulative_length = np.cumsum([0]+[line.length for line in self.lines])

    @classmethod
    def from_point_list(cls, points):
        x = np.array([point[0] for point in points])
        y = np.array([point[1] for point in points])
        return cls(x,y)
    
    @property
    def length(self):
        return self.cumulative_length[-1]
    
    @property
    def m(self):
        return np.array([line.m for line in self.lines]).squeeze()

    @property
    def b(self):
        return np.array([line.b for line in self.lines]).squeeze()
        
    def inbounds(self, x, y, buffer=np.inf):
        inbounds = np.zeros_like(x, dtype=bool)
        for line in self.lines:
            inbounds += line.inbounds(x,y, buffer=buffer)
        return inbounds

    def to_line_coords(self, x, y, return_segment_index=False):
        if not isinstance(x, np.ndarray): x = np.array([x], dtype=float)
        if not isinstance(y, np.ndarray): y = np.array([y], dtype=float)
        projections = np.zeros((self.n_segments, 2, len(x)))
        projection_dist = np.zeros_like(projections)
        for i,line in enumerate(self.lines):
            projections[i] = line.to_line_coords(x,y)
            projection_dist[i] = projections[i]
            # not in bound points lie beyond the ends of the line segement.
            # There are instances when the extension of a particular line segement gets closer to a point than the line segment that is actually closest to the point. To avoid this, out of bound points get additional perpendicular distance added to them, so the ideal line segment is more likely to get assigned.
            not_inbounds = np.logical_not(line.inbounds(x,y))
            
            projection_dist[i,1,not_inbounds] = np.abs(projection_dist[i,1,not_inbounds]) + np.abs(projections[i,0,not_inbounds])
        idx_min = np.nanargmin(np.abs(projection_dist[:,1:,:]), axis=0)
 
        n_pts = projections.shape[2]
        projections = projections[idx_min[0], :, np.arange(n_pts)]  # (n_pts, 2)
        projections = projections.T  # (2, n_pts)


        projections[0,:] += np.squeeze(self.cumulative_length[idx_min])
        if return_segment_index:
            return projections[0], projections[1], idx_min[0]
        else:
            return projections[0], projections[1]
    
    
    def from_line_coords(self, xp, yp):
        if isinstance(xp, (int, float)):
            xp, yp = np.array([xp], dtype=float), np.array([yp], dtype=float)
        idx = np.clip(np.searchsorted(self.cumulative_length, xp, side='right')-1, 0, self.n_segments-1)
        x = np.zeros_like(xp)
        y = np.zeros_like(yp)
        for i in range(len(xp)):
            x[i], y[i] = self.lines[idx[i]].from_line_coords(xp[i]-self.cumulative_length[idx[i]], yp[i])
        return x,y
    
    @property
    def line_x(self):
        xp,yp = self.to_line_coords(self.x, self.y)
        return xp
    
    @property
    def line_y(self):
        xp,yp = self.to_line_coords(self.x, self.y)
        return yp
    
    def __call__(self, lat, lon):
        x,y,_,__ = utm.from_latlon(lat, lon, force_zone_number=self.zone, force_zone_letter=self.letter)
        x,y = self.to_line_coords(x,y)
        y[x<0] = np.inf
        y[x>self.length] = np.inf
        return x,y


class Grid:
    """
    Square pixels around the sites for the mean-res map, coloured by inverse-distance weighting of the nearest sites.
    The pixel size follows the site spacing (median distance to the nearest site), so large surveys with soundings
    far apart get a map that reaches beyond the site markers instead of a speck under each of them.
    """
    max_pixels = 60000

    def __init__(self, lat, lon, pixel_size=None, buffer_pixel=4, pixel_scale=1.0):
        self.lat = lat
        self.lon = lon
        utm_x, utm_y, zone, letter = utm.from_latlon(lat.mean(), lon.mean())
        self.utm_x, self.utm_y, _, __ = utm.from_latlon(lat, lon, force_zone_number=zone, force_zone_letter=letter)
        self.zone, self.letter = zone, letter
        self.points_latlon = np.column_stack((self.lon, self.lat))
        self.points_xy = np.column_stack((self.utm_x, self.utm_y))
        self.pixel_size = pixel_size
        self.buffer_pixel = buffer_pixel
        self.pixel_scale = pixel_scale   # pixel_size as a fraction of the site spacing, when pixel_size is None
        self.calculate_grid()

    def calculate_grid(self):
        from scipy.spatial import cKDTree

        kdtree = cKDTree(self.points_xy)
        n_points = len(self.points_xy)
        if self.pixel_size is None:
            if n_points > 1:
                nn = kdtree.query(self.points_xy, k=2)[0][:, 1]
                spacing = np.median(nn[nn > 0]) if (nn > 0).any() else 25.
            else:
                spacing = 25.
            self.pixel_size = float(np.clip(spacing * self.pixel_scale, 5., 2000.))
        margin = self.buffer_pixel * self.pixel_size
        xmin, ymin = self.points_xy.min(axis=0) - margin
        xmax, ymax = self.points_xy.max(axis=0) + margin
        # never more than max_pixels pixels around the sites (each is a polygon sent to the browser)
        while True:
            x_centers = np.arange(xmin, xmax + self.pixel_size, self.pixel_size)
            y_centers = np.arange(ymin, ymax + self.pixel_size, self.pixel_size)
            xx, yy = np.meshgrid(x_centers, y_centers)
            pixel_centers = np.column_stack([xx.ravel(), yy.ravel()])
            mesh_points = pixel_centers[kdtree.query(pixel_centers, k=1)[0] <= margin]
            if len(mesh_points) <= self.max_pixels:
                break
            self.pixel_size *= np.sqrt(len(mesh_points) / self.max_pixels) * 1.05
            margin = self.buffer_pixel * self.pixel_size

        corners_x = mesh_points[:, 0][:, None] + np.array([-1,  1, 1, -1, -1])[None, :] * self.pixel_size / 2.
        corners_y = mesh_points[:, 1][:, None] + np.array([-1, -1, 1,  1, -1])[None, :] * self.pixel_size / 2.
        clat, clon = utm.to_latlon(mesh_points[:, 0], mesh_points[:, 1], self.zone, self.letter)
        self.mesh_points = np.column_stack([clon, clat])
        corners_lat, corners_lon = utm.to_latlon(corners_x, corners_y, self.zone, self.letter)

        # k can't exceed the number of sites; a list k keeps the result 2D even for one site
        k = min(6, n_points)
        self.mesh_dists, self.mesh_idxs = kdtree.query(mesh_points, k=list(range(1, k + 1)))

        self.ids = [str(i) for i in range(len(mesh_points))]
        self.geojson = {"type": "FeatureCollection", "features": [
            {"type": "Feature", "id": cell_id,
             "geometry": {"type": "Polygon", "coordinates": [list(zip(corners_lon[i], corners_lat[i]))]}}
            for i, cell_id in enumerate(self.ids)]}
        print('n_pixels:', len(self.mesh_points), ' pixel size: %.0f m' % self.pixel_size)

    def grid_values(self, z_data):
        """
        Inverse-distance blend of each pixel's nearest sites, skipping sites without a value (NaN: the interval is
        below that site's DOI or model). A pixel is only coloured if its nearest site has a value, so around a site
        whose DOI is too shallow the map shows the background rather than its neighbours' values.
        """
        z_data = np.asarray(z_data, dtype=float)
        values = z_data[self.mesh_idxs]
        has_value = np.isfinite(values)
        weight = np.where(has_value, 1. / np.maximum(self.mesh_dists, 1e-6), 0.)
        with np.errstate(invalid='ignore', divide='ignore'):
            z_mesh = (weight * np.where(has_value, values, 0.)).sum(axis=1) / weight.sum(axis=1)
        z_mesh[~has_value[:, 0]] = np.nan
        return z_mesh

    def graph_object(self, z_data, **kwargs):
        z_mesh = self.grid_values(z_data)
        opacity = kwargs.pop('opacity', 1)
        title = kwargs.pop('colorbar_title', 'mean res ▾')
        ticks = kwargs.pop('colorbar_ticks', {})
        return go.Choroplethmap(
            geojson=self.geojson,
            locations=self.ids,
            z=z_mesh,
            showlegend=False,
            marker=dict(opacity=opacity, line=dict(width=0, color=None)),
            showscale=True,
            hoverinfo="skip",
            selectedpoints=[],
            unselected=dict(marker=dict(opacity=opacity)),
            colorbar=dict(
                orientation="h",
                y=-0.01,
                x=0.5,
                xanchor="center",
                yanchor="top",
                len=0.75,
                thickness=10,
                tickangle=0,
                title=dict(text=title, side="bottom"),
                **ticks,
            ),
            **kwargs
        )


@nosj
class MapSettings(PanelSettings):
    zoom: int = 10
    color: str = '#ff0000'
    highlight_color: str= '#ffff00'  # Default highlight color
    plot_by: Literal['', 'misfit', 'doi', 'date', 'mean-res'] = ''
    buffer_color: str= "#ffffff"  # Default buffer color
    hover_color: str= "#00ffff"  # marker for the site under the cursor in the section panels
    dragmode: str='select'
    view: dict = None
    markersize: int=14
    # site markers while the mean resistivity map is shown: small, so they don't cover it
    meanres_markersize: int=4
    line_width: int=3
    legend: bool = False
    # misfit/DOI/date colours (the mean resistivity map follows the model section's colour settings)
    reverse_colorscale: bool = False
    mean_res: str = '0-5'


class Map(Panel):
    dataframe: None
    highlighted: int = None
    buffer: SiteBuffer = None
    lines = None
    drawing: bool = False  # click-drawing lines (assets/linedraw.js)
    res_panel = None  # panel whose settings.vmin/vmax set the mean-res colour range, so it matches that panel (model section)
    show_nodata = True      # grey markers for sites without enabled data (off in some report maps)
    show_boreholes = True
    grid_buffer_pixel = 4   # how far (in grid cells) the mean-res map reaches around the sites
    grid_pixel_scale = 1.0  # grid cell size as a fraction of the site spacing (the report uses finer cells)
    

    

    def __init__(self, data, **kwargs):
        settings = MapSettings(id='map', **kwargs)
        super().__init__(id='map', settings=settings)
        self.dataframe = data
        self.layer_order=['tif', 'meanres', 'buffer', 'sites', 'nodata', 'highlight', 'boreholes', 'lines']

    def boreholes_only_render(self, bh):
        """the map before any soundings are loaded: just the boreholes, fitted into view"""
        import boreholes
        sites = boreholes.borehole_sites(bh)
        lat, lon = sites['latitude'].astype(float), sites['longitude'].astype(float)
        center = dict(lat=float(lat.mean()), lon=float(lon.mean()))
        span = max(np.ptp(lat), np.ptp(lon) * np.cos(np.radians(center['lat'])), 1e-3)
        fig = go.Figure(boreholes.map_trace(bh, size=max(self.settings.markersize, 10)))
        fig.update_layout(map=dict(center=center, zoom=float(np.clip(np.log2(360. / span) - 1.5, 1, 16))),
                          map_style='white-bg', map_layers=[{'below': 'traces', 'sourcetype': 'raster',
                                                             'source': ['https://mt1.google.com/vt/lyrs=s&x={x}&y={y}&z={z}']}],
                          margin=dict(r=0, t=0, l=0, b=0), showlegend=False,
                          modebar=dict(remove=['zoomIn', 'zoomOut', 'lasso', 'toImage', 'plotly-logomark']), dragmode='pan')
        self._layers = ['boreholes']
        return fig

    def render(self):
        if self.dataframe is None:
            from __main__ import sesh
            bh = getattr(sesh, 'boreholes', None)
            if self.show_boreholes and bh is not None and len(bh):
                return self.boreholes_only_render(bh)
            return self.empty_render()
        df_plot = self.dataframe
        if 'site_id' in df_plot.columns:
            df_plot = df_plot[df_plot['site_id'] != -1]

        zoom = self.settings.view['map.zoom'] if self.settings.view is not None else self.settings.zoom
        center = self.settings.view['map.center'] if self.settings.view is not None else None

        if center is None and len(df_plot) > 0:
            center = dict(lat=df_plot['latitude'].mean(), lon=df_plot['longitude'].mean())
            # until the user pans/zooms, fit the survey into view (the default zoom hides small surveys and the mean-res grid)
            span = max(np.ptp(df_plot['latitude']), np.ptp(df_plot['longitude'])*np.cos(np.radians(center['lat'])), 1e-3)
            zoom = float(np.clip(np.log2(360./span) - 1.5, 1, 18))

        c_layers = []
        from __main__ import sesh
        show_mean_res = self.settings.plot_by == 'mean-res' and sesh.models is not None
        markersize = self.settings.meanres_markersize if show_mean_res else self.settings.markersize

        if self.settings.plot_by in self.dataframe.columns:

            fig = px.scatter_map(df_plot, lat="latitude", lon="longitude", zoom=zoom, center=center,
                                 color=self.settings.plot_by,
                                 color_continuous_scale='turbo_r' if self.settings.reverse_colorscale else 'turbo',
                                 custom_data='site_id'
                                 )
            fig.update_traces(marker=dict(size=markersize), name='sites')
            fig.update_layout(
                coloraxis_colorbar=dict(
                    orientation="h",
                    y=-0.01,
                    x=0.5,
                    xanchor="center",
                    yanchor="top",
                    len=0.75,
                    thickness = 10,
                    title=dict(
                text=axis_title(self.settings.plot_by)+' ▾',
                side="bottom"))
            )
            if self.settings.plot_by == 'date':   # 20251105, not 20.25105M
                fig.update_layout(coloraxis_colorbar_tickformat='d')
            c_layers.append('sites')
        else:
            fig = px.scatter_map(df_plot, lat="latitude", lon="longitude", custom_data='site_id',
                                 zoom=zoom, center=center, color_discrete_sequence=[self.settings.color])
            fig.update_traces(marker=dict(size=markersize), name='Sites')
            c_layers.append('sites')

        if self.buffer is not None:
            df_buffer = self.dataframe[self.dataframe["site_id"].isin(self.buffer.window())]
            buffer_trace = px.scatter_map(
                df_buffer,
                lat="latitude",
                lon="longitude",
                custom_data='site_id',
                zoom=zoom, center=center, 
            )
            c_layers.append('buffer')
            buffer_trace.update_traces(
                marker=dict(size=markersize*1.2, color=self.settings.buffer_color),
                name="Buffer window"
            )

            for trace in buffer_trace.data:
                fig.add_trace(trace)

        # sites with every gate disabled in Process: nothing left to invert, so they stand out in grey
        nodata = df_plot[df_plot['gates_used'] == 0] if 'gates_used' in df_plot.columns and self.show_nodata else df_plot.iloc[0:0]
        fig.add_trace(go.Scattermap(
            lat=nodata['latitude'], lon=nodata['longitude'], customdata=[[s] for s in nodata['site_id']],
            mode='markers', name='No enabled data', showlegend=self.settings.legend and len(nodata) > 0,
            marker=dict(size=markersize, color='#9e9e9e'),
            hovertemplate='site %{customdata[0]}: no enabled data<extra></extra>'))
        c_layers.append('nodata')

        fig.update_layout(map_style="white-bg",
            map_layers=[
                {
                    "below": 'traces',
                    "sourcetype": "raster",
                    "source": ['https://mt1.google.com/vt/lyrs=s&x={x}&y={y}&z={z}']
                }])
        # selected sites (one clicked, or several selected on the map or in the tTEM section)
        selected = self.buffer.selected if self.buffer is not None else [self.highlighted]
        highlighted_sites = df_plot[df_plot['site_id'].isin(selected)]
        # in the highlight colour: in the buffer colour (white) they were lost among the buffer window's markers
        fig.add_trace(go.Scattermap(
            lat=highlighted_sites['latitude'], lon=highlighted_sites['longitude'],
            customdata=[[s] for s in highlighted_sites['site_id']], mode='markers', name='Selected',
            showlegend=False, hovertemplate='site %{customdata[0]}<extra></extra>',
            marker=dict(size=max(markersize*1.2, 8), color=self.settings.highlight_color)
        ))
        c_layers.append('highlight')

        if self.show_boreholes and getattr(sesh, 'boreholes', None) is not None and len(sesh.boreholes):
            import boreholes
            fig.add_trace(boreholes.map_trace(sesh.boreholes, size=max(markersize, 10)))
            c_layers.append('boreholes')

        if self.lines is not None:
            fig2 = px.line_map(self.lines, lat='latitude', lon='longitude', line_group='line', color='line', zoom=zoom, center=center, color_discrete_sequence=line_colors)
            fig2.update_traces(mode='lines', line=dict(width=self.settings.line_width),
                               showlegend=self.settings.legend)
            fig2.for_each_trace(lambda t: t.update(hovertemplate=f'Line {t.name}<extra></extra>'))
            fig = go.Figure(data=fig.data+fig2.data, layout=fig.layout)
            for i in range(len(fig2.data)):
                c_layers.append(f'line_{i:02d}')

        # lines are click-drawn (assets/linedraw.js); 'drawline' may still be in settings saved with plotly's own line drawing
        fig.update_layout(margin={"r":0,"t":0,"l":0,"b":0},
                          modebar=dict(remove=['zoomIn', 'zoomOut', 'lasso', 'toImage', 'plotly-logomark']),
                          dragmode='pan' if self.settings.dragmode == 'drawline' else self.settings.dragmode)
        
        if show_mean_res:
            from model import colour_range, colour_ticks, colourbar_ticks, colour_title, section_values
            self.make_grid(sesh.models)
            kind, top, bot = parse_mean_res(self.settings.mean_res)
            interval = f'{top:g} to {bot:g} m elev.' if kind == 'elevation' else f'{top:g}-{bot:g} m depth'
            # blank below each site's DOI; same colours (range, conductivity, reversal) as the model section
            values = mean_res(sesh.models, kind, top, bot).reindex(self._grid_sites).to_numpy()
            colours = self.res_panel.settings if self.res_panel is not None else None
            quantity = getattr(colours, 'quantity', 'resistivity')
            zmin, zmax = colour_range(colours) if colours is not None else (0, 2)
            fig.add_trace(self.grid.graph_object(
                section_values(values, quantity), zmin=zmin, zmax=zmax, colorscale=RESISTIVITY_COLORSCALE, name='Mean Res',
                reversescale=bool(getattr(colours, 'reverse_colorscale', False)),
                colorbar_ticks=colourbar_ticks(colours, zmin, zmax) if colours is not None else colour_ticks(zmin, zmax),
                colorbar_title=f'mean {quantity} {interval}: {colour_title(colours) if colours is not None else ""} \u25be'))
        else:
            # plotly.js keeps a trace's map layers where they were first created, so the mean-res layer must exist
            # (empty) from the first render, otherwise switching to mean-res later draws it on top of the sites
            fig.add_trace(go.Choroplethmap(geojson={'type': 'FeatureCollection', 'features': []}, locations=[], z=[],
                                           showscale=False, showlegend=False, hoverinfo='skip', name='Mean Res'))
        c_layers.append('meanres')

        data_list = list(fig.data)
        reordered_data = []
        reordered_labels = []
        used_id = np.zeros(len(data_list), dtype=bool)
        
        for layer in self.layer_order:
            if layer in c_layers: 
                reordered_data.append(data_list[c_layers.index(layer)])
                used_id[c_layers.index(layer)] = True
                reordered_labels.append(layer)
        for i,add in zip(np.arange(len(data_list)), ~used_id):
            if add:
                reordered_data.append(data_list[i])
                if i<len(c_layers):
                    # layers not in layer_order (the drawn lines, 'line_00'...) go on top, in drawing order
                    reordered_labels.append(c_layers[i])

        fig.data = reordered_data
        self._layers = reordered_labels

        # empty trace moved client-side (Plotly.restyle) when hovering the section panels; kept last so curve numbers don't shift
        fig.add_trace(go.Scattermap(lat=[], lon=[], mode='markers', name='hover', hoverinfo='skip', showlegend=False,
                                    marker=dict(size=self.settings.markersize*2, color=self.settings.hover_color)))
        self._layers.append('hover')

        # line being click-drawn, filled client-side by assets/linedraw.js
        fig.add_trace(go.Scattermap(lat=[], lon=[], mode='lines+markers', name='draft', hoverinfo='skip', showlegend=False,
                                    line=dict(width=self.settings.line_width, color='black'), marker=dict(size=8, color='black')))
        self._layers.append('draft')

        # stable trace ids, so plotly matches map layers by role when traces come and go (lines deleted, highlight
        # shown/hidden); with the default index-based ids, maplibre was asked to remove layers that didn't exist
        seen = {}
        for trace, label in zip(fig.data, self._layers):
            key = f'line-{trace.name}' if label.startswith('line_') else label
            seen[key] = seen.get(key, -1) + 1
            trace.uid = key if seen[key] == 0 else f'{key}-{seen[key]}'

        # only the legend from the map settings: plotly's own (shown whenever there are several traces) is off
        fig.update_layout(showlegend=bool(self.settings.legend),
            legend=dict(x=0.01, y=0.99,
                xanchor="left",yanchor="top",
                bgcolor="rgba(255,255,255,0.5)",  # semi-transparent background
                bordercolor="black",borderwidth=1,
            )
        )

        # clicking the colour bar title picks what the sites are coloured by (assets/axismenu.js); without a colour bar, an annotation stands in
        plot_by = [o for o in self.settings.schema['properties']['plot_by']['enum']
                   if o == '' or o in self.dataframe.columns or (o == 'mean-res' and sesh.models is not None)]
        fig.update_layout(meta={'menus': {'colorbar': axis_menu(self.id+'_plot_by', plot_by, self.settings.plot_by, live=False)}})
        if self.settings.plot_by not in self.dataframe.columns and not (self.settings.plot_by == 'mean-res' and sesh.models is not None):
            fig.add_annotation(name='menu:colorbar', text='colour by ▾', x=0.5, y=0.01, xref='paper', yref='paper', yanchor='bottom',
                               showarrow=False, bgcolor='rgba(255,255,255,0.8)')
        return fig
    
        
    def initialize(self):
        return html.Div(
            [
                html.Div(
                    [
                        html.Div(  
                            dcc.Graph(
                                figure=self.render(),
                                id=self.id,
                                mathjax=True,
                                responsive=True,
                                style={
                                    'height': '100%',
                                    'width': '100%'
                                }
                            ),
                            style={
                                'flex': '1',
                                'minHeight': 0,
                                'boxSizing': 'border-box',
                                'marginBottom': '50px'
                            }
                        ),

                        dbc.Button(
                            "Draw line [L]",
                            id=self.id+'_drawline',
                            color='primary',
                            outline=True,
                            active=self.drawing,
                            style={
                                'position': 'absolute',
                                'bottom': '10px',
                                'left': '10px',
                            }
                        ),
                        dbc.Tooltip("Click to add nodes, double-click to finish a line. Backspace removes the last node, Esc drops the line in progress.",
                                    target=self.id+'_drawline', placement='top'),
                        dcc.Store(id=self.id+'_line_draw'),
                        dbc.DropdownMenu(
                            self.delete_line_items(),
                            id=self.id+'_delete_line',
                            label="Delete line",
                            color='danger',
                            direction='up',
                            size='sm',
                            style={
                                'position': 'absolute',
                                'bottom': '12px',
                                'left': '140px',
                            }
                        ),

                        dbc.Select(
                            options=self.settings.schema['properties']['plot_by']['enum'],
                            id=self.id+'_plot_by',
                            value=self.settings.plot_by,
                            # kept as the state behind the colour bar title menu (assets/axismenu.js)
                            style={
                                'display': 'none',
                                'position': 'absolute',
                                'bottom': '10px',
                                'left': '50%',
                                'transform': 'translateX(-50%)',
                                'width': '150px'
                            }
                        ),

                        dbc.Select(
                            options=self.mean_res_options(self.res_panel.settings.y_axis if self.res_panel is not None else 'depth'),
                            id=self.id+'_mean_res',
                            value='0-5',
                            disabled=self.settings.plot_by != 'mean-res',
                            style={
                                'position': 'absolute',
                                'bottom': '10px',
                                'left': '75%',
                                'transform': 'translateX(-50%)',
                                'width': '150px'
                            }                            
                        )
                    ],
                    style={
                        'flex': '1',
                        'minHeight': 0,
                        'position': 'relative',
                        'display': 'flex'
                    }
                ),
                gear_maker(self.id)
            ],
            style={
                'display': 'flex',
                'flexDirection': 'column',
                'height': '100%',
                'minHeight': 0
            }
        )

    def delete_line_items(self):
        # one entry per line, with a swatch in the line's map colour (px.line_map assigns line_colors in order)
        if self.lines is None or len(self.lines) == 0:
            return [dbc.DropdownMenuItem("No lines", disabled=True)]
        items = [dbc.DropdownMenuItem([html.Span(style={'display': 'inline-block', 'width': '12px', 'height': '4px', 'marginRight': '8px',
                                                         'verticalAlign': 'middle', 'backgroundColor': line_colors[i % len(line_colors)]}),
                                       f'Line {line_id:0.0f}'],
                                      id={'type': self.id+'_delete_line_item', 'line': int(line_id)})
                 for i, line_id in enumerate(self.lines['line'].unique())]
        return items + [dbc.DropdownMenuItem(divider=True),
                        dbc.DropdownMenuItem("All lines", id={'type': self.id+'_delete_line_item', 'line': -1})]

    def mean_res_options(self, y_axis):
        """mean-res intervals for the dropdown: depth intervals, or (y_axis 'elevation') elevation slices covering the models"""
        from __main__ import sesh
        models = sesh.models
        if y_axis != 'elevation' or models is None or 'elevation' not in models.columns:
            options = [{'label': f'{i} m', 'value': i} for i in DEPTH_INTERVALS]
        else:
            surface = models.groupby('site_id')['elevation'].first()
            top = surface.max()
            deepest = (surface - models.groupby('site_id')['bottom_depth'].max()).min()
            # about 25 slices, in round steps
            step = min([1, 2, 5, 10, 20, 25, 50, 100, 200, 500], key=lambda st: abs((top - deepest) / 25 - st))
            edges = np.arange(np.ceil(top / step) * step, np.floor(deepest / step) * step - step / 2, -step)
            options = [{'label': f'{a:g} to {b:g} m', 'value': f'elev {a:g} {b:g}'} for a, b in zip(edges[:-1], edges[1:])]
        if models is None:
            return options
        # only intervals with a value above the DOI at some site: the others would be an empty map
        available = [o for o in options if mean_res(models, *parse_mean_res(o['value'])).notna().any()]
        return available or options

    def convert_mean_res(self, value, options):
        """the option nearest to interval `value`; switching between depth and elevation goes via the median ground elevation"""
        from __main__ import sesh
        values = [o['value'] for o in options]
        if value in values:
            return value
        kind, top, bot = parse_mean_res(value)
        centre = (top + bot) / 2
        if kind != parse_mean_res(values[0])[0] and sesh.models is not None and 'elevation' in sesh.models.columns:
            centre = sesh.models.groupby('site_id')['elevation'].first().median() - centre
        return min(values, key=lambda v: abs(sum(parse_mean_res(v)[1:]) / 2 - centre))

    def make_grid(self, models):
        # grid points are the model sites in sorted site_id order (self._grid_sites), as mean_res returns them
        site_ids = np.sort(models['site_id'].unique())
        src = models if {'latitude', 'longitude'} <= set(models.columns) else self.dataframe
        locs = src.groupby('site_id')[['latitude', 'longitude']].first().reindex(site_ids).values
        if (getattr(self, 'grid', None) is not None and np.array_equal(getattr(self, '_grid_locs', None), locs)
                and self.grid.buffer_pixel == self.grid_buffer_pixel
                and getattr(self, '_grid_scale', None) == self.grid_pixel_scale):
            return
        self.grid = Grid(locs[:, 0], locs[:, 1], buffer_pixel=self.grid_buffer_pixel, pixel_scale=self.grid_pixel_scale)
        self._grid_locs = locs
        self._grid_sites = site_ids
        self._grid_scale = self.grid_pixel_scale

    def add_callbacks(self, app):
        super().add_callbacks(app)


        @app.callback(
            self.output, Output(self.id+'_mean_res', 'disabled', allow_duplicate=True),
            Input(self.id+'_plot_by', 'value'),
            prevent_initial_call=True
        )
        def update_plotby(value):
            if value not in self.dataframe.columns and value != 'mean-res':
                raise PreventUpdate
            self.settings.plot_by = value
            disabled = value != 'mean-res'
            return self.render(), disabled
        
        @app.callback(
            Output(self.id+'_mean_res', 'options'),
            Output(self.id+'_mean_res', 'value'),
            Input({'type': 'settings-model_section', 'key': 'y_axis'}, 'value'),
            Input(self.id, 'figure'),
            State(self.id+'_mean_res', 'options'),
            State(self.id+'_mean_res', 'value'),
            prevent_initial_call=True
        )
        def update_mean_res_options(y_axis, _, options, value):
            # depth intervals or elevation slices, following the model section's y-axis; the map figure input catches a
            # newly loaded session (other models, other elevations)
            new_options = self.mean_res_options(y_axis)
            new_value = self.convert_mean_res(value, new_options)
            if new_options == options and new_value == value:
                raise PreventUpdate
            return new_options, new_value if new_value != value else no_update

        @app.callback(
            self.output,
            Input(self.id+'_mean_res', 'value'),
            prevent_initial_call=True
        )
        def update_mean_res(value):
            self.settings.mean_res = value
            return self.render()

        @app.callback(
            self.output,
            Input(self.id, 'relayoutData'),
            prevent_initial_call=True
        )
        def update_view(relayout_data):
            if 'map.center' in relayout_data:
                self.settings.view = relayout_data
            elif 'dragmode' in relayout_data:
                self.settings.dragmode = relayout_data['dragmode']
            else:
                raise PreventUpdate
            return self.render()

        app.clientside_callback(
            ClientsideFunction('anemone', 'toggleLineDraw'),
            Output(self.id+'_line_draw', 'data', allow_duplicate=True),
            Input(self.id+'_drawline', 'n_clicks'),
            prevent_initial_call=True
        )

        @app.callback(
            self.output,
            Output(self.id+'_drawline', 'active'),
            Output('model_section_axis', 'options', allow_duplicate=True),
            Output({'type': f'settings-model_section', 'key': 'x_axis'}, 'options', allow_duplicate=True),
            Input(self.id+'_line_draw', 'data'),
            State('model_section_axis', 'options'),
            prevent_initial_call=True
        )
        def draw_line(event, options):
            # events from assets/linedraw.js: 'start'/'stop' toggle click-drawing, 'line' and 'stop' carry the nodes ([lon, lat]) of a finished line
            from __main__ import sesh
            if not event:
                raise PreventUpdate
            if event['action'] == 'start' and not self.drawing:
                self.drawing = True
                self._dragmode_before_drawing = self.settings.dragmode
                self.settings.dragmode = 'pan'

            nodes = event.get('nodes', [])
            if len(nodes) >= 2:
                line_id = 1 if self.lines is None or len(self.lines) == 0 else int(self.lines['line'].max()) + 1
                new_line = DataFrame({'latitude': [n[1] for n in nodes], 'longitude': [n[0] for n in nodes], 'line': line_id,
                                      'node': np.arange(len(nodes)), 'length': -1., 'total_length': -1., 'radius': 100.})
                self.lines = new_line if self.lines is None else concat([self.lines, new_line], ignore_index=True)
                sesh.lines = self.lines.copy()
                sesh.update_site_table()

            if event['action'] == 'stop' and self.drawing:
                self.drawing = False
                self.settings.dragmode = self._dragmode_before_drawing

            options = options or []
            if sesh.lines is not None:
                line_options = [f'line {line_id:0.0f}' for line_id in sesh.lines['line'].unique()]
                options = line_options + [option for option in options if not option.startswith('line')]
            return self.render(), self.drawing, options, options

        @app.callback(
            Output(self.id+'_delete_line', 'children'),
            Input(self.id, 'figure'),
        )
        def update_delete_line_menu(_):
            return self.delete_line_items()

        @app.callback(
            self.output,
            Output('model_section_axis', 'options', allow_duplicate=True),
            Output({'type': f'settings-model_section', 'key': 'x_axis'}, 'options', allow_duplicate=True),
            Output('model_section_axis', 'value', allow_duplicate=True),
            Input({'type': self.id+'_delete_line_item', 'line': ALL}, 'n_clicks'),
            State('model_section_axis', 'options'),
            State('model_section_axis', 'value'),
            prevent_initial_call=True
        )
        def delete_line(n_clicks, options, x_axis):
            # the menu items are re-created with each map render, which fires this with n_clicks None
            from __main__ import sesh
            if not ctx.triggered_id or not any(n_clicks) or self.lines is None:
                raise PreventUpdate
            line_id = ctx.triggered_id['line']
            self.lines = self.lines[self.lines['line'] != line_id] if line_id != -1 else self.lines.iloc[0:0]
            if len(self.lines) == 0:
                self.lines = None   # update_site_table removes the per-line columns
            sesh.lines = None if self.lines is None else self.lines.copy()
            sesh.update_site_table()

            options = [option for option in (options or []) if not option.startswith('line')]
            if sesh.lines is not None:
                options = [f'line {i:0.0f}' for i in sesh.lines['line'].unique()] + options
            # the sections can't stay on a deleted line
            if x_axis and x_axis.startswith('line') and int(float(x_axis.split(' ')[-1])) not in (sesh.lines['line'].unique() if sesh.lines is not None else []):
                x_axis = 'site_id'
            else:
                x_axis = no_update
            return self.render(), options, options, x_axis

        @app.callback(
            Output('model_section_axis', 'value', allow_duplicate=True),
            Input(self.id, 'clickData'),
            prevent_initial_call=True
        )
        def update_highlight(click_data):
            result = no_update
            if self.lines is None:
                return result

            if 'points' in click_data and len(click_data['points'])==1:
                curve_number = click_data['points'][0]['curveNumber']
                if self._layers[curve_number].startswith('line_'):
                    all_dist = cdist(click_data['points'][0]['lat'], click_data['points'][0]['lon'], self.lines['latitude'].values, self.lines['longitude'].values)
                    line_id = self.lines['line'].values[np.argmin(all_dist)]
                    x_axis = 'line '+f'{line_id:0.0f}'
                    result = x_axis
            return result
        

def mean_res(model_df, kind, top, bot, clip_doi=True):
    """
    Thickness-weighted mean resistivity of each site's model in a depth interval (kind 'depth': top/bot in m below
    ground) or elevation slice (kind 'elevation': top/bot elevations), computed per site from its own layer
    boundaries (sites of other instruments have other layers). With clip_doi only the part of the model above the
    site's DOI counts, so an interval starting below the DOI is NaN (blank on the map) and one straddling it uses
    the resolved part only. NaN too where the interval is above ground or below the model.
    Returns a Series indexed by site_id (sorted).
    """
    if kind == 'elevation':
        surface = model_df['elevation'].to_numpy(float)
        z1, z2 = np.clip(surface - top, 0, None), np.clip(surface - bot, 0, None)
    else:
        z1, z2 = float(top), float(bot)
    layer_bottom = model_df['bottom_depth'].to_numpy(float)
    if clip_doi and 'doi' in model_df.columns:
        doi = model_df['doi'].to_numpy(float)
        layer_bottom = np.where(np.isfinite(doi), np.minimum(layer_bottom, doi), layer_bottom)
    overlap = np.clip(np.minimum(layer_bottom, z2) - np.maximum(model_df['top_depth'].to_numpy(float), z1), 0, None)
    sums = pd.DataFrame({'site_id': model_df['site_id'].to_numpy(), 'overlap': overlap,
                         'weighted': overlap * model_df['resistivity'].to_numpy(float)}).groupby('site_id').sum()
    with np.errstate(invalid='ignore', divide='ignore'):
        return (sums['weighted'] / sums['overlap'].replace(0, np.nan)).sort_index()
