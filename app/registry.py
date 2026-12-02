"""Typed MCP tool registry.

Tool inputs are declared with ordinary Python annotations. The registry derives
a JSON Schema from those annotations, validates/coerces incoming arguments with
pydantic, executes the tool and normalises the response into a ToolEnvelope
(text summary + structured chart data + provenance).
"""
from __future__ import annotations

import inspect
import time
import traceback
from dataclasses import dataclass, field
from typing import Any, Callable

from pydantic import TypeAdapter, ValidationError

from .config import MODEL_INFO, SERVER_NAME, SERVER_TITLE, SERVER_VERSION, PUBLISHER
from .models import ToolEnvelope


@dataclass
class Tool:
    name: str
    description: str
    fn: Callable[..., Any]
    schema: dict[str, Any]
    tags: tuple[str, ...] = field(default_factory=tuple)
    output_hint: str = "ToolEnvelope"


TOOLS: dict[str, Tool] = {}


def _annotation_schema(annotation: Any) -> dict[str, Any]:
    if annotation is inspect.Parameter.empty:
        return {"type": "string"}
    try:
        schema = TypeAdapter(annotation).json_schema()
    except Exception:
        return {"type": "string"}
    schema.pop("title", None)
    defs = schema.pop("$defs", None)
    if defs:
        ref = schema.get("$ref", "")
        name = ref.rsplit("/", 1)[-1] if ref else ""
        if name and name in defs:
            merged = defs[name]
            merged.pop("title", None)
            schema = merged
    return schema


def _build_schema(fn: Callable[..., Any]) -> dict[str, Any]:
    sig = inspect.signature(fn)
    props: dict[str, Any] = {}
    required: list[str] = []
    for name, p in sig.parameters.items():
        if name in {"self", "cls"}:
            continue
        s = _annotation_schema(p.annotation)
        if p.default is not inspect.Parameter.empty:
            s = {**s, "default": p.default}
        else:
            required.append(name)
        props[name] = s
    return {
        "type": "object",
        "properties": props,
        "required": required,
        "additionalProperties": False,
    }


def tool(name: str, description: str, tags: tuple[str, ...] = ()) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    def deco(fn: Callable[..., Any]) -> Callable[..., Any]:
        if name in TOOLS:
            raise RuntimeError(f"duplicate tool name: {name}")
        TOOLS[name] = Tool(name=name, description=description.strip(), fn=fn,
                           schema=_build_schema(fn), tags=tags)
        return fn

    return deco


def list_tools() -> list[dict[str, Any]]:
    return [{"name": t.name, "description": t.description, "inputSchema": t.schema} for t in TOOLS.values()]


def tool_names() -> list[str]:
    return list(TOOLS.keys())


def tool_catalog() -> list[dict[str, Any]]:
    return [{"name": t.name, "description": t.description, "tags": list(t.tags)} for t in TOOLS.values()]


def _coerce_arguments(tool: Tool, args: dict[str, Any]) -> dict[str, Any]:
    sig = inspect.signature(tool.fn)
    clean: dict[str, Any] = {}
    unknown = [k for k in args if k not in sig.parameters]
    if unknown:
        raise ValueError(f"unknown argument(s) for {tool.name}: {', '.join(unknown)}")
    for pname, p in sig.parameters.items():
        if pname not in args:
            if p.default is inspect.Parameter.empty:
                raise ValueError(f"missing required argument '{pname}'")
            continue
        if p.annotation is inspect.Parameter.empty:
            clean[pname] = args[pname]
            continue
        try:
            clean[pname] = TypeAdapter(p.annotation).validate_python(args[pname])
        except ValidationError as exc:
            raise ValueError(f"invalid argument '{pname}': {exc.errors()[0].get('msg', 'invalid')}") from exc
    return clean


def call_tool(name: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
    started = time.perf_counter()
    tool_obj = TOOLS.get(name)
    if tool_obj is None:
        return ToolEnvelope(ok=False, tool=name, summary=f"Unknown tool: {name}",
                            warnings=["Use tools/list to see the available tools."]).model_dump()
    try:
        kwargs = _coerce_arguments(tool_obj, args or {})
    except ValueError as exc:
        return ToolEnvelope(ok=False, tool=name, summary=str(exc),
                            warnings=["Argument was rejected before execution."]).model_dump()
    try:
        raw = tool_obj.fn(**kwargs)
        env = raw if isinstance(raw, ToolEnvelope) else ToolEnvelope.model_validate(raw)
    except Exception as exc:  # never leak a stack trace or secret to the client
        line = traceback.format_exc().strip().splitlines()[-1]
        return ToolEnvelope(
            ok=False, tool=name,
            summary=f"{name} failed: {type(exc).__name__}: {str(exc)[:400]}",
            warnings=[line[:400], "No result was recorded. Check arguments and try again."],
            metrics={"runtime_s": round(time.perf_counter() - started, 4)},
        ).model_dump()
    env.tool = name
    env.metrics.setdefault("runtime_s", round(time.perf_counter() - started, 4))
    return env.model_dump()


def server_instructions() -> str:
    configured = "configured" if MODEL_INFO["configured"] else "offline fallback"
    return (
        f"{SERVER_TITLE} ({SERVER_NAME} v{SERVER_VERSION}) by {PUBLISHER}. "
        "An energy research lab: Ontario IESO demand, NASA POWER solar/weather, NASA and Sandia "
        "battery evidence, IAEA/NIST atomic and nuclear reference data, ORNL wireless-power "
        "literature, Cirq simulations and a durable Discovery Board. "
        "Recommended flow: get_data_provenance -> a data tool -> an analysis tool -> record_discovery. "
        "Every result carries provenance and labels measured, modeled, forecast or simulated values. "
        f"Hermes (Ollama Cloud) is {configured}. Never invent measurements."
    )
