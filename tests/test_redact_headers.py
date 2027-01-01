"""Credential shapes 0.2.4 still recorded verbatim: HTTP headers, `curl -u`, `--password` flags,
quoted JSON fields, connection strings, ini/.env files with lowercase names, cookies, SendGrid and
PyPI tokens.

Found by probing 0.2.4 with 15 shapes an agent's tools print (`curl -v`, `docker login`,
`cat ~/.docker/config.json`, a `mysql --password=` call). 13 were recorded in plain text and passed
`tapedeck scan`. Every fixture is assembled at runtime so no credential-shaped literal lives here.
"""

from __future__ import annotations

import json

import pytest

from tapedeck.redact import Redactor, scan_text

V = "hunter2" + "Zq81"  # a value with a digit, 11 chars
B64 = "dXNlcjpw" + "YXNzd29yZDEyMw=="
LONG = "abcd1234" + "efgh5678" + "ijkl9012"


# kind -> (text containing the secret, the secret itself that must disappear)
CASES: dict[str, tuple[str, str]] = {
    "authorization-header": ("Authorization: Basic " + B64, B64),
    "authorization-header-proxy": ("Proxy-Authorization: Basic " + B64, B64),
    "authorization-header-token": ("authorization: token " + LONG, LONG),
    "authorization-header-curl": (f"curl -H 'Authorization: Basic {B64}' https://x.example", B64),
    "secret-header": ("x-api-key: " + LONG, LONG),
    "secret-header-curl": (f'curl -H "X-Api-Key: {LONG}" https://x.example', LONG),
    "cookie-header": ("Cookie: session=" + LONG + "; theme=dark", LONG),
    "set-cookie-header": ("Set-Cookie: sid=" + LONG + "; HttpOnly; Secure", LONG),
    "curl-user": ("curl -u admin:" + V + " https://x.example/api", V),
    "curl-user-long": ("curl -sS --user=admin:" + V + " https://x.example/api", V),
    "secret-flag": ("mysql --password=" + V + " -h db", V),
    "secret-flag-space": ("tool login --token " + V, V),
    "connection-string-azure": ("DefaultEndpointsProtocol=https;AccountName=x;AccountKey=" + LONG + "==;", LONG),
    "connection-string-odbc": ("Server=db;Uid=app;Pwd=" + V + ";Database=x", V),
    "connection-string-url": ("https://x.example/cb?user=a&password=" + V, V),
    "json-secret": ('{"client_secret": "' + LONG + '"}', LONG),
    "json-password": ('{"password":"' + V + '"}', V),
    "json-api-key": ('{"api_key": "' + LONG + '"}', LONG),
    "json-camel": ('{"accessToken": "' + LONG + '"}', LONG),
    "docker-auth": ('{"auths":{"ghcr.io":{"auth":"' + B64 + '"}}}', B64),
    "ini-secret": ("[default]\naws_secret_" + "access_key = " + "wJalrXUtnFEMI/K7MDENG/" + "bPxRf" + "iCYEXAMPLE", "wJalrXUtnFEMI/K7MDENG/"),
    "ini-env": ("db_password=" + V, V),
    "sendgrid-key": ("SG." + "a" * 22 + "." + "b" * 43, "a" * 22),
    "pypi-token": ("pypi-AgE" + "A" * 70, "A" * 70),
}


@pytest.mark.parametrize("name", sorted(CASES))
def test_redactor_removes_the_secret(name: str) -> None:
    text, secret = CASES[name]
    out = Redactor(env={}, home="/nonexistent", user="").text(text)
    assert secret not in out, out
    assert "<redacted:" in out


@pytest.mark.parametrize("name", sorted(CASES))
def test_scan_finds_the_secret_and_never_echoes_it(name: str) -> None:
    """`scan` reads the cassette as JSON, so quotes arrive escaped: the patterns must cope."""
    text, secret = CASES[name]
    findings = scan_text(json.dumps({"stdout": text}), "tape#0")
    assert findings, f"{name}: scan found nothing"
    for f in findings:
        assert secret not in f.excerpt


def test_redacted_header_keeps_its_name_so_the_tape_still_reads() -> None:
    out = Redactor(env={}, home="/nonexistent", user="").text("Authorization: Basic " + B64 + "\nAccept: */*")
    assert out.startswith("Authorization: Basic <redacted:") and out.endswith("Accept: */*")


def test_curl_user_keeps_the_user_name() -> None:
    out = Redactor(env={}, home="/nonexistent", user="").text("curl -u admin:" + V + " https://x.example")
    assert "admin:<redacted:" in out and out.endswith("https://x.example")


@pytest.mark.parametrize(
    "benign",
    [
        "docker run -u root:root alpine id",
        "docker exec --user 1000:1000 c sh",
        "Authorization: Bearer <redacted:bearer-token>",
        "Authorization: Basic <redacted:authorization-header>",
        "the Authorization header is required",
        "cookie: see the docs for details",
        "Cookie: <redacted:cookie-header>",
        "x-api-key: $API_KEY",
        "x-api-key: ${API_KEY}",
        "mysql --password-stdin -h db",
        "docker login --password-stdin",
        "tool --token-file /run/token",
        "tool --token $TOKEN",
        "tool --password <prompt>",
        "Password=",
        "Password=$DB_PASSWORD;",
        "tokenizer = tiktoken_cl100k_base",
        "max_tokens = 100000",
        "token = get_token()",
        "api_key = os.environ['API_KEY']",
        "password = input_password",
        "token_count=1234567890",
        '{"max_tokens": "4096000000"}',
        '{"tokenizer": "gpt-4o-mini-tokenizer"}',
        '{"password": "<redacted:json-secret>"}',
        '{"password": "short"}',
        '{"author": "somebody-with-a-long-name"}',
        '{"type": "string", "description": "the API token"}',
        '{"env_http_headers": {"X-Api-Key": "ACME_DOCS_X_API_KEY"}}',
        '{"token": "GITHUB_TOKEN_FOR_CI"}',
        "SGD.1234567890 is the price in Singapore dollars",
        "pypi-compatible index at https://pypi.org/simple",
    ],
)
def test_benign_text_is_left_alone(benign: str) -> None:
    assert Redactor(env={}, home="/nonexistent", user="").text(benign) == benign
    assert scan_text(json.dumps({"stdout": benign}), "tape#0") == []


def test_redaction_is_idempotent_and_scan_passes_a_redacted_tape() -> None:
    r = Redactor(env={}, home="/nonexistent", user="")
    once = r.text("\n".join(t for t, _ in CASES.values()))
    assert r.text(once) == once
    assert scan_text(json.dumps({"stdout": once}), "tape#0") == []
