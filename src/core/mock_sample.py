"""Comprehensive mock module exercising all 8 symbol kinds, 7 edge kinds, and guards."""

import json
from collections.abc import Callable
from pathlib import Path as FilePath

from pydantic import BaseModel

from core.source import SourceDocument

from .models import EdgeKind

DEFAULT_LIMIT: int = 3


class ItemModel(BaseModel):
    """Pydantic model verifying third-party inheritance and class-body fields."""

    label: str = "item"
    kind: EdgeKind = EdgeKind.CALLS


class BaseRunner:
    """Base runner providing a synchronous ping check."""

    def ping(self) -> int:
        """Return a healthy ping status code."""
        return 1


class SampleRunner(BaseRunner):
    """Concrete runner covering sync/async methods, mutations, errors, and calls."""

    def __init__(self, target: FilePath, extra: dict[str, FilePath] | None = None) -> None:
        """Initialize the runner with a target path, optional mapping, and counters."""
        self.target = target
        self.extra = extra
        self.count: int = 0
        self.items: list[int] = []

    def __call__(self) -> int:
        """Invoke default ping behavior when called as a callable instance."""
        return self.ping()

    def run(self, raw: str, fn: Callable[[int], int]) -> int:
        """Mutate fields, call stdlib/workspace APIs, raise/catch exceptions, and apply fn."""
        self.count += 1
        self.items.append(1)
        self.items[0] = 99
        del self.items[0]
        if self.count > DEFAULT_LIMIT:
            raise ValueError("limit exceeded")
        data = json.loads(raw)
        if not data:
            err = RuntimeError("empty")
            raise err
        doc = SourceDocument.from_text(raw)
        total = len(doc.lines)
        total += fn(1)
        try:
            return total + self.ping()
        except (KeyError, LookupError):
            return 0

    async def fetch(self, raw: str, fn: Callable[[int], int]) -> int:
        """Asynchronously delegate execution to synchronous `run`."""
        return self.run(raw, fn)


def execute(target: FilePath, raw: str, fn: Callable[[int], int]) -> int:
    """Instantiate `SampleRunner`, call the instance directly, and execute one run."""
    runner = SampleRunner(target)
    return runner() + runner.run(raw, fn)


async def execute_async(target: FilePath, raw: str, fn: Callable[[int], int]) -> int:
    """Invoke `execute` via local alias and await `SampleRunner.fetch`."""
    alias = execute
    _ = alias(target, raw, fn)
    return await SampleRunner(target).fetch(raw, fn)
