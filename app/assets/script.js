if (window._keyTracker === undefined) {
    window._keyTracker = { alt: false, ctrl: false };
    window.addEventListener('keydown', (e) => { 
        if (e.key === 'Alt') window._keyTracker.alt = true; 
        if (e.key === 'Control') window._keyTracker.ctrl = true;
    });
    window.addEventListener('keyup', (e) => {
        if (e.key === 'Alt') window._keyTracker.alt = false;
        if (e.key === 'Control') window._keyTracker.ctrl = false;
    });
    // the mouse event itself knows which keys are down (a key released outside the window never sends its keyup)
    window.addEventListener('mousedown', (e) => {
        window._keyTracker.alt = e.altKey;
        window._keyTracker.ctrl = e.ctrlKey || e.metaKey;
    }, true);
    window.addEventListener('blur', () => { window._keyTracker.alt = window._keyTracker.ctrl = false; });
    // Alt on its own would move the focus to the browser's menu bar
    window.addEventListener('keyup', (e) => { if (e.key === 'Alt') e.preventDefault(); });
}



// Open dialogue window before leaving the page
window.addEventListener('beforeunload', function (e) {
    e.preventDefault();
    e.returnValue = true;
});

// Tell the server this page is open, and when it closes: it stops once no page is left (lifecycle.py). A reload
// says goodbye and checks in again right away, so it does not stop the server.
if (window._anemoneHeartbeat === undefined) {
    const beat = () => fetch('/heartbeat', { method: 'POST', keepalive: true }).catch(() => {});
    beat();
    window._anemoneHeartbeat = setInterval(beat, 5000);
    window.addEventListener('pagehide', () => { navigator.sendBeacon('/bye'); });
    window.addEventListener('pageshow', (e) => { if (e.persisted) beat(); });
}