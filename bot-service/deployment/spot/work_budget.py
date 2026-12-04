"""Cooperative run deadline shared by workers; never pretends to kill threads."""
from contextlib import contextmanager
from contextvars import ContextVar
import math
import threading
import time

import pymongo

_current = ContextVar('bot_work_budget', default=None)


class DeadlineExceeded(TimeoutError):
    pass


class WorkBudget:
    def __init__(self, seconds, *, clock=time.monotonic, sleep=time.sleep):
        if not math.isfinite(seconds) or seconds < 0:
            raise ValueError('Invalid time budget')
        self.clock, self.sleep = clock, sleep
        self.end = clock() + seconds
        self.cancelled = threading.Event()
        self.lock = threading.Lock()
        self.retry_at = 0.0
        self.parent = None

    def child(self, seconds):
        """Limit a phase without losing the invocation's provider cooldown."""
        child = WorkBudget(min(seconds, self.remaining()), clock=self.clock, sleep=self.sleep)
        child.parent = self
        return child

    def remaining(self):
        own = max(0.0, self.end - self.clock()) if not self.cancelled.is_set() else 0.0
        return min(own, self.parent.remaining()) if self.parent else own

    def check(self, reserve=0):
        if self.remaining() <= reserve:
            raise DeadlineExceeded('Run budget exhausted')

    def pause(self, seconds):
        self.check(seconds)
        self.sleep(seconds)
        self.check()

    def throttle(self, seconds):
        if self.parent:
            return self.parent.throttle(seconds)
        with self.lock:
            self.retry_at = max(self.retry_at, self.clock() + seconds)

    def wait_for_provider(self):
        shared = self
        while shared.parent:
            shared = shared.parent
        while True:
            with shared.lock:
                delay = max(0.0, shared.retry_at - self.clock())
            if not delay:
                break
            self.pause(delay)
        self.check()

    @contextmanager
    def activate(self):
        self.check()
        token = _current.set(self)
        try:
            with pymongo.timeout(self.remaining()):
                yield self
        finally:
            _current.reset(token)


def current_budget():
    return _current.get()


def checkpoint():
    budget = current_budget()
    if budget is not None:
        budget.check()
