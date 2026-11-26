"""
Stop the app when its browser window is closed.

The page (assets/script.js) posts /heartbeat every few seconds and /bye when it is closed or reloaded. The server
stops a few seconds after a /bye unless a page checks in again (a reload does, another open tab does), or when it
has heard nothing for a long time (the browser was killed; background tabs are throttled to about one timer a
minute, so this is minutes, not seconds). Nothing is saved on the way out: the page asks before it is closed.
Set ANEMONE_KEEP_RUNNING=1 to keep the server running without a browser.
"""
import os
import threading
import time

GRACE = 8          # s after a /bye without a new heartbeat
SILENCE = 180      # s without any heartbeat


def install(server, grace=GRACE, silence=SILENCE, exit=os._exit):
    state = {'last': None, 'bye': None}

    @server.route('/heartbeat', methods=['POST', 'GET'])
    def heartbeat():
        state['last'], state['bye'] = time.time(), None
        return '', 204

    @server.route('/bye', methods=['POST'])
    def bye():
        state['bye'] = time.time()
        return '', 204

    def watch():
        tick = time.time()
        while True:
            time.sleep(2)
            now = time.time()
            if now - tick > 30:
                # the computer slept: give the page time to check in again
                state['last'], state['bye'] = now, None
            tick = now
            if state['last'] is None:
                continue   # no page has opened yet
            if (state['bye'] is not None and now - state['bye'] > grace) or now - state['last'] > silence:
                print('The browser window was closed: stopping Sea Anemone.')
                exit(0)

    threading.Thread(target=watch, daemon=True, name='anemone-browser-watch').start()
    return state
