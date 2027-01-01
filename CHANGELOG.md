# Changelog

## 0.2.5 (2027-01-01)

Fix: more of what an agent's tools print went into cassettes unredacted, and `tapedeck scan` passed the file. Probing 0.2.4 with 17 plausible shapes found 15 recorded verbatim (only a GitHub token and an uppercase `_SECRET=` line were caught).

- New detectors, in both record-time redaction and `scan`: `Authorization: Basic|token ...` and `Proxy-Authorization`; `x-api-key`, `x-auth-token`, `x-access-token`; `Cookie:`/`Set-Cookie:` (`name=value` only); `curl -u user:password` (not `docker run -u root:root`); `--password`, `--token`, `--secret`, `--api-key` flags; `"password": "..."`, `"client_secret"`, `"accessToken"` and docker `config.json` `"auth"` fields; `AccountKey=`, `SharedAccessKey=`, `Password=`, `Pwd=` (connection strings and `?password=` in URLs); lowercase `name = value` lines from ini, `.env` and `~/.aws`-style files; SendGrid `SG.` and PyPI `pypi-AgE` tokens.
- Each pattern reads the text both raw and inside a JSON-encoded string, since `scan` reads the cassette as JSON.
- Not flagged: `$VAR`/`${VAR}`, `<redacted:...>` placeholders, UPPER_SNAKE values (an env var *name*, as in `"X-Api-Key": "ACME_KEY"`), `--password-stdin`, `max_tokens`/`tokenizer` style keys (the key must end with the keyword), code such as `token = get_token()` or `api_key = os.environ[...]`, and unquoted values without a digit in ini-style lines.
- Measured on 413 README, docs, source and test files of our own repos: the new patterns found only real credential-shaped fixtures, plus one env-var-name config that is now exempt.
- Still not covered: multi-line key blocks, unquoted YAML `password: x` and high-entropy strings.
- Heads up: `tapedeck scan` is stricter, so a cassette recorded with 0.2.4 that holds one of these shapes now fails the scan. Re-record it, or hand-edit the value.
- `tests/test_redact_headers.py`: 83 tests, 50 fail on 0.2.4; 188 -> 271 tests. All fixtures are assembled at runtime.

## 0.2.4 (2026-12-28)

Security fix: replaying a cassette could write or delete files outside the replay directory. The containment check compared path *strings* (`str(parent.resolve()).startswith(str(base))`), so a symlink in the working directory that points at a sibling such as `proj-evil` (for base `proj`) passed it, and an effect `link/pwned.txt` was written, or `link/keep.txt` deleted, outside. It now uses `Path.is_relative_to`. Needs a symlink already present in the replay directory; the cassette alone cannot plant one. Found by trying the symlink/path-escape class of [mattpocock/sandcastle#1946 and #1951](https://github.com/mattpocock/sandcastle/issues/1946) on our own code. `tests/test_effect_containment.py`: 6 tests, 2 fail on 0.2.3.

Fix: a hand-edited, merged or generated cassette with the wrong shape crashed every command that reads it (`scan`, `ls`, `show`, `diff`, replay) with a Python traceback, and some shapes were read as a different request instead of being refused. Found by probing 0.2.3 with 30 malformed cassettes.

- `interactions` that is not a list, an interaction that is not an object, a missing `program`, bad `request`/`response`/`events`/`effects` shapes, a body that is not valid base64, and a directory or a non-UTF-8 file given as the cassette now exit 2 with one line that names the file and the interaction (`c.json: interaction #1: interaction has no `program``).
- `request.argv` given as one string (`"-p hi"`) used to be split into characters and replayed as the call `- p   h i`; it is now an error. Non-string argv items, stdin or cwd, a non-integer or boolean `exit_code`, an event `fd` other than 1 or 2, and a negative, infinite or NaN `t`/`duration` (which would stall or poison a replay) are refused the same way.
- Cassettes the recorder writes are unchanged and still load (all 133 earlier tests pass); `tests/test_cassette_shape.py`: 49 tests, 48 fail on 0.2.3; 133 -> 182 tests.

## 0.2.3 (2026-12-17)

Fix: cassettes, which are meant to be committed, carried common credentials through unredacted. A probe of 0.2.2 with what an agent's tools really print found 9 of 9 plausible secret shapes recorded verbatim and `tapedeck scan` passing the file. Prompted by reading [Kludex/cassetter](https://github.com/Kludex/cassetter), an HTTP cassette recorder that filters secrets by default.

- New detectors, in both record-time redaction and `tapedeck scan`: JWTs, `scheme://user:password@host` URLs (database URLs, `git clone https://user:pw@...`; only the password is replaced, so the tape still shows scheme, user and host), `NAME_SECRET=value` lines such as `cat .env` or `env` print, npm `_authToken`, Stripe `sk_live_`/`rk_live_` (and `_test_`), Hugging Face `hf_`, GitLab `glpat-`, npm `npm_` and Slack webhook URLs.
- Findings from patterns that match surrounding context print `***` rather than the first characters of the value.
- Not flagged: `$VAR`/`${VAR}` references, `<redacted:...>` placeholders (so `scan` passes a tape that redaction already cleaned), values under 8 characters, `git@host:path`, `host:port` URLs. Still not covered: PEM key blocks and arbitrary high-entropy strings.
- Heads up: `tapedeck scan` is stricter, so a cassette recorded with 0.2.2 that holds one of these shapes now fails the scan. Re-record it, or hand-edit the value.
- `tests/test_redact_shapes.py` (39 tests, 23 fail on 0.2.2) and an end-to-end record test; 93 -> 133 tests. All fixtures are assembled at runtime.

## 0.2.2 (2026-12-08)

Fix: a call with an argument (or stdin) under `$HOME` never replayed. The recorder writes the recording's HOME as `~`, but the matcher normalized the live HOME to `<home>`, so `--add-dir ~/.claude` on the tape could not match `--add-dir $HOME/.claude` live, whether or not HOME had changed. The matcher now maps the live HOME to `~` too, so it matches across machines and across a per-run sandbox HOME.

- Surfaced by [FreeDaDon/tac](https://github.com/FreeDaDon/tac), whose agent runner now starts Claude Code with a fresh, empty HOME per run, `--setting-sources ""`, a pinned `--settings` file in the run dir, a `TAC_AGENT_RUN` env var, an empty scratch cwd and stdout read from a pipe.
- `tests/test_isolated_home.py` records and replays that invocation shape with a different HOME on each side. It fails on 0.2.1 with a miss on the HOME path. The empty `--setting-sources ""` element and the temp-dir `--settings` path already worked, and the test now covers both.

## 0.2.1 (2026-12-01)

Argument validation, found by probing the CLI with awkward values. All of these now fail up front with a one-line error (exit 2) before the wrapped command starts:

- `--fault` is validated in full for every call number. `delay:-1`, `delay:nan`, `delay:inf`, `exit:nan` and `truncate:-3` used to pass the early check and then crash inside the shim with a traceback on the call they fired on; `truncate:1.5` was silently floored.
- `--fault hang@0` (or any `@K` below 1) never fired, because call numbers are 1-based, so the test passed without the fault it asked for. It is now an error.
- `--speed` rejects negative, `nan`, `inf` and non-numeric values (they were silently treated as "instant"); `use_cassette(speed=...)` does the same.
- A corrupt or wrong-version cassette in `replay`/`new` mode printed a traceback from inside every shimmed call and a misleading "0 call(s) intercepted"; it is now one `CassetteError` line before anything runs, and the file is left untouched.
- `use_cassette(fault=...)` (and so the pytest `fault=` marker) validates the fault when the block is entered.
- `tests/test_arguments.py`: 27 tests, 21 fail on 0.2.0.

## 0.2.0 (2026-11-16)

- **`tapedeck diff`**: behavioural diff of two cassettes, or of one cassette against git `HEAD`. Compares requests, exit codes, ordered tool calls (Claude Code stream-json), file effects (with line diffs) and the final result (structurally when both sides are JSON); reports turns, cost and duration without failing. Request-aware alignment, `--fail-on`, `--ignore`, `--tool-key name`, `--ignore-flag`, `--json`. Python API: `tapedeck.diff_cassettes`.
- Example: `examples/cassettes/drift_haiku.json` and `drift_sonnet.json`, the same task recorded from real Claude Code on two models.
- `tapedeck scan` warns (exit code unchanged) when the local OS username appears as a word in a cassette, e.g. from `ls -l` output in a tool result.
- Fix: request normalization replaced path prefixes inside longer names (`/tmp` ate the start of `/tmpab12cd34`, `/home/user` matched `/home/username`), so random `tempfile` names in prompts were not canonicalized. Substitutions now stop at path-component boundaries.
- `Cassette.parse(text)` loads a cassette from a string.

## 0.1.0 (2026-11-15)

First release.

- Record and replay any agent CLI (`claude`, `codex`, `gemini` by default) through `PATH` shims.
- Cassettes capture timed stdout/stderr events, exit code and file effects (write/delete/exec bit).
- Portable tapes: the recording cwd is tokenized, `$HOME` becomes `~`, live cwd and `--session-id` are swapped in on replay.
- Normalized matching (cwd, home, temp dirs, pytest basetemp, UUIDs, volatile flags) with ordered consumption and a diff on miss (exit 97).
- Modes: `once`, `replay`, `record`, `new`, `passthrough`.
- Fault injection: `hang`, `truncate:N`, `exit:N`, `delay:S`, `drop-effects`, scoped with `@K`.
- Secret redaction at record time and `tapedeck scan` for committed cassettes; path-traversal and symlink-escape protection on replay.
- CLI: `exec`, `record`, `play`, `ls`, `show`, `scan`, `synth`, `shim`. pytest plugin with `tapedeck` fixture and marker. Zero runtime dependencies.
