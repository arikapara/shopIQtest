"""Tool scoping: an agent only ever sees the tools it was approved to use.

Every agent gets a ScopedView instead of the raw data source. The view exposes
only the named tools, records every call in a trace, and raises ToolNotAllowed
for anything else (buying, booking, logging in, other data feeds).
"""

from __future__ import annotations

from typing import Any, Iterable


class ToolNotAllowed(PermissionError):
    pass


class ScopedView:
    def __init__(self, source: Any, allowed: Iterable[str], trace: list[dict[str, Any]]):
        object.__setattr__(self, "_source", source)
        object.__setattr__(self, "_allowed", frozenset(allowed))
        object.__setattr__(self, "_trace", trace)

    def __getattr__(self, attr: str):
        allowed = object.__getattribute__(self, "_allowed")
        if attr not in allowed:
            raise ToolNotAllowed(f"this agent may not call '{attr}'")
        source = object.__getattribute__(self, "_source")
        trace = object.__getattribute__(self, "_trace")
        fn = getattr(source, attr)

        async def call(*args: Any, **kwargs: Any) -> Any:
            result = await fn(*args, **kwargs)
            trace.append({
                "step": len(trace) + 1,
                "tool": attr,
                "args": list(args),
                "returned": len(result) if isinstance(result, list) else None,
            })
            return result

        return call
