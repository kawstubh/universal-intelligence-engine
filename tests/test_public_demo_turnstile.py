"""Cloudflare Turnstile verification and replay-protection tests."""
from __future__ import annotations

import logging
from unittest.mock import MagicMock, call, patch
from urllib.parse import parse_qs

import pytest

from universal_intelligence_engine import public_demo


def _cloudflare_response(payload: dict) -> MagicMock:
    response = MagicMock()
    response.__enter__.return_value = response
    response.read.return_value = __import__("json").dumps(payload).encode("utf-8")
    return response


def test_valid_token_is_accepted_and_sent_to_siteverify(monkeypatch):
    monkeypatch.setenv("TURNSTILE_SECRET_KEY", "test-secret")
    with patch.object(
        public_demo.urllib.request,
        "urlopen",
        return_value=_cloudflare_response({"success": True}),
    ) as urlopen:
        assert public_demo._verify_turnstile("valid-test-token-123", "198.51.100.10") is True

    request = urlopen.call_args.args[0]
    submitted = parse_qs(request.data.decode("utf-8"))
    assert submitted == {
        "secret": ["test-secret"],
        "response": ["valid-test-token-123"],
    }
    assert request.full_url == "https://challenges.cloudflare.com/turnstile/v0/siteverify"


def test_invalid_token_is_rejected(monkeypatch):
    monkeypatch.setenv("TURNSTILE_SECRET_KEY", "test-secret")
    with patch.object(
        public_demo.urllib.request,
        "urlopen",
        return_value=_cloudflare_response({
            "success": False,
            "error-codes": ["invalid-input-response"],
        }),
    ):
        assert public_demo._verify_turnstile("invalid-test-token-123", "198.51.100.10") is False


def test_reused_token_is_rejected_by_siteverify(monkeypatch):
    """A token accepted once must not be accepted from a cached local result."""
    monkeypatch.setenv("TURNSTILE_SECRET_KEY", "test-secret")
    token = "single-use-test-token-123"
    with patch.object(
        public_demo.urllib.request,
        "urlopen",
        side_effect=[
            _cloudflare_response({"success": True}),
            _cloudflare_response({
                "success": False,
                "error-codes": ["timeout-or-duplicate"],
            }),
        ],
    ) as urlopen:
        assert public_demo._verify_turnstile(token, "198.51.100.10") is True
        assert public_demo._verify_turnstile(token, "198.51.100.10") is False

    assert urlopen.call_count == 2
    first_request = urlopen.call_args_list[0].args[0]
    second_request = urlopen.call_args_list[1].args[0]
    assert parse_qs(first_request.data.decode())["response"] == [token]
    assert parse_qs(second_request.data.decode())["response"] == [token]


def test_siteverify_error_fails_closed(monkeypatch):
    monkeypatch.setenv("TURNSTILE_SECRET_KEY", "test-secret")
    with patch.object(public_demo.urllib.request, "urlopen", side_effect=TimeoutError):
        assert public_demo._verify_turnstile("valid-looking-token-123", "198.51.100.10") is False


def test_missing_secret_fails_closed(monkeypatch):
    monkeypatch.delenv("TURNSTILE_SECRET_KEY", raising=False)
    assert public_demo._verify_turnstile("valid-looking-token-123", "198.51.100.10") is False


def test_verification_logs_never_include_token_or_secret(monkeypatch, caplog):
    monkeypatch.setenv("TURNSTILE_SECRET_KEY", "do-not-log-secret")
    token = "do-not-log-token-123"
    with patch.object(
        public_demo.urllib.request,
        "urlopen",
        return_value=_cloudflare_response({
            "success": False,
            "error-codes": ["invalid-input-response"],
        }),
    ):
        with caplog.at_level(logging.INFO, logger="uie.public_demo"):
            assert public_demo._verify_turnstile(token, "198.51.100.10") is False

    assert token not in caplog.text
    assert "do-not-log-secret" not in caplog.text
    assert "invalid-input-response" in caplog.text
