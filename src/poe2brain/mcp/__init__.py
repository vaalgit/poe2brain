# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

from typing import Any

from poe2brain.mcp.common import get_mcp_server, main

__all__ = ["get_mcp_server", "main"]


def __getattr__(name: str) -> Any:
    if name == "_MCP_TOOL_REGISTRY":
        from poe2brain.mcp.common import full_registry

        return full_registry()
    if name == "mcp":
        return get_mcp_server()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
