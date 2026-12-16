"""A research cell runs only inside the admitted caller's sandbox, without a context or caller globals."""

from __future__ import annotations

import json
from collections.abc import Callable
from functools import lru_cache
from typing import Any

from rrotor.result import Result


@lru_cache(maxsize=128)
def _compiled(body: str, function: str) -> Callable[..., Result]:
    builtins = {
        fn.__name__: fn for fn in (len, min, max, sum, abs, sorted, list, dict, isinstance, any, bool, int, ValueError)
    }
    scope: dict[str, Any] = {"__builtins__": builtins, "Result": Result}
    exec(body, scope)  # noqa: S102  (only the locked-down worker executes program source)
    return scope[function]  # type: ignore[no-any-return]


def apply(body: str, function: str, inputs: dict[str, Any]) -> dict[str, Any]:
    try:
        result = _compiled(body, function)(None, json.loads(json.dumps(inputs)))
        if isinstance(result, Result) and result.status == "done":
            json.dumps(result.data)
            return result.to_json()
    except Exception:  # noqa: BLE001
        return Result.failed(function, "The pure cell failed.").to_json()
    return Result.failed(function, "A pure cell did not return JSON data.").to_json()
