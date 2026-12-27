"""Shared helpers for ue-buttons 2.0 MCP tool definitions."""
import json
from typing import Annotated

from pydantic import Field


def tag(typ, desc: str):
    return Annotated[typ, Field(description=desc)]


def unknown(tool: str, arg: str, val: str, valid: list) -> str:
    return f"{tool}: unknown {arg}={val!r}. Valid: {', '.join(valid)}"


def pretty(data) -> str:
    return json.dumps(data, indent=2, ensure_ascii=False, default=str)


def fmt_notes(res: dict) -> list[str]:
    notes = res.get("notes") or []
    return [f"  note: {n}" for n in notes]
