"""Shared interface for finite-state verification models."""
from collections.abc import Callable, Hashable, Iterable
from dataclasses import dataclass


@dataclass(frozen=True)
class Progress:
    """Every reachable trigger state has a path to a goal state."""

    name: str
    trigger: Callable[[Hashable], bool]
    goal: Callable[[Hashable], bool]
    fair_events: tuple[str, ...] = ()


@dataclass(frozen=True)
class Model:
    """One bounded transition system and its verification obligations."""

    name: str
    chapter: str
    bounds: str
    initial: Hashable
    steps: Callable[[Hashable, str], Iterable[tuple[str, Hashable]]]
    violations: Callable[[Hashable, str, Hashable], Iterable[str]]
    goals: dict[str, Callable[[Hashable], bool]]
    mutations: dict[str, str]
    progress: tuple[Progress, ...] = ()
    invariants: Callable[[Hashable], Iterable[str]] | None = None
