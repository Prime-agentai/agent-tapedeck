"""Argument validation: bad values are one-line errors up front (exit 2), never a traceback
from inside a shimmed call, and never a fault that silently does nothing."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from tapedeck.cassette import CassetteError
from tapedeck.deck import use_cassette
from tapedeck.player import Fault, FaultError

SRC = str(Path(__file__).resolve().parent.parent / "src")


def tapedeck(*args: str, cwd: Path) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ, PYTHONPATH=SRC)
    return subprocess.run([sys.executable, "-m", "tapedeck", *args], cwd=cwd, env=env,
                          capture_output=True, text=True, timeout=60)


@pytest.fixture()
def demo(tmp_path: Path) -> Path:
    cassette = tmp_path / "demo.json"
    done = tapedeck("synth", "-c", str(cassette), "--result", "ok", cwd=tmp_path)
    assert done.returncode == 0, done.stderr
    return cassette


@pytest.mark.parametrize("spec", [
    "delay:-1", "delay:nan", "delay:inf", "truncate:-3", "truncate:1.5", "exit:nan", "exit:-1",
    "hang@0", "hang@-2", "hang@x", "delay:-1@2", "exit:nan@3",  # bad whatever call it targets
])
def test_bad_fault_specs_are_rejected_for_every_call_number(spec: str) -> None:
    for call_number in (1, 2, 7):
        with pytest.raises(FaultError):
            Fault.parse(spec, call_number)


def test_good_fault_specs_still_parse_and_target_their_call() -> None:
    assert Fault.parse("delay:0.5", 1).arg == 0.5
    assert Fault.parse("truncate:3", 1).arg == 3
    assert Fault.parse("exit:7@2", 2).arg == 7
    assert Fault.parse("exit:7@2", 1).kind == ""  # not this call: no fault
    assert Fault.parse("hang@1", 1).kind == "hang"
    assert Fault.parse("", 1).kind == ""


@pytest.mark.parametrize("fault", ["delay:-1", "hang@0", "exit:nan"])
def test_exec_rejects_a_bad_fault_before_running_anything(demo: Path, tmp_path: Path, fault: str) -> None:
    done = tapedeck("exec", "-c", str(demo), "--mode", "replay", "--fault", fault, "--",
                    "sh", "-c", "echo RAN", cwd=tmp_path)
    assert done.returncode == 2
    assert "RAN" not in done.stdout and "Traceback" not in done.stderr
    assert done.stderr.count("\n") == 1, done.stderr  # one line


def test_play_rejects_a_bad_fault(demo: Path, tmp_path: Path) -> None:
    done = tapedeck("play", "-c", str(demo), "--fault", "delay:-1", "--", "claude", "-p", "x", cwd=tmp_path)
    assert done.returncode == 2 and "Traceback" not in done.stderr


@pytest.mark.parametrize("speed", ["-1", "nan", "inf", "fast"])
def test_exec_rejects_bad_speed(demo: Path, tmp_path: Path, speed: str) -> None:
    done = tapedeck("exec", "-c", str(demo), "--mode", "replay", "--speed", speed, "--", "true", cwd=tmp_path)
    assert done.returncode == 2 and "Traceback" not in done.stderr


def test_use_cassette_validates_fault_and_speed(demo: Path) -> None:
    with pytest.raises(FaultError):
        with use_cassette(demo, mode="replay", fault="delay:-1"):
            pass
    with pytest.raises(ValueError):
        with use_cassette(demo, mode="replay", speed=float("nan")):
            pass
    with pytest.raises(ValueError):
        with use_cassette(demo, mode="replay", speed=-2.0):
            pass


@pytest.mark.parametrize("mode", ["replay", "new", "once"])
def test_corrupt_cassette_is_one_clear_error_not_a_traceback_per_call(tmp_path: Path, mode: str) -> None:
    bad = tmp_path / "bad.json"
    bad.write_text("{not json")
    done = tapedeck("exec", "-c", str(bad), "--mode", mode, "--", "sh", "-c", "echo RAN", cwd=tmp_path)
    assert done.returncode == 2, done.stderr
    assert "not valid JSON" in done.stderr and "Traceback" not in done.stderr
    assert "RAN" not in done.stdout  # the wrapped command never started
    assert bad.read_text() == "{not json"  # and the corrupt file was not overwritten


def test_use_cassette_raises_cassette_error_on_corrupt_file(tmp_path: Path) -> None:
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"version": 99, "interactions": []}))
    with pytest.raises(CassetteError):
        with use_cassette(bad, mode="replay"):
            pass


def test_a_missing_cassette_in_replay_mode_is_still_a_clean_miss(tmp_path: Path) -> None:
    done = tapedeck("exec", "-c", str(tmp_path / "nope.json"), "--mode", "replay", "--",
                    "claude", "-p", "x", cwd=tmp_path)
    assert done.returncode == 97 and "Traceback" not in done.stderr
