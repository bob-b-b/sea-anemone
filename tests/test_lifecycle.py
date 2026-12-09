import os
import sys
import time

import flask

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'app'))
import lifecycle


def start(grace=1, silence=60):
    server = flask.Flask('t')
    stopped = []
    lifecycle.install(server, grace=grace, silence=silence, exit=stopped.append)
    return server.test_client(), stopped


def test_stops_after_the_page_says_goodbye():
    client, stopped = start()
    client.post('/heartbeat')
    client.post('/bye')
    time.sleep(4.5)
    assert stopped


def test_a_reload_keeps_it_running():
    client, stopped = start(grace=3)
    client.post('/heartbeat')
    client.post('/bye')
    client.post('/heartbeat')   # the reloaded page checks in
    time.sleep(5)
    assert not stopped


def test_waits_for_a_page_before_anything():
    client, stopped = start(silence=1)
    time.sleep(4.5)
    assert not stopped
