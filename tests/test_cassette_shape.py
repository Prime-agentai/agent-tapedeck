"""Hand-edited and tampered cassettes must fail with one line, never a traceback.

Cassettes are committed JSON that people edit, merge and generate. Found by probing 0.2.3:
`interactions` that is a string, a non-object item, a missing `program`, `argv` given as one
string (it was split into characters and replayed as a different command), a bad base64 body,
a directory given as the cassette.
"""

from __future__ import annotations

import json
import math
import subprocess
import sys
from pathlib import Path

import pytest

from tapedeck.cassette import Cassette, CassetteError


def _inter(**over: object) -> dict[str, object]:
    base: dict[str, object] = {
        "program": "claude",
        "request": {"argv": ["-p", "hi"], "stdin": "", "cwd": ""},
        "response": {"exit_code": 0, "duration": 0.1, "events": [{"t": 0.0, "fd": 1, "text": "ok\n"}], "effects": []},
    }
    base.update(over)
    return base


def _doc(*interactions: object, interactions_raw: object = None) -> str:
    return json.dumps({"version": 1, "interactions": list(interactions) if interactions_raw is None else interactions_raw})


BAD: dict[str, str] = {
    "interactions-string": _doc(interactions_raw="x"),
    "interactions-object": _doc(interactions_raw={"a": 1}),
    "interaction-int": _doc(1, 2),
    "interaction-null": _doc(None),
    "missing-program": _doc({"request": {}, "response": {}}),
    "program-not-string": _doc(_inter(program=7)),
    "request-string": _doc(_inter(request="x")),
    "response-list": _doc(_inter(response=[])),
    "argv-string": _doc(_inter(request={"argv": "-p hi"})),
    "argv-non-string-items": _doc(_inter(request={"argv": ["-p", 3]})),
    "stdin-number": _doc(_inter(request={"argv": [], "stdin": 5})),
    "events-object": _doc(_inter(response={"events": {"t": 0}})),
    "event-string": _doc(_inter(response={"events": ["x"]})),
    "event-no-body": _doc(_inter(response={"events": [{"t": 0, "fd": 1}]})),
    "event-bad-b64": _doc(_inter(response={"events": [{"t": 0, "fd": 1, "b64": "!!!"}]})),
    "event-text-number": _doc(_inter(response={"events": [{"t": 0, "fd": 1, "text": 5}]})),
    "event-negative-time": _doc(_inter(response={"events": [{"t": -1, "fd": 1, "text": "x"}]})),
    "event-infinite-time": _doc(_inter(response={"events": [{"t": 1e999, "fd": 1, "text": "x"}]})),
    "event-bad-fd": _doc(_inter(response={"events": [{"t": 0, "fd": 7, "text": "x"}]})),
    "exit-code-text": _doc(_inter(response={"exit_code": "boom"})),
    "exit-code-bool": _doc(_inter(response={"exit_code": True})),
    "duration-nan": _doc(_inter(response={"duration": float("nan")})),
    "effects-string": _doc(_inter(response={"effects": "x"})),
    "effect-no-path": _doc(_inter(response={"effects": [{"op": "write", "text": "x"}]})),
    "effect-path-number": _doc(_inter(response={"effects": [{"path": 3, "op": "write", "text": "x"}]})),
    "effect-text-number": _doc(_inter(response={"effects": [{"path": "a", "op": "write", "text": 3}]})),
    "effect-bad-b64": _doc(_inter(response={"effects": [{"path": "a", "op": "write", "b64": "!!!"}]})),
    "match-list": _doc(_inter(match=[1])),
    "fault-number": _doc(_inter(fault=3)),
}


@pytest.mark.parametrize("name", sorted(BAD))
def test_malformed_cassette_is_a_cassette_error(name: str) -> None:
    with pytest.raises(CassetteError) as err:
        Cassette.parse(BAD[name], "c.json")
    assert str(err.value).startswith("c.json"), err.value


def test_error_names_the_interaction_index() -> None:
    with pytest.raises(CassetteError, match=r"interaction #1"):
        Cassette.parse(_doc(_inter(), {"request": {}}), "c.json")


def test_valid_cassette_still_loads() -> None:
    cas = Cassette.parse(_doc(_inter(), _inter(request={"argv": ["a"]})), "c.json")
    assert [i.argv for i in cas.interactions] == [["-p", "hi"], ["a"]]
    assert math.isfinite(cas.interactions[0].duration)


def test_load_directory_and_binary(tmp_path: Path) -> None:
    with pytest.raises(CassetteError, match="directory"):
        Cassette.load(tmp_path)
    bad = tmp_path / "b.json"
    bad.write_bytes(b"\xff\xfe\x00")
    with pytest.raises(CassetteError, match="UTF-8"):
        Cassette.load(bad)


@pytest.mark.parametrize("cmd", [["scan"], ["ls"], ["show", "{}", "0"], ["diff", "{}", "{}"]])
@pytest.mark.parametrize("name", ["interactions-string", "interaction-int", "argv-string", "event-bad-b64"])
def test_cli_exits_2_with_one_line(tmp_path: Path, cmd: list[str], name: str) -> None:
    f = tmp_path / "c.json"
    f.write_text(BAD[name], encoding="utf-8")
    argv = [sys.executable, "-m", "tapedeck", *[a.replace("{}", str(f)) for a in cmd]]
    if cmd[0] in ("scan", "ls"):
        argv.append(str(f))
    proc = subprocess.run(argv, capture_output=True, text=True, timeout=30)
    assert proc.returncode == 2, proc.stderr
    assert "Traceback" not in proc.stderr
    assert len(proc.stderr.strip().splitlines()) == 1, proc.stderr


def test_cli_directory_is_one_line(tmp_path: Path) -> None:
    proc = subprocess.run([sys.executable, "-m", "tapedeck", "scan", str(tmp_path)], capture_output=True, text=True, timeout=30)
    assert proc.returncode == 2
    assert "Traceback" not in proc.stderr
