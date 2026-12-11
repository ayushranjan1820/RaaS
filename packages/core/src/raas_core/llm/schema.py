"""
JSON Schema for structured outputs, derived from Pydantic models.

Both Claude structured outputs (`output_config.format`) and OpenAI strict `json_schema` need a
closed schema: every object has `additionalProperties: false` and lists all its properties as
required (optional values are expressed as `null` unions, never as missing keys). Defaults and
titles are dropped because they are not part of the constraint.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel

_ANNOTATIONS = frozenset({"default", "title"})
# Keys whose value maps *names* to schemas: their keys are data, not schema keywords.
_NAME_MAPS = frozenset({"properties", "$defs", "definitions"})


def _close(node: Any) -> Any:
    if isinstance(node, list):
        return [_close(v) for v in node]
    if not isinstance(node, dict):
        return node
    out: dict[str, Any] = {}
    for key, value in node.items():
        if key in _ANNOTATIONS:
            continue
        if key in _NAME_MAPS and isinstance(value, dict):
            out[key] = {name: _close(sub) for name, sub in value.items()}
        else:
            out[key] = _close(value)
    if out.get("type") == "object" or "properties" in out:
        out["additionalProperties"] = False
        out["required"] = list(out.get("properties", {}))
    return out


def strict_schema(model: type[BaseModel]) -> dict[str, Any]:
    """A closed JSON Schema for `model` (refs kept in `$defs`)."""
    closed: dict[str, Any] = _close(model.model_json_schema())
    return closed
