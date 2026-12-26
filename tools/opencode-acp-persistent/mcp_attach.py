"""MCP server descriptors for ACP session/new|load|resume|fork.

Two attach scenarios:
- stdio: OpenCode launches scripts/verif-mcp (Content-Length MCP).
- http: a local HTTP wrapper around the same stdio server, for
  agents that prefer mcpCapabilities.http.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any


def repo_root_from(here: Path | None = None) -> Path:
    base = here or Path(__file__).resolve().parent
    return base.parents[1]


def stdio_verif_mcp(repo: Path | None = None) -> dict[str, Any]:
    root = Path(repo) if repo is not None else repo_root_from()
    command = root / "scripts" / "verif-mcp"
    return {
        "name": "verif-assistant",
        "command": str(command),
        "args": [],
        "env": [
            {"name": "VERIF_ROOT", "value": str(root)},
            {"name": "PYTHONPATH", "value": str(root / "src")},
        ],
    }


def http_verif_mcp(url: str, headers: list[dict[str, str]] | None = None) -> dict[str, Any]:
    if not url:
        raise ValueError("HTTP MCP url is required")
    return {
        "type": "http",
        "name": "verif-assistant",
        "url": url,
        "headers": list(headers or []),
    }


def mcp_servers_for(mode: str, *, repo: Path | None = None,
                    http_url: str | None = None) -> list[dict[str, Any]]:
    mode = (mode or "off").strip() or "off"
    if mode == "off":
        return []
    if mode == "stdio":
        return [stdio_verif_mcp(repo)]
    if mode == "http":
        if not http_url:
            raise ValueError("http MCP attach requires a url")
        return [http_verif_mcp(http_url)]
    raise ValueError(f"unknown MCP attach mode {mode!r}; expected off|stdio|http")
