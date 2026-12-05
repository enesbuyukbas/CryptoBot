"""Pure v1 contract invariants. No config, environment, network or DB imports."""
from datetime import datetime, timedelta
from hashlib import sha256
import json
import math
import re
from market_contract import ENTRY_SOURCES

VALIDITY = {"15m": 14400, "1h": 86400, "4h": 345600, "1d": 1209600}
CANDLE_SECONDS = {'15m': 900, '1h': 3600, '4h': 14400, '1d': 86400}

def require_fresh_analysis(timeframe, candle_closed_at, as_of):
    age = utc(as_of) - utc(candle_closed_at)
    require(timedelta(0) <= age <= timedelta(seconds=CANDLE_SECONDS[timeframe]),
            'Analysis candle is stale or unfinished')


RETENTION_DAYS = {"15m": 3, "1h": 7, "4h": 15, "1d": 30}
EXPIRED_RETENTION_DAYS = 0
# Small replay receipts outlive the discarded signal; keep their existing day.
EXPIRED_REPLAY_RETENTION_DAYS = 1


def retention_days(timeframe, status):
    return EXPIRED_RETENTION_DAYS if status == 'expired' else RETENTION_DAYS[timeframe]


TERMINAL = {"tp_hit", "sl_hit", "superseded", "expired", "ambiguous"}
IMMUTABLE = ("schemaVersion", "signalId", "venue", "market", "symbol", "timeframe",
             "direction", "scenario", "strategy", "entry", "publishedAt", "validUntil",
             "evaluationVersion")


class ContractError(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise ContractError(message)


def utc(value):
    require(isinstance(value, str) and re.fullmatch(
        r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z", value), "Expected UTC milliseconds")
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ContractError("Invalid UTC timestamp") from exc


def canonical(value):
    try:
        return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    except (ValueError, TypeError) as exc:
        raise ContractError("Contract must contain finite JSON values") from exc


def digest(value):
    return sha256(canonical(value).encode("utf-8")).hexdigest()


def scope_key(contract):
    return digest([contract[k] for k in ("venue", "market", "symbol", "timeframe")] + [contract["strategy"]["id"]])


def observation_id(contract, observation):
    return "obs_" + digest([contract[k] for k in ("venue", "market", "symbol", "timeframe")] +
                           [observation["candleClosedAt"], contract["strategy"]["id"], contract["strategy"]["version"]])


def evidence_fingerprint(observation):
    # A retry may be analyzed later; its candle evidence must remain identical.
    return digest({k: v for k, v in observation.items() if k != "analyzedAt"})


def fields(value, expected):
    require(isinstance(value, dict) and set(value) == set(expected.split()), "Unexpected or missing contract fields")


def number(value, *, positive=False):
    require(type(value) in (int, float) and math.isfinite(value), "Expected finite number")
    require(not positive or value > 0, "Expected positive number")


def validate_contract(c):
    canonical(c)
    fields(c, "schemaVersion signalId venue market symbol timeframe direction scenario strategy entry latestObservation publishedAt validUntil status endedAt resolvedAt retentionUntil evaluationVersion coverage outcome")
    require(type(c["schemaVersion"]) is int and c["schemaVersion"] == 1, "Unsupported schema version")
    require(isinstance(c["signalId"], str) and re.fullmatch("[a-f0-9]{24}", c["signalId"]), "Invalid signalId")
    require(c["venue"] == "binance" and isinstance(c["market"], str) and c["market"] in ENTRY_SOURCES, "Unsupported market")
    # Preserve Binance's exact symbol for routing and identity hashing. CJK
    # Unified Ideographs + Extension A cover its Chinese-named instruments.
    require(isinstance(c["symbol"], str) and re.fullmatch(r"[A-Z0-9\u3400-\u4DBF\u4E00-\u9FFF]+USDT", c["symbol"]), "Invalid symbol")
    require(c["timeframe"] in VALIDITY and c["direction"] in ("BUY", "SELL"), "Invalid timeframe/direction")
    require(c["scenario"] == ("theoretical_long" if c["direction"] == "BUY" else "theoretical_short"), "Invalid scenario")
    strategy = c["strategy"]
    fields(strategy, "id version implementationRevision indicatorRuntime parameters")
    for key in ("id", "version", "indicatorRuntime"):
        require(isinstance(strategy[key], str) and bool(strategy[key]), "Missing strategy identity")
    require(isinstance(strategy["implementationRevision"], str) and re.fullmatch("[a-f0-9]{40}", strategy["implementationRevision"]), "Invalid implementation revision")
    require(isinstance(strategy["parameters"], dict) and bool(strategy["parameters"]), "Missing strategy parameters")
    for value in strategy["parameters"].values():
        number(value)
    require(isinstance(c["evaluationVersion"], str) and bool(c["evaluationVersion"]), "Missing evaluation version")
    entry = c["entry"]
    fields(entry, "price observedAt source analysis levels")
    number(entry["price"], positive=True)
    require(entry["source"] == ENTRY_SOURCES[c['market']], "Invalid entry source for market")
    for obs in (entry["analysis"], c["latestObservation"]):
        fields(obs, "observationId candleClosedAt analyzedAt candleClosePrice direction strength reasons indicators")
        require(obs["observationId"] == observation_id(c, obs), "Invalid observation identity")
        require(obs["direction"] == c["direction"], "Observation direction mismatch")
        require(utc(obs["analyzedAt"]) >= utc(obs["candleClosedAt"]), "Analysis before candle close")
        number(obs["candleClosePrice"], positive=True)
        require(type(obs["strength"]) is int and 0 <= obs["strength"] <= 100, "Invalid strength")
        require(isinstance(obs["reasons"], list) and all(isinstance(r, str) and r for r in obs["reasons"]), "Invalid reasons")
        indicators = obs["indicators"]
        fields(indicators, "ema20 ema50 ema200 rsi atr adx plusDi minusDi roc macd macdSignal volume volumeRatio")
        for key, value in indicators.items():
            number(value, positive=key in ("ema20", "ema50", "ema200", "atr"))
        require(all(0 <= indicators[k] <= 100 for k in ("rsi", "adx")), "Invalid bounded indicator")
        require(all(indicators[k] >= 0 for k in ("plusDi", "minusDi", "volume", "volumeRatio")), "Negative indicator")
    start, deadline = utc(entry["observedAt"]), utc(c["validUntil"])
    require(start >= utc(entry["analysis"]["analyzedAt"]), "Quote before analysis")
    require(start <= utc(c["publishedAt"]) < deadline, "Publication outside validity")
    require(deadline - start == timedelta(seconds=VALIDITY[c["timeframe"]]), "Invalid validity deadline")
    require(c["latestObservation"]["candleClosedAt"] >= entry["analysis"]["candleClosedAt"], "Observation regressed")
    require(utc(c["latestObservation"]["analyzedAt"]) < deadline, "Observation after expiry")
    levels = entry["levels"]
    fields(levels, "stopLoss targetPrice riskReward riskAmount rewardAmount")
    for value in levels.values():
        number(value, positive=True)
    sl, price, tp = levels["stopLoss"], entry["price"], levels["targetPrice"]
    require(sl < price < tp if c["direction"] == "BUY" else tp < price < sl, "Invalid level order")
    require(levels["riskAmount"] == round(abs(price - sl), 8) and levels["rewardAmount"] == round(abs(tp - price), 8), "Inconsistent amounts")
    require(levels["riskReward"] == round(levels["rewardAmount"] / levels["riskAmount"], 2), "Inconsistent risk reward")
    coverage = c["coverage"]
    fields(coverage, "status from checkedThrough gaps")
    require(coverage["from"] == entry["observedAt"], "Invalid coverage start")
    require(coverage["status"] in ("pending", "complete", "gap", "awaiting_close") and isinstance(coverage["gaps"], list), "Invalid coverage")
    through = utc(coverage["checkedThrough"]) if coverage["checkedThrough"] else None
    require(through is None or start <= through <= deadline, "Invalid checkpoint")
    if coverage["status"] == "pending":
        require(through is None and not coverage["gaps"], "Invalid pending coverage")
    elif coverage["status"] in ("complete", "awaiting_close"):
        require(through is not None and not coverage["gaps"], "Incomplete history")
        if coverage["status"] == "awaiting_close":
            require(c['market'] in ('spot', 'usdt_perpetual') and c['status'] == 'open', 'Invalid close wait')
    else:
        require(bool(coverage["gaps"]), "Missing gap intervals")
    cursor = through or start
    for gap in coverage["gaps"]:
        fields(gap, "from to")
        require(cursor <= utc(gap["from"]) < utc(gap["to"]) <= deadline, "Invalid gap ordering")
        cursor = utc(gap["to"])
    require(c["status"] in TERMINAL | {"open"}, "Invalid status")
    if c["status"] == "open":
        require(all(c[k] is None for k in ("endedAt", "resolvedAt", "retentionUntil", "outcome")), "Open signal has terminal data")
        return
    ended, resolved = utc(c["endedAt"]), utc(c["resolvedAt"])
    require(start <= ended <= deadline and resolved >= max(ended, utc(c["publishedAt"])), "Invalid terminal times")
    allowed_retention = {ended + timedelta(days=retention_days(c['timeframe'], c['status']))}
    if c['status'] == 'expired':
        # Read older terminal records while the one-time retention migration runs.
        allowed_retention.add(ended + timedelta(days=1))
        allowed_retention.add(ended + timedelta(days=RETENTION_DAYS[c['timeframe']]))
    require(utc(c["retentionUntil"]) in allowed_retention, "Invalid retention")
    out = c["outcome"]
    fields(out, "touchAt touchPrice observedAt observedPrice uncertainInterval reason supersededBySignalId")
    require((out["observedAt"] is None) == (out["observedPrice"] is None), "Incomplete observed quote")
    if out["observedAt"] is not None:
        require(utc(out["observedAt"]) >= ended, "Observed quote before event")
        number(out["observedPrice"], positive=True)
    candle_touch = out["reason"] in ("target_touched_1m", "stop_touched_1m")
    if c["status"] != "ambiguous":
        require(coverage["status"] == "complete" and through >= ended and (candle_touch or out["uncertainInterval"] is None), "Terminal result needs contiguous coverage")
    if c["status"] in ("tp_hit", "sl_hit"):
        if candle_touch:
            interval = out['uncertainInterval']
            fields(interval, 'from to')
            left = utc(interval['from'])
            require(start <= left and left.second == 0 and left.microsecond == 0 and
                    utc(interval['to']) == ended and ended-left == timedelta(minutes=1) and
                    out['touchAt'] is None, 'Invalid minute touch evidence')
        else:
            require(ended < deadline and out["touchAt"] == c["endedAt"], "Invalid first touch time")
        require(out["touchPrice"] == (tp if c["status"] == "tp_hit" else sl), "Invalid touch level")
        require(out["reason"] == (("target_touched" if c["status"] == "tp_hit" else "stop_touched") + ("_1m" if candle_touch else "")), "Invalid touch reason")
    else:
        require(out["touchAt"] is None and out["touchPrice"] is None, "Invented touch")
    if c["status"] == "superseded":
        require(out["reason"] in ("direction_changed", "strategy_changed"), "Invalid supersession")
        require(isinstance(out["supersededBySignalId"], str) and re.fullmatch("[a-f0-9]{24}", out["supersededBySignalId"]) and out["supersededBySignalId"] != c["signalId"], "Invalid replacement identity")
    else:
        require(out["supersededBySignalId"] is None, "Unexpected replacement")
    if c["status"] == "expired":
        require(ended == deadline and out["reason"] == "validity_elapsed", "Invalid expiry")
    if c["status"] == "ambiguous":
        interval = out["uncertainInterval"]
        fields(interval, "from to")
        require(start <= utc(interval["from"]) < utc(interval["to"]) == ended, "Invalid uncertain interval")
        if out["reason"] == "partial_candle_touch":
            require(ended-utc(interval['from']) < timedelta(minutes=1), 'Partial candle must be shorter than a minute')
        if out["reason"] in ("double_touch", "partial_candle_touch"):
            require(coverage["status"] == "complete" and through >= ended, "Incomplete double touch evidence")
        else:
            require(out["reason"] == "unrecoverable_gap" and coverage["status"] == "gap", "Invalid ambiguous reason")
            require(any(interval["from"] <= gap["from"] < gap["to"] <= interval["to"] for gap in coverage["gaps"]), "Uncertainty must cover a gap")


def validate_evaluation(previous, updated):
    validate_contract(updated)
    for field in IMMUTABLE + ("latestObservation",):
        require(previous[field] == updated[field], f"Evaluation changed immutable field: {field}")
    old = previous["coverage"]["checkedThrough"]
    new = updated["coverage"]["checkedThrough"]
    require(old is None or (new is not None and new >= old), "Checkpoint regressed")
    if updated["status"] != "open" and old is not None:
        require(updated["endedAt"] >= old, "Result predates already processed history")


def validate_deferred_outcome(document):
    """A detached lifecycle is expired in validity, not a fabricated outcome."""
    marker = document.get('deferredOutcome')
    if marker is None:
        return False
    fields(marker, 'detachedAt replacementSignalId')
    contract = document['contract']
    require(utc(marker['detachedAt']) >= utc(contract['validUntil']), 'Cannot detach valid signal')
    require(isinstance(marker['replacementSignalId'], str) and
            re.fullmatch('[a-f0-9]{24}', marker['replacementSignalId']) is not None and
            marker['replacementSignalId'] != contract['signalId'], 'Invalid replacement identity')
    return True
