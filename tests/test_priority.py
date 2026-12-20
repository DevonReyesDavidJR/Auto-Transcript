import os
from types import SimpleNamespace

from backend import priority


def test_windows_asks_for_below_normal(monkeypatch):
    calls = []
    kernel32 = SimpleNamespace(GetCurrentProcess=lambda: "me",
                               SetPriorityClass=lambda handle, cls: calls.append((handle, cls)) or 1)
    monkeypatch.setattr(priority.platform, "system", lambda: "Windows")
    monkeypatch.setitem(__import__("sys").modules, "ctypes", SimpleNamespace(windll=SimpleNamespace(kernel32=kernel32)))
    assert priority.lower_priority()
    assert calls == [("me", 0x4000)]


def test_mac_and_linux_raise_nice_once_and_never_lower_it(monkeypatch):
    nice = {"value": 0}
    monkeypatch.setattr(priority.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(priority.os, "getpriority", lambda which, who: nice["value"])
    monkeypatch.setattr(priority.os, "setpriority", lambda which, who, value: nice.update(value=value))
    assert priority.lower_priority() and nice["value"] == 5
    nice["value"] = 10  # someone already runs the app lower: leave it
    assert priority.lower_priority() and nice["value"] == 10


def test_a_refusal_is_not_an_error(monkeypatch):
    monkeypatch.setattr(priority.platform, "system", lambda: "Linux")
    monkeypatch.setattr(priority.os, "getpriority", lambda *a: (_ for _ in ()).throw(PermissionError()))
    assert priority.lower_priority() is False
