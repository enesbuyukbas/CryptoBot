"""Retry Yahoo outcome coverage locally, without certifying adjusted prices.

This diagnostic does not publish signals, schedule a service or write MongoDB.
Callers re-run it explicitly; per-observation retry dates avoid immediate loops.
"""
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
import requests

from bist_observation import validate_observation, stamp
from bist_session_evidence import audit_session_source


def fetch_minutes(symbol):
    response = requests.get(
        'https://query1.finance.yahoo.com/v8/finance/chart/' + symbol + '.IS',
        params={'interval':'1m', 'range':'5d', 'includePrePost':'true', 'events':'div,splits'},
        headers={'User-Agent':'CryptoBot-local-research/1.0'}, timeout=20)
    response.raise_for_status()
    return response.json()


def retry_coverage(results, *, as_of, previous=None, fetch=fetch_minutes):
    stamp(as_of)
    previous = previous or {}
    assessments = {}
    cache = {}
    rate_limited_until = max([as_of] + [datetime.fromisoformat(r['nextRetryAt'])
        for r in previous.values() if r.get('reason') == 'rate_limited'])
    for result in results:
        observation = result.get('observation')
        if observation is None or observation.get('candidate') is None:
            continue
        validate_observation(observation)
        identifier = observation['observationId']
        old = previous.get(identifier)
        if old and old.get('analysisAt') == observation['analyzedAt'] and datetime.fromisoformat(old['nextRetryAt']) > as_of:
            assessments[identifier] = old
            continue
        start = datetime.fromisoformat(observation['analyzedAt'])
        if start > as_of:
            raise ValueError('Cannot probe before analysis')
        assessment = dict(observationId=identifier, analysisAt=observation['analyzedAt'], attemptedAt=stamp(as_of),
                          nextRetryAt=stamp(as_of+timedelta(minutes=15)),
                          status='unverified', priceBasisVerified=False)
        # The 5d request cannot establish coverage before its requested history.
        if as_of-start > timedelta(days=5):
            assessment['reason'] = 'outside_requested_history'
        elif rate_limited_until > as_of:
            assessment.update(reason='rate_limited', nextRetryAt=stamp(rate_limited_until))
        else:
            try:
                symbol = observation['symbol']
                if symbol not in cache:
                    cache[symbol] = fetch(symbol)
                _, report = audit_session_source(cache[symbol], symbol, '1m',
                    start=start, through=as_of, as_of=as_of, publication_delay=timedelta(minutes=15))
                assessment.update(coverage=report, reason='price_basis_unverified' if report['rangeCoverageComplete']
                                  else 'coverage_unverified', status='awaiting_publication'
                                  if report['coverageStatus']=='awaiting_publication' else 'unverified')
            except requests.HTTPError as exc:
                rate_limited = exc.response is not None and exc.response.status_code == 429
                wait = timedelta(hours=1) if rate_limited else timedelta(minutes=15)
                if rate_limited:
                    retry_after = exc.response.headers.get('Retry-After', '')
                    if retry_after.isdigit():
                        wait = max(wait, timedelta(seconds=int(retry_after)))
                    else:
                        try:
                            wait = max(wait, parsedate_to_datetime(retry_after)-as_of)
                        except (ValueError, TypeError, OverflowError):
                            pass
                    rate_limited_until = as_of + wait
                assessment.update(reason='rate_limited' if rate_limited else 'source_http_error',
                                  nextRetryAt=stamp(as_of+wait))
            except requests.RequestException:
                assessment['reason'] = 'source_connection_error'
            except (ValueError, KeyError, TypeError, IndexError):
                assessment['reason'] = 'source_invalid'
        assessments[identifier] = assessment
    return assessments
