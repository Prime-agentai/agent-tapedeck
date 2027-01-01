# agent-tapedeck

> **VCR for coding agents.** Record a Claude Code, Codex or Gemini CLI run once (its output,
> its exit code *and every file it wrote*), then replay it in CI in milliseconds, with no API
> key, no network and no flakiness. When you switch models or CLI versions, `tapedeck diff` shows
> what the agent now *does* differently: tools called, files written, final reply.

[![CI](https://github.com/Prime-agentai/agent-tapedeck/actions/workflows/ci.yml/badge.svg)](https://github.com/Prime-agentai/agent-tapedeck/actions/workflows/ci.yml) ![python](https://img.shields.io/badge/python-3.10%2B-blue) ![deps](https://img.shields.io/badge/runtime%20deps-0-brightgreen) ![license](https://img.shields.io/badge/license-MIT-green)

## Why this exists

If your product shells out to `claude -p`, `codex exec` or `gemini`, your tests have three bad options:

1. **Call the real agent.** Slow (seconds per call), costs tokens, needs a key in CI, and gives a different answer every time.
2. **Mock `subprocess`.** Fast, but your code never sees a real stream-json transcript, and the files the agent would have written don't exist.
3. **Hand-write a fake `claude` binary.** This is what serious agent projects end up doing; one of them ships a 90-line `fake_claude.py` that switches on the system prompt to decide which files to write. It drifts from the real CLI the day you write it.

tapedeck is option 3, done once and generically: a **real transcript** captured from the real CLI, replayed by a shim that sits on `PATH`, plus the **workspace changes** the agent made, re-applied to wherever the test runs.

```
live:    claude -p "..." ............................ 6.5 s, tokens, needs a key, nondeterministic
replay:  claude -p "..."  (tapedeck shim) ........... 0.13 s, $0, no key, identical every run
```

*Measured on this repo's [example](examples/test_agent_pipeline.py): a real Claude Code (haiku) run took 6.47 s to record; the replayed test takes 0.13 s.*

## How it works

```mermaid
flowchart LR
    T[your test / pipeline] -->|subprocess: claude -p ...| S[PATH shim]
    S --> D{tapedeck dispatch}
    D -->|replay| C[(cassette.json)]
    C -->|stdout/stderr events<br/>exit code| T
    C -->|file effects| W[test working dir]
    D -->|record| R[real claude / codex / gemini]
    R -->|tee live output| T
    R -->|snapshot diff of cwd| X[redact secrets<br/>tokenize cwd, ~]
    X --> C
```

* **Shims, not monkeypatching.** tapedeck puts tiny executables named `claude`, `codex`, `gemini` first on `PATH`. Anything that spawns them is intercepted, whether it's your code, a child process or a shell script, in any language.
* **Effects are part of the tape.** Before and after a recorded call, the working directory is snapshotted. Created, changed and deleted files (including the executable bit) are stored and replayed into the *test's* directory just before the final `result` event, exactly when a real run would have finished writing.
* **Portable cassettes.** The recording directory becomes `@@TAPEDECK_CWD@@`, your home becomes `~`, and on replay the live cwd and the live `--session-id` are swapped back in. Record on a laptop, replay on CI.

## Quickstart (30 seconds, no API key)

```bash
uv tool install git+https://github.com/Prime-agentai/agent-tapedeck   # or pip, same Git URL

# Author a fake Claude Code run: final reply + a file it "writes"
tapedeck synth -c demo.json --result '{"status":"ok"}' --write plan.md="# plan"

# Run anything with claude/codex/gemini shimmed onto PATH
tapedeck exec -c demo.json --mode replay -- sh -c 'claude -p "plan it" --output-format stream-json | tail -1; cat plan.md'
```

Then record the real thing (needs the real CLI logged in), and from then on it replays:

```bash
tapedeck exec -c tests/cassettes/pipeline.json --mode once -- pytest -q
```

## pytest

Add it as a dev dependency (`uv add --dev git+https://github.com/Prime-agentai/agent-tapedeck`); the plugin registers itself.

```python
import subprocess, pytest

def test_planner_writes_a_plan(tapedeck, tmp_path):        # cassette: cassettes/<module>/<test>.json
    subprocess.run(["claude", "-p", "write plan.md"], cwd=tmp_path, check=True)
    assert (tmp_path / "plan.md").exists()
    assert tapedeck.calls()[0]["action"] in ("replay", "record")

@pytest.mark.tapedeck("planner.json", fault="hang@1")         # first attempt hangs, retry succeeds
def test_pipeline_retries_a_hung_agent(tapedeck, tmp_path):
    ...
```

```bash
pytest                              # mode "once": record missing cassettes, replay the rest
pytest --tapedeck-mode=replay       # CI: a missing or mismatched cassette fails loudly (exit 97)
pytest --tapedeck-mode=record       # re-record everything against the live agent
```

Marker options: `cassette`, `mode`, `bins`, `fault`, `speed`, `ignore_flags`, `match_on`, `effects`. Cassette directory: the `tapedeck_cassette_dir` ini option (default `cassettes`, next to the test file).

## Python API

```python
from tapedeck import use_cassette

with use_cassette("tests/cassettes/run.json", mode="once", bins=["claude"]) as deck:
    my_pipeline.run()                     # spawns `claude` somewhere deep inside
    print(deck.calls())                   # [{'program': 'claude', 'action': 'replay', ...}]
```

## Behaviour drift: `tapedeck diff`

A byte diff of two recordings is noise: session ids, timings, token counts and thinking text change on every run. `tapedeck diff` compares behaviour instead, per call: the **request**, the **exit** code, the ordered **tool** calls, the **files** written, and the final **result** (structurally, when both sides are JSON). Turns, cost and duration are reported but never fail the diff.

Same task, same starting `calc.py`, recorded from real Claude Code with `--model haiku` and `--model sonnet` ([both cassettes are in the repo](examples/cassettes/)):

```console
$ tapedeck diff examples/cassettes/drift_haiku.json examples/cassettes/drift_sonnet.json
CHANGED  #0 -> #0  claude -p calc.py has a bug. Fix it, add a pytest test file for add(), run the tests with python -m
  request argv changed
          ~ argv[6]: haiku -> sonnet
  tools   4 -> 4 tool calls (Bash 2->1, Edit 1->0, Read 0->1, Write 1->2)
          - Bash ls -la && cat calc.py
          - Edit calc.py
          + Read calc.py
          + Write calc.py
          - Bash python -m pytest -q
          + Bash python -m pytest -q 2>&1 | tail -5
  files   1 changed
          ~ test_calc.py (+5/-14 lines)
            ...
  result  final reply text changed
          -```json
           {"fixed": true, "files": ["calc.py", "test_calc.py"]}
          -```
  stats   cost $0.0028 -> $0.0446, duration 9.3s -> 7.2s
tapedeck diff: 0 same, 1 changed, 0 added, 0 removed
$ echo $?
1
```

Both models fixed the bug. Only the diff shows that haiku wrapped its JSON reply in a Markdown fence, which breaks a pipeline that runs `json.loads` on the result.

```bash
tapedeck diff old.json new.json                       # exit 1 on any behavioural change
tapedeck diff tests/cassettes/run.json                # working tree vs. git HEAD (after a re-record)
tapedeck diff a.json b.json --ignore-flag=--model     # compare two models without flagging the argv
tapedeck diff a.json b.json --fail-on tools,files     # CI gate: only new tool calls or file changes fail
tapedeck diff a.json b.json --tool-key name --json    # ignore tool arguments; machine-readable output
```

Calls are aligned by normalized request, so one inserted call shows up as `ADDED` instead of shifting every later pair (`--pair index` to align by position). From Python: `tapedeck.diff_cassettes(Cassette.load(a), Cassette.load(b))`. Tool extraction reads Claude Code `stream-json` transcripts; for other CLIs, requests, exit codes, files and the final output are compared.

## Features

| | real agent | mock `subprocess` | hand-written fake CLI | **tapedeck** |
|---|:-:|:-:|:-:|:-:|
| Real transcript (stream-json, stderr, exit code) | ✅ | ❌ | ⚠️ hand-made | ✅ recorded |
| Files the agent wrote | ✅ | ❌ | ⚠️ hand-coded | ✅ replayed |
| Deterministic, offline, $0 | ❌ | ✅ | ✅ | ✅ |
| Works across processes and languages | ✅ | ❌ | ✅ | ✅ |
| Failure injection (hang, crash, lying agent) | ❌ | ⚠️ | ⚠️ per project | ✅ built in |
| Secrets kept out of fixtures | n/a | n/a | n/a | ✅ redact + `scan` |
| Drifts from the real CLI | never | always | always | re-record in one flag |
| See what changed between models / CLI versions | ❌ | ❌ | ❌ | ✅ `tapedeck diff` |

### Modes

| mode | behaviour |
|---|---|
| `once` (default) | cassette missing or empty → record the whole session; otherwise replay |
| `replay` | never touch the real CLI; an unmatched call exits **97** with a diff against the closest recording |
| `record` | start an empty cassette and record every call |
| `new` | replay what matches, record (append) what doesn't |
| `passthrough` | shims step aside and `exec` the real binary |

### Matching

A live call matches a recording when program, argv and stdin are equal **after normalization**: the cwd, `$HOME`, temp dirs, pytest's `pytest-of-*/pytest-N` dirs, `tempfile` names and UUIDs are canonicalized, and the values of volatile flags (`--session-id`, `--resume` by default; `--ignore-flag` / `TAPEDECK_IGNORE_FLAGS` to add more) are ignored. Repeated identical calls replay in recorded order, so retry #2 gets recording #2, then the last one repeats (`TAPEDECK_REPEAT=0` to forbid).

Hand-authored interactions can loosen matching per entry:

```json
"match": {"argv": "any", "stdin": {"contains": "You are the Builder Agent"}}
"match": {"argv": {"regex": "--model (haiku|sonnet)"}, "stdin": "any"}
```

On a miss you get a diff, not a shrug:

```
tapedeck: no recorded interaction matches this claude call (cassette: tests/cassettes/c.json).
--- recorded #0
+++ live call
@@ -1,4 +1,4 @@
 program: claude
 argv: -p
-argv: plan the feature
+argv: plan the features
```

### Faults

Test the unhappy paths that are hard to provoke from a real agent. Set `--fault` / `TAPEDECK_FAULT` / the marker's `fault=`, or bake `"fault"` into a cassette entry. Append `@K` to fire on the K-th call only.

| fault | simulates |
|---|---|
| `hang` | the agent stalls after its first event: does your watchdog fire? |
| `truncate:N` | crash after N events, no files written, exit 1 |
| `exit:N` | full output, then exit code N |
| `delay:S` | slow start (S seconds before the first byte) |
| `drop-effects` | the agent *says* it did the work but wrote nothing: do you verify? |

## CLI

```
tapedeck exec   -c CASSETTE [--mode M] [--bin claude ...] [--fault F] [--speed X] -- CMD ...
tapedeck record -c CASSETTE -- claude -p "..."        # one real call, appended
tapedeck play   -c CASSETTE -- claude -p "..."        # one replayed call
tapedeck ls     CASSETTE                              # table of interactions
tapedeck show   CASSETTE INDEX [--json]               # print a recorded transcript
tapedeck scan   CASSETTE ...                          # exit 1 on credential-shaped strings (pre-commit / CI)
tapedeck diff   OLD [NEW] [--fail-on KINDS] [--json]  # behavioural diff; one arg = vs. git HEAD
tapedeck synth  -c CASSETTE --result TEXT [--format stream-json|json|text] [--write P=C] [--when-stdin-contains S]
tapedeck shim   --dir DIR [--bin NAME]                # write shims for a custom CI setup
```

`--speed 1` replays at the recorded pace (useful for UI/streaming tests); the default `0` is instant. All settings are also environment variables; see [`.env.example`](.env.example).

## Security model

Cassettes are meant to be committed, so tapedeck treats them as untrusted *and* as potentially leaky:

* **Redaction at record time:** values of env vars named like `*KEY*`, `*TOKEN*`, `*SECRET*`, `*PASSWORD*`, `*AUTH*`, `*CREDENTIAL*`; Anthropic, OpenAI, GitHub, GitLab, AWS, Google, Stripe, Hugging Face, npm and Slack token shapes (and Slack webhook URLs); bearer tokens and JWTs; `scheme://user:password@host` URLs (only the password is replaced); `NAME_SECRET=value` lines like `cat .env` prints (names containing SECRET, TOKEN, PASSWORD, API_KEY, ACCESS_KEY, CREDENTIALS; `$VAR` references and values under 8 characters are left alone); npm `_authToken`; HTTP `Authorization: Basic/token`, `x-api-key` and `Cookie`/`Set-Cookie` headers; `curl -u user:pass` and `--password`/`--token` flags; quoted JSON fields such as `"password": "..."` and docker `"auth"`; `AccountKey=`/`Password=` connection strings; lowercase `name = value` lines from ini and `.env` files (name must end in secret, password, token, api_key or access_key and the value must hold a digit); SendGrid and PyPI tokens; anything in `TAPEDECK_REDACT`. The live caller still sees real output; only the tape is scrubbed.
* **`tapedeck scan`** re-checks committed cassettes; wire it into pre-commit or CI. It also warns (without failing) when your OS username appears as a word, e.g. from an agent's `ls -l` or `whoami` output, which path tokenization cannot see; re-record with `TAPEDECK_REDACT=<username>` to scrub it.
* **Path safety on replay:** effect paths must be relative, may not contain `..`, and may not traverse a symlink out of the working directory. A tampered cassette cannot write outside the test dir.
* **Not covered (be honest with yourself):** multi-line key blocks, unquoted YAML `password: x` and arbitrary high-entropy strings are not detected. The init event of a Claude transcript lists your MCP servers, plugins and skills; record with `--strict-mcp-config` (as the [example](examples/agent_pipeline.py) does) and read the diff before committing.

## Limitations

* POSIX only (Linux, macOS): shims are `sh` scripts and locking uses `fcntl`.
* Effects are captured under the call's working directory only (skipping `.git`, `node_modules`, `.venv`, caches); writes elsewhere and network/MCP side effects are not recorded. Directories over 20k files skip effect capture with a warning; files over 5 MB are skipped.
* Non-interactive use only: stdin is read to EOF (a silent, never-closed stdin is treated as empty after `TAPEDECK_STDIN_TIMEOUT`, default 2 s). Interactive TTY sessions are out of scope.
* A replay is only as fresh as its recording. Re-record when you change prompts, models or CLI versions.

## Roadmap

- [x] `tapedeck diff A.json B.json`: behavioural diff of two recordings (0.2.0)
- [ ] Scheduled re-record in CI that posts the `tapedeck diff` report on a pull request
- [ ] Tool-call extraction for Codex and Gemini CLI JSON transcripts
- [ ] Node/TypeScript test-runner adapters (vitest/jest) on top of the same shims
- [ ] Bidirectional `--input-format stream-json` sessions
- [ ] Windows shims (`.cmd`)
- [ ] PyPI release

## Development

```bash
uv run --with pytest --with mypy ./scripts/check.sh   # compileall + mypy --strict + pytest (replay mode) + cassette scan
```

The suite runs end to end through real subprocesses and real shims. The example was recorded from real Claude Code and replays with no `claude` binary on `PATH` (verified locally on Linux, Python 3.12). A GitHub Actions matrix (Linux + macOS, Python 3.10 to 3.13) is ready in [`ci/github-actions.yml`](ci/github-actions.yml): copy it to `.github/workflows/` in your fork to run it.

## License

MIT. Built by [Prime-agentai](https://github.com/Prime-agentai). The idea of a fake agent CLI as a test fixture is credited to [super-simple-software-factory](https://github.com/disler/super-simple-software-factory)'s `fake_claude.py`; tapedeck generalizes it into recorded, replayable tapes.
