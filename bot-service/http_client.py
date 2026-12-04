"""Bounded GET retries with shared run-level 429/418 cooldown."""
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import math
import requests

from work_budget import WorkBudget, current_budget, DeadlineExceeded


class UpstreamError(RuntimeError):
    def __init__(self, message='', *, reason=None):
        super().__init__(message)
        self.reason = reason


def retry_after(value, fallback):
    try:
        seconds = float(value)
    except (ValueError, TypeError):
        try:
            seconds = (parsedate_to_datetime(value) - datetime.now(timezone.utc)).total_seconds()
        except (ValueError, TypeError, OverflowError):
            return fallback
    return max(0., seconds) if math.isfinite(seconds) else fallback


def get(url, *, params=None, timeout=10, attempts=3, retry_delay=2, headers=None):
    budget = current_budget() or WorkBudget(attempts * (timeout + retry_delay) + 1)
    failure_reason = 'provider_error'
    for attempt in range(attempts):
        budget.wait_for_provider()
        response = None
        delay = retry_delay * 2 ** attempt
        try:
            # Both phases fit the remaining budget. Requests read timeout is
            # an inactivity limit, not a hard total wall-clock cancellation.
            remaining = budget.remaining()
            request_timeout = (min(3., remaining / 2), min(timeout, remaining / 2))
            response = requests.get(url, params=params, timeout=request_timeout,
                                    **({'headers': headers} if headers else {}))
            code = response.status_code
            failure_reason = 'provider_error'
            if code in (418, 429):
                delay = retry_after(response.headers.get('Retry-After'), delay)
                budget.throttle(delay)
            elif isinstance(code, int) and 400 <= code < 500:
                raise UpstreamError(f'HTTP {code}')
            elif not isinstance(code, int) or code < 500:
                response.raise_for_status()
                budget.check()
                return response
        except DeadlineExceeded:
            if response is not None:
                response.close()
            raise
        except requests.Timeout:
            failure_reason = 'provider_timeout'
        except requests.ConnectionError:
            failure_reason = 'provider_error'
        except requests.RequestException as exc:
            raise UpstreamError(type(exc).__name__) from exc
        finally:
            if response is not None and (isinstance(response.status_code, int) and response.status_code >= 400):
                response.close()
        if attempt == attempts - 1:
            break
        if response is None or response.status_code not in (418, 429):
            budget.pause(delay)
    raise UpstreamError('HTTP retry limit reached', reason=failure_reason)
