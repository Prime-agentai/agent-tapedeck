"""Cassette format: a versioned, diff-friendly JSON file of recorded CLI interactions.

One cassette can hold calls to several programs (claude, codex, gemini, ...). Each
interaction stores the request (argv, stdin, cwd), the response (timed stdout/stderr
events and the exit code) and the *effects*: files the program created, changed or
deleted under its working directory.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import math
import os
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator, Literal

try:  # POSIX advisory locks; tapedeck targets Linux and macOS.
    import fcntl
except ImportError:  # pragma: no cover - Windows
    fcntl = None  # type: ignore[assignment]

FORMAT_VERSION = 1
STDOUT, STDERR = 1, 2


class CassetteError(Exception):
    """Raised for unreadable, unsupported or unsafe cassettes."""


def _obj(value: Any, what: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise CassetteError(f"{what} must be an object, got {type(value).__name__}")
    return value


def _list(value: Any, what: str) -> list[Any]:
    if not isinstance(value, list):
        raise CassetteError(f"{what} must be a list, got {type(value).__name__}")
    return value


def _str(value: Any, what: str) -> str:
    if not isinstance(value, str):
        raise CassetteError(f"{what} must be a string, got {type(value).__name__}")
    return value


def _num(value: Any, what: str) -> float:
    """A finite number >= 0 (times and durations; NaN/inf would hang or poison a replay)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        raise CassetteError(f"{what} must be a finite number >= 0, got {value!r}")
    return float(value)


def _body(raw: dict[str, Any], what: str) -> bytes:
    if "text" in raw:
        return _str(raw["text"], f"{what}.text").encode("utf-8")
    if "b64" in raw:
        try:
            return base64.b64decode(_str(raw["b64"], f"{what}.b64"), validate=True)
        except binascii.Error as exc:
            raise CassetteError(f"{what}.b64 is not valid base64 ({exc})") from None
    raise CassetteError(f"{what} has neither `text` nor `b64`")


@dataclass
class Event:
    """One chunk of output (normally one line) written by the program."""

    t: float  # seconds since the program started
    fd: int  # 1 = stdout, 2 = stderr
    data: bytes

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {"t": round(self.t, 4), "fd": self.fd}
        try:
            out["text"] = self.data.decode("utf-8")
        except UnicodeDecodeError:
            out["b64"] = base64.b64encode(self.data).decode("ascii")
        return out

    @classmethod
    def from_json(cls, raw: dict[str, Any]) -> "Event":
        raw = _obj(raw, "event")
        fd = raw.get("fd", STDOUT)
        if isinstance(fd, bool) or fd not in (STDOUT, STDERR):
            raise CassetteError(f"event.fd must be 1 (stdout) or 2 (stderr), got {fd!r}")
        return cls(t=_num(raw.get("t", 0.0), "event.t"), fd=int(fd), data=_body(raw, "event"))


@dataclass
class Effect:
    """A file-system change the program made, relative to its working directory."""

    path: str
    op: Literal["write", "delete"]
    data: bytes | None = None
    executable: bool = False

    def __post_init__(self) -> None:
        self.path = safe_relpath(self.path)

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {"path": self.path, "op": self.op}
        if self.op == "write":
            assert self.data is not None
            try:
                out["text"] = self.data.decode("utf-8")
            except UnicodeDecodeError:
                out["b64"] = base64.b64encode(self.data).decode("ascii")
            if self.executable:
                out["executable"] = True
        return out

    @classmethod
    def from_json(cls, raw: dict[str, Any]) -> "Effect":
        raw = _obj(raw, "effect")
        op = raw.get("op", "write")
        if op not in ("write", "delete"):
            raise CassetteError(f"unknown effect op {op!r}")
        if "path" not in raw:
            raise CassetteError("effect has no `path`")
        path = _str(raw["path"], "effect.path")
        data: bytes | None = None
        if op == "write":
            if "text" not in raw and "b64" not in raw:
                raise CassetteError(f"write effect for {path!r} has no content")
            data = _body(raw, f"effect {path!r}")
        return cls(path=path, op=op, data=data, executable=bool(raw.get("executable")))


@dataclass
class Interaction:
    program: str
    argv: list[str]
    stdin: str = ""
    cwd: str = ""
    exit_code: int = 0
    events: list[Event] = field(default_factory=list)
    effects: list[Effect] = field(default_factory=list)
    duration: float = 0.0
    match: dict[str, Any] | None = None  # overrides for hand-authored interactions
    fault: str | None = None  # a fault baked into the cassette, e.g. "hang"
    recorded_at: str = ""
    note: str = ""

    def stdout_bytes(self) -> bytes:
        return b"".join(e.data for e in self.events if e.fd == STDOUT)

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "program": self.program,
            "request": {"argv": self.argv, "stdin": self.stdin, "cwd": self.cwd},
            "response": {
                "exit_code": self.exit_code,
                "duration": round(self.duration, 4),
                "events": [e.to_json() for e in self.events],
                "effects": [e.to_json() for e in self.effects],
            },
        }
        for key in ("match", "fault", "recorded_at", "note"):
            if getattr(self, key):
                out[key] = getattr(self, key)
        return out

    @classmethod
    def from_json(cls, raw: dict[str, Any]) -> "Interaction":
        raw = _obj(raw, "interaction")
        if "program" not in raw:
            raise CassetteError("interaction has no `program`")
        req = _obj(raw.get("request", {}), "request")
        resp = _obj(raw.get("response", {}), "response")
        argv = _list(req.get("argv", []), "request.argv")
        for i, arg in enumerate(argv):
            _str(arg, f"request.argv[{i}]")
        exit_code = resp.get("exit_code", 0)
        if isinstance(exit_code, bool) or not isinstance(exit_code, int):
            raise CassetteError(f"response.exit_code must be an integer, got {exit_code!r}")
        match = raw.get("match")
        if match is not None:
            _obj(match, "match")
        fault = raw.get("fault")
        if fault is not None:
            _str(fault, "fault")
        return cls(
            program=_str(raw["program"], "program"),
            argv=argv,
            stdin=_str(req.get("stdin", ""), "request.stdin"),
            cwd=_str(req.get("cwd", ""), "request.cwd"),
            exit_code=exit_code,
            duration=_num(resp.get("duration", 0.0), "response.duration"),
            events=[Event.from_json(e) for e in _list(resp.get("events", []), "response.events")],
            effects=[Effect.from_json(e) for e in _list(resp.get("effects", []), "response.effects")],
            match=match,
            fault=fault,
            recorded_at=_str(raw.get("recorded_at", ""), "recorded_at"),
            note=_str(raw.get("note", ""), "note"),
        )


@dataclass
class Cassette:
    interactions: list[Interaction] = field(default_factory=list)

    @classmethod
    def load(cls, path: str | os.PathLike[str]) -> "Cassette":
        p = Path(path)
        if not p.exists():
            return cls()
        try:
            text = p.read_text(encoding="utf-8")
        except IsADirectoryError:
            raise CassetteError(f"{p}: is a directory, not a cassette file") from None
        except UnicodeDecodeError:
            raise CassetteError(f"{p}: not a cassette (not valid UTF-8 text)") from None
        except OSError as exc:
            raise CassetteError(f"{p}: cannot read cassette ({exc.strerror or exc})") from None
        return cls.parse(text, str(p))

    @classmethod
    def parse(cls, text: str, source: str = "<cassette>") -> "Cassette":
        try:
            raw = json.loads(text)
        except json.JSONDecodeError as exc:
            raise CassetteError(f"{source}: not valid JSON ({exc})") from exc
        if not isinstance(raw, dict):
            raise CassetteError(f"{source}: not a cassette (top level is not an object)")
        version = raw.get("version")
        if version != FORMAT_VERSION:
            raise CassetteError(f"{source}: unsupported cassette version {version!r}")
        items = raw.get("interactions", [])
        if not isinstance(items, list):
            raise CassetteError(f"{source}: `interactions` must be a list, got {type(items).__name__}")
        out: list[Interaction] = []
        for index, item in enumerate(items):
            try:
                out.append(Interaction.from_json(item))
            except CassetteError as exc:
                raise CassetteError(f"{source}: interaction #{index}: {exc}") from None
        return cls(out)

    def to_json(self) -> dict[str, Any]:
        return {
            "version": FORMAT_VERSION,
            "generator": "tapedeck",
            "interactions": [i.to_json() for i in self.interactions],
        }

    def save(self, path: str | os.PathLike[str]) -> None:
        atomic_write_text(Path(path), json.dumps(self.to_json(), indent=2, ensure_ascii=False) + "\n")


def safe_relpath(path: str) -> str:
    """Reject absolute paths and parent traversal so a tampered cassette cannot
    write outside the directory it is replayed into."""
    norm = path.replace("\\", "/")
    parts = [p for p in norm.split("/") if p not in ("", ".")]
    if norm.startswith("/") or (len(norm) > 1 and norm[1] == ":") or ".." in parts or not parts:
        raise CassetteError(f"unsafe effect path {path!r}: must be relative and inside the working directory")
    return "/".join(parts)


def atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.chmod(tmp, 0o644)  # cassettes are meant to be committed; mkstemp defaults to 0600
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


@contextmanager
def locked(path: str | os.PathLike[str]) -> Iterator[None]:
    """Exclusive cross-process lock for read-modify-write of `path`. The lock file lives in
    the temp dir, keyed by the absolute path, so no litter lands next to committed cassettes."""
    key = hashlib.sha256(str(Path(path).resolve()).encode()).hexdigest()[:24]
    lock_path = Path(tempfile.gettempdir()) / f"tapedeck-{key}.lock"
    with open(lock_path, "a+") as fh:
        if fcntl is not None:
            fcntl.flock(fh, fcntl.LOCK_EX)
        try:
            yield
        finally:
            if fcntl is not None:
                fcntl.flock(fh, fcntl.LOCK_UN)

