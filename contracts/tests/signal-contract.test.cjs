// Offline design-contract checks, not production lifecycle or MongoDB tests.
// Uses Ajv already supplied by the existing Angular build toolchain.
const { test } = require('node:test');
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { resolve } = require('node:path');
const { createHash } = require('node:crypto');

const root = resolve(__dirname, '..');
const read = path => JSON.parse(readFileSync(resolve(root, path), 'utf8'));
const toolchain = { paths: [resolve(root, '../frontend-service/frontend')] };
const Ajv = require(require.resolve('ajv', toolchain));
const addFormats = require(require.resolve('ajv-formats', toolchain));
const ajv = new Ajv({ allErrors: true, strict: true });
// Legacy .NET timestamps may omit milliseconds or contain seven fractional
// digits. Only new contract fields require the canonical millisecond Z form.
addFormats(ajv);
const schema = read('signal-v1.schema.json');
ajv.addSchema(schema);
const validate = ajv.getSchema(schema.$id);
const validateResponse = ajv.compile(read('signal-response-v1.schema.json'));
const policy = read('signal-policy-v1.json');
const examples = read('fixtures/signals.json');
const responses = read('fixtures/responses.json');
const time = value => Date.parse(value);
const copy = value => structuredClone(value);
const rounded = (value, digits) => Number(value.toFixed(digits));

test('Chinese Binance symbols round-trip while whitespace and malformed symbols fail', () => {
  const cases = read('fixtures/symbols.json');
  for (const market of ['spot', 'usdt_perpetual']) {
    for (const symbol of cases.valid) {
      const c = copy(examples.open);
      c.market = market;
      c.symbol = symbol;
      c.entry.source = market === 'spot' ? 'binance_spot_ticker' : 'binance_usdt_perpetual_ticker';
      for (const obs of [c.entry.analysis, c.latestObservation]) obs.observationId = observationId(c, obs);
      assertContract(c);
      assert.equal(JSON.parse(JSON.stringify(c)).symbol, symbol);
    }
    for (const symbol of [...cases.invalid, null, 123, []]) {
      const c = copy(examples.open);
      c.market = market;
      c.entry.source = market === 'spot' ? 'binance_spot_ticker' : 'binance_usdt_perpetual_ticker';
      c.symbol = symbol;
      assert.equal(validate(c), false, JSON.stringify(symbol));
    }
  }
});

test('UTF-8 observation and scope identities agree with Python vectors', () => {
  for (const v of read('fixtures/symbols.json').identities) {
    const c = copy(examples.open);
    c.market = v.market;
    c.symbol = v.symbol;
    assert.equal(observationId(c, c.entry.analysis), v.observationId);
    const scope = [c.venue, c.market, c.symbol, c.timeframe, c.strategy.id];
    assert.equal(createHash('sha256').update(JSON.stringify(scope), 'utf8').digest('hex'), v.scopeKey);
  }
});

test('market and quote source must agree; spot fixture identities remain unchanged', () => {
  const future = copy(examples.open);
  future.market = 'usdt_perpetual';
  future.entry.source = 'binance_usdt_perpetual_ticker';
  for (const obs of [future.entry.analysis, future.latestObservation])
    obs.observationId = observationId(future, obs);
  assertContract(future);
  assert.notEqual(future.entry.analysis.observationId, examples.open.entry.analysis.observationId);
  for (const [market, source] of [['spot', 'binance_usdt_perpetual_ticker'],
    ['usdt_perpetual', 'binance_spot_ticker'], ['unknown', 'binance_spot_ticker']]) {
    const invalid = copy(future);
    invalid.market = market;
    invalid.entry.source = source;
    assert.equal(validate(invalid), false);
  }
});

test('candle closure waiting is an open Binance checkpoint without missing history', () => {
  const c = copy(examples.open);
  c.market = 'usdt_perpetual';
  c.entry.source = 'binance_usdt_perpetual_ticker';
  for (const obs of [c.entry.analysis, c.latestObservation]) obs.observationId = observationId(c, obs);
  c.coverage = { status: 'awaiting_close', from: c.entry.observedAt,
    checkedThrough: c.entry.observedAt, gaps: [] };
  assertContract(c);
  c.coverage.checkedThrough = null;
  assert.throws(() => assertContract(c));
  const spot = copy(examples.open);
  spot.coverage = { ...c.coverage, checkedThrough: spot.entry.observedAt };
  assertContract(spot);
});

function observationId(signal, observation) {
  const key = [signal.venue, signal.market, signal.symbol, signal.timeframe,
    observation.candleClosedAt, signal.strategy.id, signal.strategy.version];
  return 'obs_' + createHash('sha256').update(JSON.stringify(key), 'utf8').digest('hex');
}

// Cross-field rules cannot all be expressed in draft-07 JSON Schema.
// These assertions make the A02 example specification executable; A03/A04
// must implement and test the rules in real writers/evaluators independently.
function assertContract(signal) {
  assert.ok(validate(signal), ajv.errorsText(validate.errors));
  const { entry, latestObservation, coverage, outcome } = signal;
  for (const observation of [entry.analysis, latestObservation]) {
    assert.equal(observation.observationId, observationId(signal, observation));
    assert.equal(observation.direction, signal.direction);
    assert.ok(time(observation.analyzedAt) >= time(observation.candleClosedAt));
  }
  assert.ok(time(entry.observedAt) >= time(entry.analysis.analyzedAt));
  assert.ok(time(signal.publishedAt) >= time(entry.observedAt));
  assert.ok(time(latestObservation.candleClosedAt) >= time(entry.analysis.candleClosedAt));
  assert.ok(time(latestObservation.analyzedAt) < time(signal.validUntil));
  assert.equal(time(signal.validUntil) - time(entry.observedAt), policy.validitySeconds[signal.timeframe] * 1000);
  assert.equal(coverage.from, entry.observedAt);
  const levels = entry.levels;
  assert.ok(signal.direction === 'BUY'
    ? levels.stopLoss < entry.price && entry.price < levels.targetPrice
    : levels.targetPrice < entry.price && entry.price < levels.stopLoss);
  assert.equal(levels.riskAmount, rounded(Math.abs(entry.price - levels.stopLoss), 8));
  assert.equal(levels.rewardAmount, rounded(Math.abs(levels.targetPrice - entry.price), 8));
  assert.equal(levels.riskReward, rounded(levels.rewardAmount / levels.riskAmount, 2));

  if (coverage.checkedThrough !== null) {
    assert.ok(time(coverage.checkedThrough) >= time(coverage.from));
    assert.ok(time(coverage.checkedThrough) <= time(signal.validUntil));
  }
  if (coverage.status === 'pending') {
    assert.equal(coverage.checkedThrough, null);
    assert.equal(coverage.gaps.length, 0);
  } else if (coverage.status === 'complete' || coverage.status === 'awaiting_close') {
    assert.notEqual(coverage.checkedThrough, null);
    assert.equal(coverage.gaps.length, 0);
    if (coverage.status === 'awaiting_close') {
      assert.ok(['spot','usdt_perpetual'].includes(signal.market));
      assert.equal(signal.status, 'open');
    }
  } else {
    assert.ok(coverage.gaps.length > 0);
    let previousEnd = time(coverage.checkedThrough ?? coverage.from);
    for (const gap of coverage.gaps) {
      assert.ok(time(gap.from) >= previousEnd);
      assert.ok(time(gap.to) > time(gap.from));
      assert.ok(time(gap.to) <= time(signal.validUntil));
      previousEnd = time(gap.to);
    }
  }
  if (signal.status === 'open') return;

  assert.ok(time(signal.endedAt) >= time(entry.observedAt));
  assert.ok(time(signal.endedAt) <= time(signal.validUntil));
  assert.ok(time(signal.resolvedAt) >= time(signal.endedAt));
  assert.equal(time(signal.retentionUntil) - time(signal.endedAt), policy.retentionDays[signal.timeframe] * 86400000);
  assert.equal(outcome.observedAt === null, outcome.observedPrice === null);
  if (outcome.observedAt !== null) {
    assert.ok(time(outcome.observedAt) >= time(signal.endedAt));
  }
  const candleTouch = ['target_touched_1m','stop_touched_1m'].includes(outcome.reason);
  if (signal.status !== 'ambiguous') {
    assert.equal(coverage.status, 'complete');
    assert.ok(time(coverage.checkedThrough) >= time(signal.endedAt));
    if (!candleTouch) assert.equal(outcome.uncertainInterval, null);
  }
  if (['tp_hit', 'sl_hit'].includes(signal.status)) {
    if (candleTouch) {
      assert.equal(outcome.touchAt,null);
      assert.equal(outcome.uncertainInterval.to,signal.endedAt);
      assert.equal(time(outcome.uncertainInterval.to)-time(outcome.uncertainInterval.from),60000);
      assert.equal(time(outcome.uncertainInterval.from)%60000,0);
      assert.ok(time(outcome.uncertainInterval.from)>=time(entry.observedAt));
    } else {
      assert.ok(time(signal.endedAt) < time(signal.validUntil));
      assert.equal(outcome.touchAt,signal.endedAt);
    }
    assert.equal(outcome.touchPrice, signal.status === 'tp_hit' ? levels.targetPrice : levels.stopLoss);
    assert.equal(outcome.reason, (signal.status === 'tp_hit' ? 'target_touched' : 'stop_touched')+(candleTouch?'_1m':''));
    assert.equal(outcome.supersededBySignalId, null);
  } else {
    assert.equal(outcome.touchAt, null);
    assert.equal(outcome.touchPrice, null);
    if (signal.status === 'superseded') {
      assert.ok(['direction_changed', 'strategy_changed'].includes(outcome.reason));
      assert.notEqual(outcome.supersededBySignalId, null);
      assert.notEqual(outcome.supersededBySignalId, signal.signalId);
    } else {
      assert.equal(outcome.supersededBySignalId, null);
    }
    if (signal.status === 'expired') {
      assert.equal(signal.endedAt, signal.validUntil);
      assert.equal(outcome.reason, 'validity_elapsed');
    }
    if (signal.status === 'ambiguous') {
      assert.notEqual(outcome.uncertainInterval, null);
      assert.ok(time(outcome.uncertainInterval.from) >= time(entry.observedAt));
      assert.ok(time(outcome.uncertainInterval.to) > time(outcome.uncertainInterval.from));
      assert.equal(outcome.uncertainInterval.to, signal.endedAt);
      assert.ok(['double_touch', 'unrecoverable_gap','partial_candle_touch'].includes(outcome.reason));
      if (['double_touch','partial_candle_touch'].includes(outcome.reason)) {
        assert.equal(coverage.status, 'complete');
        assert.ok(time(coverage.checkedThrough) >= time(signal.endedAt));
      } else {
        assert.equal(coverage.status, 'gap');
        assert.ok(coverage.gaps.some(gap =>
          time(gap.from) >= time(outcome.uncertainInterval.from) &&
          time(gap.to) <= time(outcome.uncertainInterval.to)));
      }
    }
  }
}

function assertTransition(previous, next) {
  assertContract(previous);
  assertContract(next);
  if (policy.terminalStatuses.includes(previous.status)) {
    assert.deepEqual(next, previous, 'Terminal records cannot be refreshed or reopened');
    return;
  }
  assert.ok(policy.allowedTransitions[previous.status].includes(next.status));
  for (const field of policy.immutablePaths) assert.deepEqual(next[field], previous[field], field);
  assert.ok(time(next.latestObservation.candleClosedAt) >= time(previous.latestObservation.candleClosedAt));
  if (next.latestObservation.observationId === previous.latestObservation.observationId) {
    assert.deepEqual(next.latestObservation, previous.latestObservation);
  }
  if (previous.coverage.checkedThrough !== null) {
    assert.notEqual(next.coverage.checkedThrough, null);
    assert.ok(time(next.coverage.checkedThrough) >= time(previous.coverage.checkedThrough));
  }
}

test('approved scope and durations are fixed without activating runtime policy', () => {
  assert.equal(policy.activation, 'explicit_opt_in');
  assert.equal(policy.activeLimit, 1);
  assert.deepEqual(policy.activeScope, ['venue', 'market', 'symbol', 'timeframe', 'strategy.id']);
  assert.deepEqual(policy.validitySeconds, { '15m': 14400, '1h': 86400, '4h': 345600, '1d': 1209600 });
  assert.deepEqual(policy.retentionDays, {'15m': 3, '1h': 7, '4h': 15, '1d': 30});
  assert.equal(policy.openSignalTtl, null);
  assert.equal(policy.extendValidityOnObservation, false);
  assert.equal(policy.execution, 'theoretical_only');
});

for (const [name, example] of Object.entries(examples)) {
  test(`synthetic ${name} example satisfies schema and cross-field rules`, () => assertContract(example));
}

test('same-direction observation preserves all entry data and the validity deadline', () => {
  assertTransition(examples.open, examples.refreshed);
  assert.notEqual(examples.open.entry.price, examples.open.entry.analysis.candleClosePrice);
  assert.notEqual(examples.refreshed.entry.analysis.strength, examples.refreshed.latestObservation.strength);
});

test('refresh cannot silently change entry, strategy, evaluation version or deadline', () => {
  for (const mutate of [s => s.entry.price++, s => s.entry.analysis.strength++,
    s => s.validUntil = '2026-12-03T00:02:00.000Z', s => s.strategy.parameters.ema20++,
    s => s.evaluationVersion = 'another-method']) {
    const altered = copy(examples.refreshed);
    mutate(altered);
    assert.throws(() => assertTransition(examples.open, altered));
  }
});

test('observation identity is stable for repeats and scoped to strategy version', () => {
  assert.equal(observationId(examples.open, examples.open.entry.analysis), examples.open.entry.analysis.observationId);
  const changed = copy(examples.open);
  changed.strategy.version = 'next';
  assert.notEqual(observationId(changed, changed.entry.analysis), examples.open.entry.analysis.observationId);
  assert.throws(() => assertTransition(examples.refreshed, examples.open));
});

test('the same observation identity cannot silently acquire different evidence', () => {
  const altered = copy(examples.open);
  altered.latestObservation.strength++;
  assert.throws(() => assertTransition(examples.open, altered));
});

test('each timeframe deadline is anchored to the entry quote, not publication', () => {
  for (const [timeframe, seconds] of Object.entries(policy.validitySeconds)) {
    const signal = copy(examples.open);
    signal.timeframe = timeframe;
    signal.validUntil = new Date(time(signal.entry.observedAt) + seconds * 1000).toISOString();
    for (const observation of [signal.entry.analysis, signal.latestObservation]) {
      observation.observationId = observationId(signal, observation);
    }
    assertContract(signal);
    signal.validUntil = new Date(time(signal.publishedAt) + seconds * 1000).toISOString();
    assert.throws(() => assertContract(signal));
  }
});

test('terminal snapshots are idempotent and cannot reopen or change outcome', () => {
  for (const status of policy.terminalStatuses) {
    assertTransition(examples.open, examples[status]);
    assertTransition(examples[status], copy(examples[status]));
    assert.throws(() => assertTransition(examples[status], examples.open));
  }
  assert.throws(() => assertTransition(examples.tp_hit, examples.sl_hit));
});

test('open signals cannot have a deletion date or a terminal result', () => {
  const altered = copy(examples.open);
  altered.retentionUntil = '2027-03-01T00:02:00.000Z';
  assert.throws(() => assertContract(altered));
  altered.retentionUntil = null;
  altered.outcome = examples.tp_hit.outcome;
  assert.throws(() => assertContract(altered));
});

test('wrong direction, invalid prices and missing initial evidence are rejected', () => {
  for (const mutate of [s => s.scenario = 'theoretical_short', s => s.entry.price = -1,
    s => s.entry.levels.targetPrice = 90, s => s.entry.levels.stopLoss = 102,
    s => s.entry.levels.riskAmount = 0, s => s.entry.levels.riskReward = 7,
    s => delete s.entry.analysis.strength, s => s.entry.analysis.indicators.atr = Infinity,
    s => s.entry.observedAt = '2026-12-01T03:02:00.000+03:00', s => s.publishedAt = '2026-11-30T00:00:00.000Z']) {
    const altered = copy(examples.open); mutate(altered);
    assert.throws(() => assertContract(altered));
  }
});

test('gaps cannot be silently converted into a verified hit or expiry', () => {
  for (const name of ['tp_hit', 'sl_hit', 'expired', 'superseded']) {
    const altered = copy(examples[name]);
    altered.coverage = copy(examples.pending_gap.coverage);
    assert.throws(() => assertContract(altered));
  }
});

test('double touch cannot be represented as a guessed winning touch', () => {
  const altered = copy(examples.ambiguous);
  altered.outcome.touchPrice = altered.entry.levels.targetPrice;
  altered.outcome.touchAt = altered.endedAt;
  assert.throws(() => assertContract(altered));
});

test('retention uses terminal event time, not creation or late detection time', () => {
  const altered = copy(examples.tp_hit);
  altered.resolvedAt = '2026-12-03T02:00:00.000Z';
  assertContract(altered);
  altered.retentionUntil = '2027-03-03T02:00:00.000Z';
  assert.throws(() => assertContract(altered));
});

test('proposed API additions preserve every old response field verbatim', () => {
  assert.ok(validateResponse(responses.legacyAfter), ajv.errorsText(validateResponse.errors));
  for (const [key, value] of Object.entries(responses.legacyBefore)) {
    assert.deepEqual(responses.legacyAfter[key], value, key);
  }
  assert.equal(responses.legacyAfter.firstOpenedAt, null);
  assert.equal(responses.legacyAfter.firstPrice, null);
  assert.equal(responses.legacyAfter.contract, null);
  assert.equal(responses.legacyAfter.recordClass, 'legacy_unverified');
});

test('legacy null, false and conflicting flags stay unverified without guessed status', () => {
  for (const [tpHit, slHit] of [[null, null], [false, false], [true, true], [true, false], [false, true], [null, false], [false, null]]) {
    const response = { ...responses.legacyAfter, tpHit, slHit };
    assert.ok(validateResponse(response), ajv.errorsText(validateResponse.errors));
    assert.equal(response.contract, null);
  }
});

test('legacy timestamps retain existing .NET fractional precision', () => {
  for (const timestamp of ['2026-12-01T00:00:00Z', '2026-12-01T00:00:00.1234567Z',
    '2026-12-01T03:00:00+03:00']) {
    const response = { ...responses.legacyAfter, openedAt: timestamp, firstOpenedAt: timestamp };
    assert.ok(validateResponse(response), ajv.errorsText(validateResponse.errors));
    assert.equal(response.openedAt, timestamp);
  }
});

test('new response exposes initial entry separately from latest analysis', () => {
  assert.ok(validateResponse(responses.newResponse), ajv.errorsText(validateResponse.errors));
  const response = responses.newResponse;
  assertContract(response.contract);
  assert.equal(response.signalId, response.contract.signalId);
  assert.equal(response.firstPrice, response.contract.entry.price);
  assert.equal(response.price, response.contract.latestObservation.candleClosePrice);
  assert.equal(response.firstOpenedAt, response.contract.entry.analysis.candleClosedAt);
});

test('unknown schema version and invented legacy contract are rejected', () => {
  const unknown = copy(examples.open); unknown.schemaVersion = 2;
  assert.throws(() => assertContract(unknown));
  assert.equal(validateResponse({ ...responses.legacyAfter, contract: examples.open }), false);
  assert.equal(validateResponse({ ...responses.legacyAfter, recordClass: 'contract_v1' }), false);
});

 test('minute touch exposes an interval instead of a fabricated exact timestamp', () => {
  const c=copy(examples.tp_hit);
  c.outcome.reason='target_touched_1m';
  c.outcome.touchAt=null;
  c.outcome.uncertainInterval={from:new Date(time(c.endedAt)-60000).toISOString(),to:c.endedAt};
  assertContract(c);
  c.outcome.touchAt=c.endedAt;
  assert.throws(()=>assertContract(c));
 });
