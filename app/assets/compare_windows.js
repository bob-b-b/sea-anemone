// Floating sounding / comparison windows (compare_windows.py): dragged by their title bar, resized by their
// bottom-right corner (CSS resize; the plots inside follow). Where a window was dragged to, and the size it was given,
// are remembered by its id, so the comparison window stays as it was when it is redrawn with a new sounding.
(function () {
    if (window.anemoneCompareWindows !== undefined) return;
    const positions = window.anemoneCompareWindows = {};
    let drag = null;

    document.addEventListener('mousedown', e => {
        const header = e.target.closest && e.target.closest('.compare-window .window-header');
        if (!header || e.target.closest('button')) return;
        const win = header.parentElement;
        drag = { win: win, dx: e.clientX - win.offsetLeft, dy: e.clientY - win.offsetTop };
        // the one being moved comes to the front
        document.querySelectorAll('.compare-window').forEach(w => { w.style.zIndex = 3000; });
        win.style.zIndex = 3001;
        e.preventDefault();
    }, true);

    document.addEventListener('mousemove', e => {
        if (!drag) return;
        const left = Math.max(0, Math.min(window.innerWidth - 80, e.clientX - drag.dx));
        const top = Math.max(0, Math.min(window.innerHeight - 40, e.clientY - drag.dy));
        drag.win.style.left = left + 'px';
        drag.win.style.top = top + 'px';
        positions[drag.win.id] = [left, top];
    }, true);

    document.addEventListener('mouseup', () => { drag = null; }, true);

    // sizes the user gave a window (by its bottom-right corner), so a redrawn comparison window keeps them
    const sizes = {};
    let resizing = null;
    document.addEventListener('mousedown', e => {
        const win = e.target.closest && e.target.closest('.compare-window');
        if (!win) return;
        const r = win.getBoundingClientRect();
        // the browser's resize grip: the bottom-right corner
        if (e.clientX > r.right - 18 && e.clientY > r.bottom - 18) resizing = win;
    }, true);
    document.addEventListener('mouseup', () => {
        if (resizing) sizes[resizing.id] = [resizing.offsetWidth, resizing.offsetHeight];
        resizing = null;
    }, true);

    // put redrawn windows back where they were dragged to, at the size they were given
    const restore = () => {
        document.querySelectorAll('.compare-window').forEach(w => {
            const p = positions[w.id];
            if (p && (w.style.left !== p[0] + 'px' || w.style.top !== p[1] + 'px')) {
                w.style.left = p[0] + 'px';
                w.style.top = p[1] + 'px';
            }
            const s = sizes[w.id];
            if (s && (w.offsetWidth !== s[0] || w.offsetHeight !== s[1])) {
                w.style.width = s[0] + 'px';
                w.style.height = s[1] + 'px';
            }
        });
    };
    new MutationObserver(restore).observe(document.body, { childList: true, subtree: true });
})();
