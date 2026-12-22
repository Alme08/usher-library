"""Unit tests for pure rate-limit policies, client IP extraction, and X-Request-ID."""

from __future__ import annotations

import pytest

from app.domain.rate_limit import (
    MAX_REQUEST_ID_LENGTH,
    RateLimitPolicy,
    build_rate_limit_key,
    compute_retry_after_seconds,
    extract_client_ip,
    resolve_request_id,
)


class TestClientIpExtraction:
    def test_ignores_forwarded_headers_when_proxy_not_trusted(self) -> None:
        ip = extract_client_ip(
            peer_host="127.0.0.1",
            x_forwarded_for="203.0.113.9, 10.0.0.1",
            trust_proxy_headers=False,
        )
        assert ip == "127.0.0.1"

    def test_uses_rightmost_or_forwarded_client_ip_when_proxy_trusted(self) -> None:
        assert (
            extract_client_ip(
                peer_host="172.18.0.2",
                x_forwarded_for="198.51.100.42",
                trust_proxy_headers=True,
            )
            == "198.51.100.42"
        )
        # Takes the leftmost valid IP from a comma-separated proxy chain.
        assert (
            extract_client_ip(
                peer_host="172.18.0.2",
                x_forwarded_for="203.0.113.7, 10.0.0.2",
                trust_proxy_headers=True,
            )
            == "203.0.113.7"
        )

    def test_falls_back_to_peer_host_when_forwarded_header_is_malformed(self) -> None:
        assert (
            extract_client_ip(
                peer_host="172.18.0.2",
                x_forwarded_for="not-an-ip; drop table",
                trust_proxy_headers=True,
            )
            == "172.18.0.2"
        )
        assert (
            extract_client_ip(
                peer_host=None,
                x_forwarded_for=None,
                trust_proxy_headers=False,
            )
            == "unknown"
        )


class TestRateLimitHelpers:
    def test_builds_namespaced_key_and_computes_retry_after_ceiling(self) -> None:
        policy = RateLimitPolicy(scope="auth", limit=20, window_seconds=60)
        assert build_rate_limit_key(policy, "203.0.113.7") == "usher:rl:v1:auth:203.0.113.7"

        assert compute_retry_after_seconds(pttl_ms=1, fallback_window_seconds=60) == 1
        assert compute_retry_after_seconds(pttl_ms=1001, fallback_window_seconds=60) == 2
        assert compute_retry_after_seconds(pttl_ms=60_000, fallback_window_seconds=60) == 60
        assert compute_retry_after_seconds(pttl_ms=-1, fallback_window_seconds=60) == 60


class TestRequestIdSanitization:
    def test_preserves_clean_incoming_request_id(self) -> None:
        assert resolve_request_id("req-abc_123.xyz") == "req-abc_123.xyz"

    @pytest.mark.parametrize(
        "bad",
        [
            None,
            "",
            "   ",
            "id-with-newline\r\nX-Evil: 1",
            "id with spaces",
            "bad/slash",
            "x" * (MAX_REQUEST_ID_LENGTH + 1),
        ],
    )
    def test_generates_fresh_safe_id_when_incoming_header_is_missing_or_unsafe(
        self, bad: str | None
    ) -> None:
        generated = resolve_request_id(bad)
        assert generated != bad
        assert 16 <= len(generated) <= MAX_REQUEST_ID_LENGTH
        assert generated.replace("-", "").isalnum()
