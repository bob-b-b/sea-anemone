// Map extras that plotly has no option for, done on the MapLibre map plotly creates (gd._fullLayout.map._subplot.map):
//  - north-up, flat map: rotating / tilting (right-click drag, ctrl+drag, two-finger rotate, keyboard) is turned off,
//    and the right-click menu does nothing. Lines are drawn assuming an unrotated map.
//  - a scale bar in the lower right corner, updated while panning and zooming.
// Plotly can rebuild the MapLibre map when the figure is replaced, so this is re-applied after every plot.
(function () {
    if (window.anemoneMapTools !== undefined) return;
    window.anemoneMapTools = true;

    function haversine(a, b) {
        const R = 6371008.8, rad = Math.PI / 180;
        const dlat = (b.lat - a.lat) * rad, dlon = (b.lng - a.lng) * rad;
        const h = Math.sin(dlat / 2) ** 2 + Math.cos(a.lat * rad) * Math.cos(b.lat * rad) * Math.sin(dlon / 2) ** 2;
        return 2 * R * Math.asin(Math.sqrt(h));
    }

    // longest round distance (1, 2, 5 x 10^n m) that fits in maxPx pixels
    function niceLength(metres) {
        const p = Math.pow(10, Math.floor(Math.log10(metres)));
        const f = metres / p;
        return (f >= 5 ? 5 : f >= 2 ? 2 : 1) * p;
    }

    function updateScale(map, bar) {
        const canvas = map.getCanvas();
        const h = canvas.clientHeight, maxPx = 120;
        const y = h - 20;
        const a = map.unproject([10, y]), b = map.unproject([10 + maxPx, y]);
        const full = haversine(a, b);
        if (!isFinite(full) || full <= 0) { bar.style.display = 'none'; return; }
        const len = niceLength(full);
        bar.style.display = '';
        bar.style.width = Math.round(maxPx * len / full) + 'px';
        bar.textContent = len >= 1000 ? (len / 1000) + ' km' : len + ' m';
    }

    function setup(gd) {
        const sub = gd && gd._fullLayout && gd._fullLayout.map && gd._fullLayout.map._subplot;
        const map = sub && sub.map;
        if (!map || map._anemoneTools) return;
        map._anemoneTools = true;

        if (map.dragRotate) map.dragRotate.disable();
        if (map.touchZoomRotate) map.touchZoomRotate.disableRotation();
        if (map.touchPitch) map.touchPitch.disable();
        if (map.keyboard && map.keyboard.disableRotation) map.keyboard.disableRotation();
        if (map.getBearing() !== 0 || map.getPitch() !== 0) map.jumpTo({ bearing: 0, pitch: 0 });
        map.getCanvasContainer().addEventListener('contextmenu', e => e.preventDefault());

        const bar = document.createElement('div');
        bar.className = 'anemone-scale-bar';
        map.getContainer().appendChild(bar);
        const update = () => updateScale(map, bar);
        map.on('move', update);
        map.on('resize', update);
        update();
    }

    function attach() {
        const gd = document.querySelector('#map .js-plotly-plot');
        if (!gd) return;
        setup(gd);
        if (!gd._anemoneToolsHook && typeof gd.on === 'function') {
            gd._anemoneToolsHook = true;
            gd.on('plotly_afterplot', () => setup(gd));
        }
    }

    setInterval(attach, 1000);
})();
