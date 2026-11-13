"""Tool registry. Each tool is a plain function plus a JSON schema and a risk level.

risk:
  "safe"     - runs immediately (read-only or harmless)
  "confirm"  - JARVIS must ask the user before running it
A tool may also provide `risk_fn(args) -> str` to decide per call (e.g. overwrite vs new file).
"""
from __future__ import annotations

import json
import traceback
from dataclasses import dataclass
from typing import Any, Callable


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict
    func: Callable[..., Any]
    risk: str = "safe"
    risk_fn: Callable[[dict], str] | None = None
    category: str = "general"

    def risk_for(self, args: dict) -> str:
        return self.risk_fn(args) if self.risk_fn else self.risk

    def schema(self) -> dict:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


class Registry:
    def __init__(self) -> None:
        self.tools: dict[str, Tool] = {}

    def add(self, tool: Tool) -> None:
        self.tools[tool.name] = tool

    def tool(
        self,
        name: str,
        description: str,
        params: dict[str, dict] | None = None,
        required: list[str] | None = None,
        risk: str = "safe",
        risk_fn: Callable[[dict], str] | None = None,
        category: str = "general",
    ):
        def deco(fn):
            self.add(
                Tool(
                    name=name,
                    description=description,
                    parameters={
                        "type": "object",
                        "properties": params or {},
                        "required": required or [],
                    },
                    func=fn,
                    risk=risk,
                    risk_fn=risk_fn,
                    category=category,
                )
            )
            return fn

        return deco

    def schemas(self, names: list[str] | None = None) -> list[dict]:
        return [t.schema() for n, t in self.tools.items() if names is None or n in names]

    def run(self, name: str, args: dict) -> str:
        tool = self.tools.get(name)
        if not tool:
            return f"ERROR: unknown tool '{name}'"
        # Models sometimes add arguments a tool doesn't take; drop them rather than fail the step.
        known = tool.parameters.get("properties", {})
        args = {k: v for k, v in args.items() if k in known}
        try:
            result = tool.func(**args)
        except TypeError as e:
            return f"ERROR: bad arguments for {name}: {e}"
        except Exception as e:  # noqa: BLE001 - tool errors are reported back to the model
            return f"ERROR: {type(e).__name__}: {e}\n{traceback.format_exc(limit=2)}"
        if isinstance(result, str):
            out = result
        else:
            out = json.dumps(result, ensure_ascii=False, default=str, separators=(",", ":"))  # compact = fewer tokens
        return out if len(out) <= 8000 else out[:8000] + "\n...[truncated]"


registry = Registry()


def S(desc: str, type_: str = "string", **extra) -> dict:
    """Shorthand for a parameter schema."""
    return {"type": type_, "description": desc, **extra}
