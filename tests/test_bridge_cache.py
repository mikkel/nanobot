import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import pytest
import typer

from nanobot.cli import commands


def test_bridge_cache_upgrades_atomically(tmp_path, monkeypatch):
    package = tmp_path / "install" / "nanobot"
    source = package / "bridge"
    source.mkdir(parents=True)
    (source / "package.json").write_text("{}")
    lock = source / "package-lock.json"
    lock.write_text("first lock")
    entry = source / "entry.ts"
    entry.write_text("first source")
    monkeypatch.setattr(commands, "__file__", str(package / "cli" / "commands.py"))

    home = tmp_path / "home"
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.setattr("shutil.which", lambda name: name)
    legacy = home / ".nanobot" / "bridge" / "dist" / "index.js"
    legacy.parent.mkdir(parents=True)
    legacy.write_text("previous working bridge")
    auth = home / ".nanobot" / "whatsapp-auth" / "creds.json"
    auth.parent.mkdir()
    auth.write_text("test session")

    calls = []
    fail_build = False

    def run_npm(args, *, cwd, **kwargs):
        calls.append(tuple(args))
        if args == ["npm", "ci"]:
            (cwd / "node_modules").mkdir()
        elif args == ["npm", "run", "build"]:
            if fail_build:
                raise subprocess.CalledProcessError(1, args, stderr=b"simulated build failure")
            (cwd / "dist").mkdir()
            (cwd / "dist" / "index.js").write_text((cwd / "package-lock.json").read_text())
        else:
            pytest.fail(f"Unexpected command {args}")

    monkeypatch.setattr(subprocess, "run", run_npm)
    first = commands._get_bridge_dir()
    assert first != legacy.parents[1]
    assert (first / "dist/index.js").read_text() == "first lock"
    assert first == commands._get_bridge_dir()
    assert len(calls) == 2

    lock.write_text("second lock")
    fail_build = True
    with pytest.raises(typer.Exit):
        commands._get_bridge_dir()
    assert (first / "dist/index.js").read_text() == "first lock"
    assert not list(first.parent.glob(".building-*"))

    fail_build = False
    ready = Barrier(3)

    def run_concurrently(_):
        ready.wait(timeout=10)
        return commands._get_bridge_dir()

    with ThreadPoolExecutor(max_workers=3) as pool:
        second, again, also = pool.map(run_concurrently, range(3))
    assert second == again == also
    assert second != first
    assert (second / "dist/index.js").read_text() == "second lock"
    assert len(calls) == 6

    entry.write_text("second source")
    assert commands._get_bridge_dir() != second
    assert legacy.read_text() == "previous working bridge"
    assert auth.read_text() == "test session"


def test_login_keeps_relative_auth_directory(tmp_path, monkeypatch):
    bridge = tmp_path / "new-build"
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(commands, "_get_bridge_dir", lambda: bridge)
    monkeypatch.setenv("AUTH_DIR", "sessions/custom")
    observed = {}

    def capture_start(args, **kwargs):
        observed.update(args=args, **kwargs)

    monkeypatch.setattr(subprocess, "run", capture_start)
    commands.channels_login()
    assert observed["args"] == ["npm", "start"]
    assert observed["cwd"] == bridge
    assert Path(observed["env"]["AUTH_DIR"]) == tmp_path / ".nanobot/bridge/sessions/custom"
