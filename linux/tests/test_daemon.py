"""The service's protocol and commands, without root: a fake engine, no nft/resolved/hosts changes."""
import os
import queue
import threading
import time

import pytest

from netunblock import daemon, ipc


@pytest.fixture
def svc(tmp_path, monkeypatch):
    fake = tmp_path / "nfqws"
    fake.write_text("#!/bin/sh\necho \"fake engine $*\"\nexec sleep 60\n")
    fake.chmod(0o755)
    monkeypatch.setenv("NETUNBLOCK_ENGINE", str(fake))
    monkeypatch.setattr(daemon, "SOCK_PATH", str(tmp_path / "ctl.sock"))
    monkeypatch.setattr(daemon, "STATE_PATH", str(tmp_path / "state.json"))
    calls = []
    monkeypatch.setattr(daemon.Daemon, "nft", lambda self, script: calls.append(("nft", script)) or "")
    monkeypatch.setattr(daemon.Daemon, "remove_rules", lambda self: calls.append(("rm",)))
    monkeypatch.setattr(daemon.Daemon, "tune_decoys", lambda self: None)
    monkeypatch.setattr(daemon.hostsfile, "apply", lambda on, path="/etc/hosts": calls.append(("hosts", on)))
    monkeypatch.setattr(daemon.resolved, "uses_resolved", lambda: True)
    monkeypatch.setattr(daemon.resolved, "apply", lambda port, suf, everything: calls.append(("resolved", everything)) or "")
    monkeypatch.setattr(daemon.resolved, "remove", lambda: calls.append(("resolved-off",)))
    monkeypatch.setattr(daemon.resolved, "flush", lambda: None)
    monkeypatch.setattr(daemon, "DNS_PORT", 0)                       # any free port
    monkeypatch.setattr(daemon.dnsproxy.RedirectDns, "check_range", lambda self: None)
    d = daemon.Daemon()
    d.allowed_uids = lambda: {0, os.getuid()}
    threading.Thread(target=d.serve, daemon=True).start()
    for _ in range(50):
        if os.path.exists(daemon.SOCK_PATH):
            break
        time.sleep(0.02)
    events = queue.Queue()
    c = ipc.Client(events.put, path=daemon.SOCK_PATH)
    yield d, c, events, calls
    c.close()
    d.cleanup()


def next_event(events, kind, timeout=5):
    end = time.time() + timeout
    while time.time() < end:
        e = events.get(timeout=end - time.time())
        if e.get("event") == kind:
            return e
    raise AssertionError("no %s event" % kind)


def test_hello_then_start_stop(svc):
    d, c, events, calls = svc
    hello = next_event(events, "hello")
    assert hello["state"]["on"] is False and hello["state"]["mode"] == 5
    r = c.call("start")
    assert r["ok"] and r["state"]["on"] and r["state"]["mode_chosen"]
    assert any(k == "nft" and "queue num 200" in v[0] for k, *v in calls)
    assert "--dpi-desync-ttl=4" in d.proc.args
    r = c.call("stop")
    assert r["ok"] and not r["state"]["on"]


def test_mode_change_restarts_running_engine(svc):
    d, c, events, calls = svc
    c.call("start", mode=5)
    first = d.proc
    r = c.call("mode", mode=2)
    assert r["state"]["mode"] == 2 and r["state"]["on"]
    assert d.proc is not first and "--dpi-desync-split-pos=host" in d.proc.args
    assert c.call("mode", mode=9)["ok"] is False


def test_engine_crash_is_reported_and_rules_removed(svc):
    d, c, events, calls = svc
    c.call("start")
    calls.clear()
    d.proc.kill()
    line = None
    end = time.time() + 5
    while time.time() < end:
        e = events.get(timeout=5)
        if e.get("event") == "log" and "exited" in e["line"]:
            line = e["line"]
            break
    assert line and ("rm",) in calls
    assert c.call("status")["state"]["on"] is False


def test_exit_stops_engine_unless_autostart(svc):
    d, c, events, calls = svc
    c.call("app", active=True)
    c.call("start")
    assert c.call("app", active=False)["state"]["on"] is False
    c.call("autostart", on=True)
    c.call("start")
    assert c.call("app", active=False)["state"]["on"] is True      # the boot service keeps running


def test_discord_dns_follows_app_presence(svc):
    d, c, events, calls = svc
    c.call("discord", on=True)
    assert ("hosts", True) in calls and d.dns is None                 # no window yet: only the hosts block
    r = c.call("app", active=True)
    assert r["state"]["dns_active"] and ("resolved", False) in calls   # only Discord names routed
    r = c.call("app", active=False)
    assert not r["state"]["dns_active"] and ("resolved-off",) in calls
    c.call("discord", on=False)
    assert ("hosts", False) in calls


def test_settings_persist(svc, tmp_path):
    d, c, events, calls = svc
    c.call("mode", mode=3)
    c.call("autostart", on=True)
    d2 = daemon.Daemon()
    d2.load()
    assert d2.state["mode"] == 3 and d2.state["autostart"] is True


def test_unlisted_user_is_refused(svc):
    d, c, events, calls = svc
    d.allowed_uids = lambda: {0}
    q = queue.Queue()
    c2 = ipc.Client(q.put, path=daemon.SOCK_PATH)
    try:
        assert next_event(q, "denied")
    finally:
        c2.close()
