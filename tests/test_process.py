import types

from steamart.steam import process


def _procs(*names):
    return lambda attrs=None: [types.SimpleNamespace(info={"name": n}) for n in names]


def test_steam_running(monkeypatch):
    monkeypatch.setattr(process.psutil, "process_iter", _procs("bash", "Steam.exe"))
    assert process.steam_running()
    monkeypatch.setattr(process.psutil, "process_iter", _procs("bash", "steamwebhelper"))
    assert not process.steam_running()


def test_open_uses_list_args(monkeypatch):
    calls = []
    monkeypatch.setattr(process.sys, "platform", "linux")
    monkeypatch.setattr(process.subprocess, "Popen", lambda a: calls.append(a))
    process.shutdown_steam()
    process.start_steam()
    assert calls == [["xdg-open", "steam://exit"], ["xdg-open", "steam://open/games"]]


def test_wait_for_exit(monkeypatch):
    states = iter([True, True, False])
    monkeypatch.setattr(process, "steam_running", lambda: next(states))
    assert process.wait_for_exit(sleep=lambda s: None)
    monkeypatch.setattr(process, "steam_running", lambda: True)
    t = iter(range(100))
    assert not process.wait_for_exit(timeout=3, now=lambda: next(t), sleep=lambda s: None)


def test_restart(monkeypatch):
    log = []
    monkeypatch.setattr(process, "steam_running", lambda: True)
    monkeypatch.setattr(process, "shutdown_steam", lambda: log.append("stop"))
    monkeypatch.setattr(process, "start_steam", lambda: log.append("start"))
    monkeypatch.setattr(process, "wait_for_exit", lambda: True)
    assert process.restart_steam() and log == ["stop", "start"]
    monkeypatch.setattr(process, "wait_for_exit", lambda: False)
    log.clear()
    assert not process.restart_steam() and log == ["stop"]


def test_restart_when_not_running_just_starts(monkeypatch):
    log = []
    monkeypatch.setattr(process, "steam_running", lambda: False)
    monkeypatch.setattr(process, "shutdown_steam", lambda: log.append("stop"))
    monkeypatch.setattr(process, "start_steam", lambda: log.append("start"))
    assert process.restart_steam() and log == ["start"]
