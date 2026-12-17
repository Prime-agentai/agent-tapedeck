"""Secret shapes that cassettes (meant to be committed) used to carry through unredacted.

Found by probing 0.2.2 with what an agent's tool output really prints: `cat .env`, a clone
URL with a password, a database URL, an `.npmrc`, a JWT in a curl trace. Every fixture is
assembled at runtime so no credential-shaped literal lives in this repo.
"""

from __future__ import annotations

import json

import pytest

from tapedeck.redact import Redactor, scan_text

B64 = "A1b2C3d4E5f6G7h8"


def _jwt() -> str:
    return ".".join(["ey" + "J" + "hbGciOiJIUzI1NiJ9", "ey" + "J" + "zdWIiOiIxMjM0NTY3ODkwIn0", "sig" + B64])


# kind -> (text containing the secret, the secret itself that must disappear)
CASES: dict[str, tuple[str, str]] = {
    "jwt": (f"curl -H 'x-auth: {_jwt()}' https://api.example.com", _jwt()),
    "url-credentials": (
        "postgres://app:" + "hunter2" + B64 + "@db.internal:5432/prod",
        "hunter2" + B64,
    ),
    "url-credentials-https": (
        "git clone https://alice:" + "pw" + B64 + "@github.com/acme/repo.git",
        "pw" + B64,
    ),
    "env-assignment": ("DATABASE_PASSWORD=" + "p4ss" + B64 + "\nDEBUG=1", "p4ss" + B64),
    "env-assignment-export": ("export STRIPE_SECRET=\"" + "v4lue" + B64 + "\"", "v4lue" + B64),
    "stripe-key": ("key " + "sk" + "_live_" + B64 * 2, B64 * 2),
    "npm-auth-token": ("//registry.npmjs.org/:_auth" + "Token=" + "tok" + B64 + "xyz", "tok" + B64 + "xyz"),
    "npm-token": ("npm" + "_" + "a" * 36, "a" * 36),
    "huggingface-token": ("hf" + "_" + B64 * 3, B64 * 3),
    "gitlab-token": ("gl" + "pat-" + B64 + "-" + B64, B64 + "-" + B64),
    "slack-webhook": (
        "POST https://hooks." + "slack.com/services/T" + "0" * 8 + "/B" + "1" * 8 + "/" + B64 * 2,
        B64 * 2,
    ),
}


@pytest.mark.parametrize("name", sorted(CASES))
def test_redactor_removes_the_secret(name: str) -> None:
    text, secret = CASES[name]
    out = Redactor(env={}, home="/nonexistent", user="").text(text)
    assert secret not in out, out
    assert "<redacted:" in out


@pytest.mark.parametrize("name", sorted(CASES))
def test_scan_finds_the_secret_and_never_echoes_it(name: str) -> None:
    text, secret = CASES[name]
    findings = scan_text(json.dumps({"stdout": text}), "tape#0")
    assert findings, f"{name}: scan found nothing"
    for f in findings:
        assert secret not in f.excerpt


def test_env_assignment_keeps_the_name_so_the_tape_still_reads() -> None:
    out = Redactor(env={}, home="/nonexistent", user="").text("API_TOKEN=" + "z" * 20 + "\nHOME=/root")
    assert out.startswith("API_TOKEN=<redacted:") and out.endswith("HOME=/root")


def test_url_credentials_keep_scheme_user_and_host() -> None:
    out = Redactor(env={}, home="/nonexistent", user="").text("https://alice:" + "p" * 12 + "@github.com/acme/x")
    assert out.startswith("https://") and out.endswith("@github.com/acme/x")


@pytest.mark.parametrize(
    "benign",
    [
        "http://localhost:8080/health",
        "http://localhost:8080/a@b",
        "git@github.com:acme/repo.git",
        "https://github.com/acme/repo",
        "TOKEN_COUNT=1234",
        "PASSWORD_FILE=/run/secrets/db",
        "API_TOKEN=$SECRET_FROM_ENV",
        "API_TOKEN=${SECRET_FROM_ENV}",
        "API_TOKEN=<redacted:custom>",
        "SECRET=short",
        "the token expired after 3 retries",
        "sk-learn is a library; hf_hub_download is a function",
        "see eyJ in base64 text only",
    ],
)
def test_benign_text_is_left_alone(benign: str) -> None:
    assert Redactor(env={}, home="/nonexistent", user="").text(benign) == benign
    assert scan_text(json.dumps({"stdout": benign}), "tape#0") == []


def test_redaction_is_idempotent() -> None:
    r = Redactor(env={}, home="/nonexistent", user="")
    once = r.text("\n".join(t for t, _ in CASES.values()))
    assert r.text(once) == once



def test_scan_does_not_flag_what_redaction_already_replaced() -> None:
    r = Redactor(env={}, home="/nonexistent", user="")
    tape = r.text("\n".join(t for t, _ in CASES.values()))
    assert scan_text(json.dumps({"stdout": tape}), "tape#0") == []
