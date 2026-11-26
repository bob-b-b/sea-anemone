"""
Boreholes: reading .bor files, and drawing borehole logs on the map, the model section, the 3D view and next to
the nearest TEM models.

A .bor file holds one block per borehole:

    BoreholeNo=B1
    XUTM=531000.0
    YUTM=6299000.0
    Elevation=25.3
    UTMZone=32            (optionally 32N / 32S, or Hemisphere=S on its own line)
    Datum=WGS84
    Top  Bottom  LayerDescription  RockType
    0    2.5     "Topsoil"         Unspecified
    2.5  10      "Clay"            Cl
    ...

All boreholes are kept in one flat table (one row per layer), which is what the session saves:
    bh_id, x, y, elevation, utm_zone, hemisphere, latitude, longitude, top, bottom, description, rock_type
"""
import re
import numpy as np
import pandas as pd
import plotly.graph_objects as go

COLUMNS = ['bh_id', 'x', 'y', 'elevation', 'utm_zone', 'hemisphere', 'latitude', 'longitude',
           'top', 'bottom', 'description', 'rock_type']


def read_bor(text):
    """table of all borehole layers in the text of a .bor file (see the module docstring); raises ValueError when
    nothing could be read"""
    import utm
    rows, problems, seen = [], [], {}
    for i, block in enumerate(b.strip() for b in re.split(r'(?=BoreholeNo\s*=)', text) if 'BoreholeNo' in b):
        def field(name):
            m = re.search(rf'^\s*{name}\s*=\s*(.*?)\s*$', block, flags=re.M | re.I)
            return m.group(1).strip() if m else None
        try:
            bh_id = field('BoreholeNo')
            # the same name twice (two boreholes): the later ones get ' (2)', ' (3)'... so neither is lost
            seen[bh_id] = seen.get(bh_id, 0) + 1
            if seen[bh_id] > 1:
                bh_id = f'{bh_id} ({seen[bh_id]})'
            x, y, elevation = float(field('XUTM')), float(field('YUTM')), float(field('Elevation') or 0)
            zone_text = (field('UTMZone') or '').upper()
            zone = int(re.match(r'\d+', zone_text).group()) if re.match(r'\d+', zone_text) else None
            hemisphere = (field('Hemisphere') or ('S' if zone_text.endswith('S') else 'N')).upper()[:1]
            if zone is None:
                raise ValueError('no UTMZone')
            lat, lon = utm.to_latlon(x, y, zone, northern=(hemisphere != 'S'), strict=False)
            header = re.search(r'^\s*Top\b.*$', block, flags=re.M | re.I)
            if header is None:
                raise ValueError('no layer table (a line starting with "Top")')
            for line in block[header.end():].strip().splitlines():
                parts = re.findall(r'"[^"]*"|\S+', line)
                if len(parts) < 2:
                    continue
                try:
                    top, bottom = float(parts[0]), float(parts[1])
                except ValueError:
                    continue
                description = parts[2].strip('"').strip() if len(parts) > 2 else ''
                rock_type = parts[3].strip('"').strip() if len(parts) > 3 else ''
                rows.append([bh_id, x, y, elevation, zone, hemisphere, lat, lon, top, bottom,
                             description or 'Unspecified', rock_type if rock_type not in ('', 'Nan', 'nan') else 'Unspecified'])
        except Exception as e:
            problems.append(f'borehole {i + 1}: {e}')
    if not rows:
        raise ValueError('no boreholes found' + (f' ({"; ".join(problems)})' if problems else ''))
    if problems:
        print('boreholes skipped:', problems)
    return pd.DataFrame(rows, columns=COLUMNS)


def _distance_km(lat1, lon1, lat2, lon2):
    """great-circle distances [km] between each point 1 and each point 2 (len1, len2)"""
    p1, p2 = np.radians(np.c_[lat1, lon1]), np.radians(np.c_[lat2, lon2])
    dlat = p1[:, None, 0] - p2[None, :, 0]
    dlon = p1[:, None, 1] - p2[None, :, 1]
    a = np.sin(dlat / 2) ** 2 + np.cos(p1[:, None, 0]) * np.cos(p2[None, :, 0]) * np.sin(dlon / 2) ** 2
    return 6371. * 2 * np.arcsin(np.sqrt(np.clip(a, 0, 1)))


def location_check(boreholes, site_lat=None, site_lon=None, far_km=30.):
    """
    Where the boreholes are, as a sentence for the user, and a warning when most of them are far (> far_km) from the
    soundings, with the UTM zone that would put them among the soundings if there is one: a wrong UTMZone in the
    .bor file moves boreholes by hundreds of km (6° of longitude per zone).
    """
    import utm
    sites = borehole_sites(boreholes)
    lat, lon = sites['latitude'].astype(float).values, sites['longitude'].astype(float).values
    text = f'They are around {lat.mean():.3f}°N, {lon.mean():.3f}°E (UTM zone {int(boreholes["utm_zone"].iloc[0])}).'
    if site_lat is None or len(site_lat) == 0:
        return text, False
    site_lat, site_lon = np.asarray(site_lat, float), np.asarray(site_lon, float)
    nearest = _distance_km(lat, lon, site_lat, site_lon).min(axis=1)
    if np.median(nearest) <= far_km:
        return text, False
    warning = f'{text} Most of them are more than {far_km:g} km from the soundings (median {np.median(nearest):.0f} km).'
    first = boreholes.drop_duplicates('bh_id')
    zone0 = int(first['utm_zone'].iloc[0])
    for zone in sorted(range(max(1, zone0 - 6), min(60, zone0 + 6) + 1), key=lambda z: abs(z - zone0)):
        if zone == zone0:
            continue
        try:
            la, lo = utm.to_latlon(first['x'].values, first['y'].values, zone, northern=(first['hemisphere'].iloc[0] != 'S'), strict=False)
        except Exception:
            continue
        if np.median(_distance_km(la, lo, site_lat, site_lon).min(axis=1)) <= far_km:
            warning += f' With UTMZone={zone} they would lie among the soundings: check the UTMZone in the .bor file.'
            break
    return warning, True


def rock_colors(boreholes):
    """one colour per layer description, the same every time for the same set of descriptions"""
    import plotly.colors as pc
    names = sorted(boreholes['description'].astype(str).unique()) if boreholes is not None else []
    palette = pc.qualitative.Set3 + pc.qualitative.Pastel1 + pc.qualitative.Set2 + pc.qualitative.Dark2
    return {name: palette[i % len(palette)] for i, name in enumerate(names)}


def borehole_sites(boreholes):
    """one row per borehole: bh_id, x, y, elevation, latitude, longitude, depth"""
    sites = boreholes.groupby('bh_id', sort=False).agg(
        x=('x', 'first'), y=('y', 'first'), elevation=('elevation', 'first'), latitude=('latitude', 'first'),
        longitude=('longitude', 'first'), depth=('bottom', 'max'))
    return sites.reset_index()


def log_hover(layers):
    return '<br>'.join(f'{t:g}-{b:g} m: {d}' for t, b, d in zip(layers['top'], layers['bottom'], layers['description']))


def map_trace(boreholes, size=12):
    """borehole markers (with their names) for the map"""
    sites = borehole_sites(boreholes)
    hover = [f"<b>Borehole {bh}</b><br>{log_hover(boreholes[boreholes['bh_id'] == bh])}<extra></extra>" for bh in sites['bh_id']]
    return go.Scattermap(
        lat=sites['latitude'], lon=sites['longitude'], mode='markers+text', text=sites['bh_id'].astype(str),
        textposition='top right', textfont=dict(color='white', size=12), name='Boreholes',
        customdata=[[f'BH:{bh}'] for bh in sites['bh_id']], hovertemplate=hover,
        marker=dict(size=size, color='#ff8c00'))


def nearest_sites(models, bh, radius, n=3):
    """up to n model sites within radius [m] of borehole bh (a borehole_sites row), nearest first: (site_id, distance)"""
    if models is None or models.empty or not {'latitude', 'longitude'} <= set(models.columns):
        return []
    import utm
    sites = models.groupby('site_id')[['latitude', 'longitude']].first().dropna()
    x, y, _, _ = utm.from_latlon(sites['latitude'].values, sites['longitude'].values,
                                 force_zone_number=int(utm.from_latlon(bh['latitude'], bh['longitude'])[2]))
    bx, by, _, _ = utm.from_latlon(bh['latitude'], bh['longitude'])
    dist = pd.Series(np.hypot(x - bx, y - by), index=sites.index).sort_values()
    return [(site, d) for site, d in dist[dist <= radius].head(n).items()]


def section_traces(boreholes, colors, positions, width, y_axis):
    """
    Boxes of the borehole layers in a model section. positions: {bh_id: x position in the section}; width: box width
    in x units; y_axis 'depth' or 'elevation'. Every box carries customdata 'BH:<id>', so a click on it can be told
    apart from a click on the model.
    """
    traces, labels = [], []
    for bh_id, x in positions.items():
        layers = boreholes[boreholes['bh_id'] == bh_id]
        surface = layers['elevation'].iloc[0]
        for _, layer in layers.iterrows():
            y0, y1 = (layer['top'], layer['bottom']) if y_axis == 'depth' else (surface - layer['top'], surface - layer['bottom'])
            color = colors.get(layer['description'], 'lightgrey')
            # the box itself is only drawn (as in the earlier version): a hover on a fill comes without a position
            # or customdata, and its label takes the black outline's colour
            traces.append(go.Scatter(
                x=[x - width / 2, x + width / 2, x + width / 2, x - width / 2, x - width / 2],
                y=[y0, y0, y1, y1, y0], mode='lines', fill='toself', fillcolor=color,
                line=dict(color='black', width=0.8), showlegend=False, name=f'BH {bh_id}', hoverinfo='skip'))
            # hover and click: an invisible marker in the middle of the layer
            traces.append(go.Scatter(
                x=[x], y=[(y0 + y1) / 2], mode='markers', marker=dict(size=26, color='rgba(0,0,0,0)'),
                showlegend=False, name=str(layer['description']), customdata=[f'BH:{bh_id}'],
                hoverlabel=dict(bgcolor='white', bordercolor=color, font=dict(color='black')),
                hovertemplate=(f"<b>BH: {bh_id}</b><br>{layer['description']}<br>"
                               f"Depth: {layer['top']:g}-{layer['bottom']:g} m<extra></extra>")))
        labels.append(dict(x=x, y=0 if y_axis == 'depth' else surface, text=f'<b>{bh_id}</b>', showarrow=False,
                           yshift=10, yanchor='bottom', font=dict(size=10), bgcolor='rgba(255,255,255,0.8)'))
    return traces, labels


def comparison_figure(boreholes, colors, bh_id, models, radius, colour_settings=None):
    """the borehole log next to the resistivity models of the nearest TEM sites (within radius), on one elevation
    axis, with each model's DOI"""
    from plotly.subplots import make_subplots
    sites = borehole_sites(boreholes).set_index('bh_id')
    bh = sites.loc[bh_id]
    layers = boreholes[boreholes['bh_id'] == bh_id]
    near = nearest_sites(models, bh, radius)
    fig = make_subplots(rows=1, cols=2, shared_yaxes=True, column_widths=[0.3, 0.7], horizontal_spacing=0.03,
                        subplot_titles=(f'Borehole {bh_id}', 'Nearest TEM models' if near else f'No TEM model within {radius:g} m'))
    for _, layer in layers.iterrows():
        y0, y1 = bh['elevation'] - layer['top'], bh['elevation'] - layer['bottom']
        fig.add_trace(go.Scatter(x=[0, 1, 1, 0, 0], y=[y0, y0, y1, y1, y0], mode='lines', fill='toself',
                                 fillcolor=colors.get(layer['description'], 'lightgrey'), line=dict(color='black', width=1),
                                 name=layer['description'], legendgroup=layer['description'], showlegend=False,
                                 hovertemplate=f"{layer['top']:g}-{layer['bottom']:g} m: {layer['description']}<extra></extra>"), row=1, col=1)
        fig.add_annotation(x=0.5, y=(y0 + y1) / 2, text=layer['description'], showarrow=False, font=dict(size=10),
                           xref='x1', yref='y1')
    line_colors = ['#d62728', '#1f77b4', '#2ca02c']
    deepest = bh['elevation'] - bh['depth']
    for (site_id, dist), color in zip(near, line_colors):
        m = models[models['site_id'] == site_id].sort_values('top_depth')
        surface = m['elevation'].iloc[0]
        rho = np.r_[m['resistivity'].values, m['resistivity'].values[-1]]
        z = surface - np.r_[m['top_depth'].values, m['bottom_depth'].values[-1]]
        fig.add_trace(go.Scatter(x=rho, y=z, mode='lines', line_shape='vh', line=dict(color=color, width=2),
                                 name=f'site {site_id} ({dist:.0f} m away)'), row=1, col=2)
        doi = m['doi'].iloc[0] if 'doi' in m.columns else np.nan
        if np.isfinite(doi):
            fig.add_trace(go.Scatter(x=[0.1, 1e5], y=[surface - doi] * 2, mode='lines', showlegend=False,
                                     line=dict(color=color, dash='dash', width=1), hovertemplate=f'DOI site {site_id}<extra></extra>'),
                          row=1, col=2)
            deepest = min(deepest, surface - doi)
    lo = np.log10(getattr(colour_settings, 'vmin', 1)) - 0.3 if colour_settings is not None else 0
    hi = np.log10(getattr(colour_settings, 'vmax', 1000)) + 0.3 if colour_settings is not None else 3
    fig.update_xaxes(visible=False, range=[0, 1], row=1, col=1)
    fig.update_xaxes(type='log', range=[lo, hi], title_text='Resistivity [Ω·m]', row=1, col=2, exponentformat='power')
    top = max(bh['elevation'], *(models.loc[models['site_id'] == s, 'elevation'].iloc[0] for s, _ in near)) if near else bh['elevation']
    fig.update_yaxes(title_text='Elevation [m]', range=[deepest - 5, top + 5], row=1, col=1)
    fig.update_layout(margin=dict(l=70, r=20, t=40, b=50), legend=dict(x=1, y=0, xanchor='right', yanchor='bottom',
                      bgcolor='rgba(255,255,255,0.8)'), hovermode='closest')
    return fig, near
