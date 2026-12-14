"""Unit tests for GitHubClient auth forwarding, error classification, redirects, and pagination."""

import httpx
import pytest

from github_custom_mcp.auth import GitHubAuthError, current_auth, set_test_auth
from github_custom_mcp.config import ServerConfig
from github_custom_mcp.errors import ToolFailure
from github_custom_mcp.github_client import (
    GitHubClient,
    validate_pull_number,
    validate_ref,
    validate_repo_path,
    validate_segment,
)


def test_input_validators() -> None:
    assert validate_segment("acme-org", "owner") == "acme-org"
    assert validate_ref("feature/review-mcp") == "feature/review-mcp"
    assert validate_repo_path("/src/billing/calc.py") == "src/billing/calc.py"
    assert validate_pull_number(42) == 42

    with pytest.raises(ToolFailure) as exc_bool:
        validate_pull_number(True)  # type: ignore[arg-type]
    assert exc_bool.value.error_code == "invalid_argument"

    for bad_seg in ("", "acme/evil", "..", "a?b"):
        with pytest.raises(ToolFailure):
            validate_segment(bad_seg, "owner")

    for bad_path in ("", "/", "src/../etc/passwd", "a\x00b", "src\\win.py"):
        with pytest.raises(ToolFailure):
            validate_repo_path(bad_path)


async def test_per_request_bearer_and_status_mapping() -> None:
    seen_headers: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_headers.append(dict(request.headers))
        token = request.headers.get("authorization", "")
        path = request.url.path
        if token == "Bearer ghp_bad":
            return httpx.Response(401, json={"message": "Bad credentials"})
        if path == "/repos/acme/denied/pulls/1":
            return httpx.Response(403, json={"message": "Resource not accessible by personal access token"})
        if path == "/repos/acme/throttled/pulls/1":
            return httpx.Response(
                403,
                headers={"X-RateLimit-Remaining": "0", "Retry-After": "15", "X-RateLimit-Reset": "1800000000"},
                json={"message": "API rate limit exceeded"},
            )
        if path == "/repos/acme/missing/pulls/99":
            return httpx.Response(404, json={"message": "Not Found"})
        if path == "/repos/acme/boom/pulls/1":
            return httpx.Response(502, json={"message": "Bad Gateway"})
        if path == "/repos/acme/old/pulls/1":
            return httpx.Response(301, headers={"Location": "http://127.0.0.1:18080/repos/acme/new/pulls/1"})
        if path == "/repos/acme/new/pulls/1":
            return httpx.Response(200, json={"number": 1, "ok": True})
        if path == "/repos/acme/evil/pulls/1":
            return httpx.Response(302, headers={"Location": "https://evil.example.com/steal"})
        return httpx.Response(200, json={"accept": request.headers.get("accept")})

    cfg = ServerConfig(github_api_base="http://127.0.0.1:18080")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=False) as http:
        client = GitHubClient(cfg, http)

        # 401 flags upstream_unauthorized
        async with set_test_auth("ghp_bad"):
            with pytest.raises(GitHubAuthError):
                await client.get_json("/repos/acme/new/pulls/1")
            assert current_auth().upstream_unauthorized is True

        async with set_test_auth("ghp_good"):
            # 403 forbidden
            with pytest.raises(ToolFailure) as exc_403:
                await client.get_json("/repos/acme/denied/pulls/1")
            assert exc_403.value.error_code == "forbidden"
            assert "Forbidden: resource not accessible" in exc_403.value.message

            # 403 rate limited
            with pytest.raises(ToolFailure) as exc_rl:
                await client.get_json("/repos/acme/throttled/pulls/1")
            assert exc_rl.value.error_code == "rate_limited"
            assert exc_rl.value.retryable is True
            assert exc_rl.value.retry_after_seconds == 15
            assert exc_rl.value.rate_limit_reset is not None

            # 404 not found
            with pytest.raises(ToolFailure) as exc_404:
                await client.get_json("/repos/acme/missing/pulls/99")
            assert exc_404.value.error_code == "not_found"

            # 502 upstream error
            with pytest.raises(ToolFailure) as exc_502:
                await client.get_json("/repos/acme/boom/pulls/1")
            assert exc_502.value.error_code == "upstream_error"
            assert exc_502.value.retryable is True

            # Same-origin 301 allowed
            data, _ = await client.get_json("/repos/acme/old/pulls/1")
            assert data == {"number": 1, "ok": True}

            # Cross-origin 302 blocked without forwarding PAT to evil.example.com
            with pytest.raises(ToolFailure) as exc_redir:
                await client.get_json("/repos/acme/evil/pulls/1")
            assert exc_redir.value.error_code == "redirect_blocked"

            # Custom Accept media type
            data_obj, _ = await client.get_json(
                "/repos/acme/new/contents/a.py",
                accept="application/vnd.github.object+json",
            )
            assert data_obj["accept"] == "application/vnd.github.object+json"

    assert all(h.get("host") != "evil.example.com" for h in seen_headers)


async def test_pagination_and_page_cap_truncation() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        page = int(request.url.params.get("page", "1"))
        headers: dict[str, str] = {}
        if page < 4:
            headers["Link"] = (
                f'<http://127.0.0.1:18080/repos/acme/r/pulls/1/files?page={page + 1}>; rel="next"'
            )
        return httpx.Response(200, headers=headers, json=[{"id": page * 10 + 1}, {"id": page * 10 + 2}])

    cfg = ServerConfig(github_api_base="http://127.0.0.1:18080")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=False) as http:
        client = GitHubClient(cfg, http)
        async with set_test_auth("ghp_good"):
            capped = await client.paginate_json_list("/repos/acme/r/pulls/1/files", max_pages=2)
            assert capped.pages_fetched == 2
            assert capped.has_next_after_cap is True
            assert [x["id"] for x in capped.items] == [11, 12, 21, 22]

            full = await client.paginate_json_list("/repos/acme/r/pulls/1/files", max_pages=10)
            assert full.pages_fetched == 4
            assert full.has_next_after_cap is False
            assert len(full.items) == 8
