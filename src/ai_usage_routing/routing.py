"""Admit work only when fresh author and reviewer capacity remains above reserve."""

from __future__ import annotations

import threading
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Protocol


class AdmissionError(RuntimeError):
    pass


@dataclass(frozen=True)
class Usage:
    provider: str
    captured_at: datetime
    percent_used: float | None
    available: bool
    reset_at: datetime | None


@dataclass(frozen=True)
class Policy:
    reserve_percent: dict[str, float]
    max_observation_age: timedelta
    author_order: tuple[str, ...]
    reviewer_for: dict[str, str]
    concurrent_limit: dict[str, int]

    def validate(self) -> None:
        providers = set(self.author_order)
        if not providers or set(self.reserve_percent) != providers:
            raise AdmissionError("policy provider sets do not match")
        if set(self.concurrent_limit) != providers or set(self.reviewer_for) != providers:
            raise AdmissionError("policy capacity and review sets do not match")
        if not set(self.reviewer_for.values()).issubset(providers):
            raise AdmissionError("review policy names an unknown provider")
        if any(self.reviewer_for[name] == name for name in providers):
            raise AdmissionError("review provider must differ from author provider")
        if self.max_observation_age <= timedelta(0):
            raise AdmissionError("observation age must be positive")
        if any(value < 0 or value >= 100 for value in self.reserve_percent.values()):
            raise AdmissionError("reserve percentage is invalid")
        if any(value < 1 for value in self.concurrent_limit.values()):
            raise AdmissionError("concurrent limit is invalid")


class ReservationLedger:
    """Atomically bind one task to author and reviewer slots before dispatch."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._tasks: dict[str, tuple[str, str]] = {}
        self._active: dict[str, int] = {}

    def reserve(self, task_id: str, author: str, reviewer: str, policy: Policy) -> None:
        if not task_id or any(character.isspace() for character in task_id):
            raise AdmissionError("task identifier must be one token")
        with self._lock:
            if task_id in self._tasks:
                raise AdmissionError("task is already reserved")
            for provider in (author, reviewer):
                if self._active.get(provider, 0) >= policy.concurrent_limit[provider]:
                    raise AdmissionError("provider concurrent limit is reached")
            self._tasks[task_id] = (author, reviewer)
            self._active[author] = self._active.get(author, 0) + 1
            self._active[reviewer] = self._active.get(reviewer, 0) + 1

    def release(self, task_id: str) -> None:
        with self._lock:
            pair = self._tasks.pop(task_id, None)
            if pair is None:
                return
            for provider in pair:
                self._active[provider] -= 1

    def accounting(self) -> dict[str, int]:
        with self._lock:
            return dict(self._active)


class Dispatcher(Protocol):
    def dispatch(self, provider: str, task_id: str) -> None: ...


def _usable(observation: Usage | None, policy: Policy, now: datetime) -> bool:
    if observation is None or not observation.available or observation.percent_used is None:
        return False
    if observation.provider not in policy.reserve_percent:
        return False
    if (observation.captured_at.tzinfo is None or
            observation.captured_at.utcoffset() is None or
            observation.reset_at is None or observation.reset_at.tzinfo is None or
            observation.reset_at.utcoffset() is None):
        return False
    captured = observation.captured_at.astimezone(timezone.utc)
    reset = observation.reset_at.astimezone(timezone.utc)
    if now - captured > policy.max_observation_age or captured > now + timedelta(minutes=5):
        return False
    if reset <= now:
        return False
    if not 0 <= observation.percent_used <= 100:
        return False
    return observation.percent_used < 100 - policy.reserve_percent[observation.provider]


def choose_provider(
    task_id: str,
    observations: dict[str, Usage],
    policy: Policy,
    ledger: ReservationLedger,
    now: datetime | None = None,
) -> tuple[str, str]:
    policy.validate()
    instant = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    for author in policy.author_order:
        reviewer = policy.reviewer_for[author]
        if not _usable(observations.get(author), policy, instant):
            continue
        if not _usable(observations.get(reviewer), policy, instant):
            continue
        try:
            ledger.reserve(task_id, author, reviewer, policy)
        except AdmissionError:
            continue
        return author, reviewer
    raise AdmissionError("no provider pair has fresh capacity above reserve")


def route_and_dispatch(
    task_id: str,
    observations: dict[str, Usage],
    policy: Policy,
    ledger: ReservationLedger,
    dispatcher: Dispatcher,
    now: datetime | None = None,
) -> tuple[str, str]:
    """Reserve both providers and dispatch once, with no hidden fallback path."""
    author, reviewer = choose_provider(task_id, observations, policy, ledger, now)
    try:
        dispatcher.dispatch(author, task_id)
    except Exception as exc:
        ledger.release(task_id)
        raise AdmissionError("selected provider dispatch failed; reservation released") from exc
    return author, reviewer


def metrics(ledger: ReservationLedger) -> str:
    rows = ["ai_usage_active{provider=\"%s\"} %d" % pair
            for pair in sorted(ledger.accounting().items())]
    return "\n".join(rows) + ("\n" if rows else "")
