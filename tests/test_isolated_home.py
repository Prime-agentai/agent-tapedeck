"""An orchestrator that sandboxes its agent (the shape FreeDaDon/tac adopted): HOME is a fresh,
empty directory per run, no settings files are loaded (`--setting-sources ""`, an empty argv
element), a pinned `--settings` file lives in the run's temp dir, a marker env var is set, the
cwd is an empty scratch dir and stdout is read from a pipe. Record and replay each get their own
HOME, as they would on a laptop and in CI."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

from tapedeck import Cassette, use_cassette


def tac_style_call(run_dir: Path, home: Path, prompt: str) -> subprocess.CompletedProcess[str]:
    home.mkdir(parents=True)
    settings = run_dir / "settings.json"
    settings.parent.mkdir(parents=True, exist_ok=True)
    settings.write_text("{}")
    scratch = run_dir / "agent" / "scratch"
    scratch.mkdir(parents=True, exist_ok=True)
    cmd = ["claude", "-p", "--output-format", "stream-json", "--verbose",
           "--setting-sources", "", "--settings", str(settings), "--strict-mcp-config",
           "--add-dir", str(home / ".claude")]
    env = {**os.environ, "HOME": str(home), "XDG_CONFIG_HOME": str(home / ".config"),
           "TAC_AGENT_RUN": run_dir.name}
    return subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=30,
                          cwd=scratch, env=env, start_new_session=True)


def test_isolated_home_and_empty_setting_sources_replay(fake_bin: Path, workdir: Path, tmp_path: Path) -> None:
    cassette = tmp_path / "c.json"
    with use_cassette(cassette, mode="record", bins=["claude"]):
        live = tac_style_call(tmp_path / "run-a1", tmp_path / "home-a1", "plan it")
    assert live.returncode == 0, live.stderr
    rec = Cassette.load(cassette).interactions[0]
    i = rec.argv.index("--setting-sources")
    assert rec.argv[i + 1] == ""  # the empty element survived the shim and the recorder
    assert rec.argv[-1] == "~/.claude"  # the recording's HOME is redacted, not stored
    assert str(tmp_path / "home-a1") not in json.dumps(Cassette.load(cassette).to_json())

    (fake_bin / "claude").unlink()
    with use_cassette(cassette, mode="replay", bins=["claude"]) as deck:
        got = tac_style_call(tmp_path / "run-a1", tmp_path / "home-b2", "plan it")
        assert [c["action"] for c in deck.calls()] == ["replay"], got.stderr
        assert deck.calls()[0]["argv"][deck.calls()[0]["argv"].index("--setting-sources") + 1] == ""
    assert got.returncode == 0
    assert json.loads(got.stdout.splitlines()[-1])["result"] == "echo:plan it"

    # Dropping the empty element is a different call, not a match.
    with use_cassette(cassette, mode="replay", bins=["claude"]):
        env = {**os.environ, "HOME": str(tmp_path / "home-b2")}
        miss = subprocess.run(["claude", "-p", "--output-format", "stream-json", "--verbose",
                               "--setting-sources", "--settings", str(tmp_path / "run-a1" / "settings.json"),
                               "--strict-mcp-config", "--add-dir", str(tmp_path / "home-b2" / ".claude")],
                              input="plan it", capture_output=True, text=True, timeout=30, env=env)
    assert miss.returncode == 97
