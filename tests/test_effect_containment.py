"""Replayed file effects must stay inside the replay directory.

`apply_effects` compared `str(parent.resolve()).startswith(str(base))`, a string-prefix test:
with base `proj`, a symlink in it pointing at the sibling `proj-evil` resolved to a string
that starts with `proj`, so a cassette effect wrote outside the working directory.
Found by reading mattpocock/sandcastle #1946 and #1951 (symlink and path-escape bugs in patch
sync-out and session capture) and trying the same class here.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from tapedeck.cassette import Effect
from tapedeck.snapshot import apply_effects

pytestmark = pytest.mark.skipif(not hasattr(os, "symlink"), reason="needs symlinks")


def _write(path: str) -> Effect:
    return Effect(path=path, op="write", data=b"x")


def test_symlink_to_sibling_with_common_prefix_is_refused(tmp_path: Path) -> None:
    proj, evil = tmp_path / "proj", tmp_path / "proj-evil"
    proj.mkdir()
    evil.mkdir()
    (proj / "link").symlink_to(evil, target_is_directory=True)
    with pytest.raises(PermissionError, match="escapes"):
        apply_effects(proj, [_write("link/pwned.txt")])
    assert list(evil.iterdir()) == []


def test_symlink_to_unrelated_dir_is_refused(tmp_path: Path) -> None:
    proj, other = tmp_path / "proj", tmp_path / "elsewhere"
    proj.mkdir()
    other.mkdir()
    (proj / "link").symlink_to(other, target_is_directory=True)
    with pytest.raises(PermissionError, match="escapes"):
        apply_effects(proj, [_write("link/a.txt")])
    assert list(other.iterdir()) == []


def test_delete_through_escaping_symlink_is_refused(tmp_path: Path) -> None:
    proj, evil = tmp_path / "proj", tmp_path / "proj-evil"
    proj.mkdir()
    evil.mkdir()
    victim = evil / "keep.txt"
    victim.write_text("precious")
    (proj / "link").symlink_to(evil, target_is_directory=True)
    with pytest.raises(PermissionError, match="escapes"):
        apply_effects(proj, [Effect(path="link/keep.txt", op="delete")])
    assert victim.read_text() == "precious"


def test_symlink_inside_the_directory_is_allowed(tmp_path: Path) -> None:
    proj = tmp_path / "proj"
    (proj / "real").mkdir(parents=True)
    (proj / "alias").symlink_to(proj / "real", target_is_directory=True)
    apply_effects(proj, [_write("alias/ok.txt")])
    assert (proj / "real" / "ok.txt").read_text() == "x"


def test_final_component_symlink_is_replaced_not_followed(tmp_path: Path) -> None:
    proj, outside = tmp_path / "proj", tmp_path / "outside.txt"
    proj.mkdir()
    outside.write_text("keep")
    (proj / "f.txt").symlink_to(outside)
    apply_effects(proj, [_write("f.txt")])
    assert outside.read_text() == "keep"
    assert (proj / "f.txt").read_text() == "x" and not (proj / "f.txt").is_symlink()


def test_plain_nested_write_still_works(tmp_path: Path) -> None:
    apply_effects(tmp_path, [_write("a/b/c.txt")])
    assert (tmp_path / "a" / "b" / "c.txt").read_text() == "x"
