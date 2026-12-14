"""Unit tests for ServerConfig and CLI argument parsing."""

import pytest

from github_custom_mcp.config import (
    DEFAULT_MAX_CHARS,
    MAX_MAX_CHARS,
    MIN_MAX_CHARS,
    ServerConfig,
)


def test_defaults_when_env_and_args_empty() -> None:
    cfg = ServerConfig.from_env_and_args(argv=[], env={})
    assert cfg.github_api_base == "https://api.github.com"
    assert cfg.host == "127.0.0.1"
    assert cfg.port == 8765
    assert cfg.timeout == 25.0
    assert cfg.cache_max_entries == 256
    assert cfg.cache_max_bytes == 33_554_432
    assert cfg.cache_ttl_seconds == 300.0
    assert cfg.max_file_bytes == 2_097_152
    assert cfg.max_scan_pages == 30
    assert cfg.default_max_chars == DEFAULT_MAX_CHARS


def test_env_overrides_and_url_normalization() -> None:
    env = {
        "GITHUB_API_BASE": "http://127.0.0.1:18080/api/v3/",
        "GITHUB_REVIEW_MCP_HOST": "0.0.0.0",
        "GITHUB_REVIEW_MCP_PORT": "9001",
        "GITHUB_REVIEW_MCP_TIMEOUT": "12.5",
        "GITHUB_REVIEW_MCP_CACHE_MAX_ENTRIES": "64",
        "GITHUB_REVIEW_MCP_CACHE_MAX_BYTES": "8388608",
        "GITHUB_REVIEW_MCP_CACHE_TTL_SECONDS": "60",
        "GITHUB_REVIEW_MCP_MAX_FILE_BYTES": "1048576",
        "GITHUB_REVIEW_MCP_MAX_SCAN_PAGES": "15",
        "GITHUB_REVIEW_MCP_MAX_CHARS": "14000",
    }
    cfg = ServerConfig.from_env_and_args(argv=[], env=env)
    assert cfg.github_api_base == "http://127.0.0.1:18080/api/v3"
    assert cfg.host == "0.0.0.0"
    assert cfg.port == 9001
    assert cfg.timeout == 12.5
    assert cfg.cache_max_entries == 64
    assert cfg.cache_max_bytes == 8_388_608
    assert cfg.cache_ttl_seconds == 60.0
    assert cfg.max_file_bytes == 1_048_576
    assert cfg.max_scan_pages == 15
    assert cfg.default_max_chars == 14000


def test_cli_flags_override_env_and_clamp_max_chars() -> None:
    env = {
        "GITHUB_API_BASE": "https://ghe.example.com/api/v3",
        "GITHUB_REVIEW_MCP_PORT": "9001",
        "GITHUB_REVIEW_MCP_MAX_CHARS": "99999",
    }
    cfg = ServerConfig.from_env_and_args(
        argv=[
            "--github-api-base",
            "http://localhost:18080/",
            "--host",
            "127.0.0.1",
            "--port",
            "8777",
            "--cache-max-entries",
            "8",
        ],
        env=env,
    )
    assert cfg.github_api_base == "http://localhost:18080"
    assert cfg.port == 8777
    assert cfg.cache_max_entries == 8
    assert cfg.default_max_chars == MAX_MAX_CHARS

    cfg_low = ServerConfig.from_env_and_args(argv=["--max-chars", "200"], env={})
    assert cfg_low.default_max_chars == MIN_MAX_CHARS


@pytest.mark.parametrize(
    ("argv", "env"),
    [
        (["--github-api-base", "ftp://api.github.com"], {}),
        (["--github-api-base", "https://token@api.github.com"], {}),
        (["--github-api-base", "https://api.github.com?foo=1"], {}),
        (["--port", "0"], {}),
        (["--port", "70000"], {}),
        (["--timeout", "0"], {}),
        (["--cache-max-entries", "0"], {}),
        (["--cache-max-bytes", "512"], {}),
        (["--cache-ttl-seconds", "-1"], {}),
        (["--max-file-bytes", "100"], {}),
        (["--max-scan-pages", "0"], {}),
        ([], {"GITHUB_REVIEW_MCP_PORT": "not-an-int"}),
    ],
)
def test_invalid_values_raise_value_error(argv: list[str], env: dict[str, str]) -> None:
    with pytest.raises(ValueError):
        ServerConfig.from_env_and_args(argv=argv, env=env)


def test_cli_main_invokes_uvicorn_with_parsed_config(monkeypatch: pytest.MonkeyPatch) -> None:
    called: dict[str, object] = {}

    def fake_run(app: object, *, host: str, port: int, access_log: bool) -> None:
        called["app"] = app
        called["host"] = host
        called["port"] = port
        called["access_log"] = access_log

    import uvicorn

    from github_custom_mcp.cli import main

    monkeypatch.setattr(uvicorn, "run", fake_run)
    main(["--host", "127.0.0.1", "--port", "8899", "--github-api-base", "http://127.0.0.1:18080"])
    assert called["host"] == "127.0.0.1"
    assert called["port"] == 8899
    assert called["access_log"] is False
    assert called["app"] is not None
