import { MetricCard } from '../models/metric-card.model';

const day = 86_400_000;
export const lastUtcClose = (now = Date.now()) => Math.floor(now / day) * day - 1;

// Same Wilder smoothing and 250 closed UTC days as BinanceAverageRsiClient.
export function dailyRsi(rows: unknown, end: number): number {
  if (!Array.isArray(rows)) throw new Error('Invalid daily candles');
  const closes: number[] = [];
  let previous: number | undefined;
  for (const row of rows) {
    if (!Array.isArray(row) || row.length < 7) throw new Error('Incomplete candle');
    const [start, open, high, low, close, , finish] = row;
    if (!Number.isSafeInteger(start) || !Number.isSafeInteger(finish)) throw new Error('Invalid candle time');
    if (finish > end) continue;
    const prices = [open, high, low, close].map(value => {
      if ((typeof value !== 'number' && typeof value !== 'string') || String(value).trim() === '') throw new Error('Missing price');
      const parsed = Number(value);
      if (!Number.isFinite(parsed) || parsed <= 0) throw new Error('Invalid price');
      return parsed;
    });
    const [o, h, l, c] = prices;
    if (start % day !== 0 || finish !== start + day - 1 || previous !== undefined && start !== previous + day ||
        h < l || o < l || o > h || c < l || c > h) throw new Error('Invalid daily sequence');
    previous = start; closes.push(c);
  }
  if (closes.length !== 250 || previous! + day - 1 !== end) throw new Error('250 complete daily candles required');
  let gain = 0, loss = 0;
  for (let i = 1; i <= 14; i++) {
    const change = closes[i] - closes[i - 1]; gain += Math.max(change, 0); loss += Math.max(-change, 0);
  }
  gain /= 14; loss /= 14;
  for (let i = 15; i < closes.length; i++) {
    const change = closes[i] - closes[i - 1];
    gain = (gain * 13 + Math.max(change, 0)) / 14; loss = (loss * 13 + Math.max(-change, 0)) / 14;
  }
  return gain === 0 && loss === 0 ? 50 : loss === 0 ? 100 : 100 - 100 / (1 + gain / loss);
}

export function publicRsi(btc: unknown, eth: unknown, end: number, now = Date.now()): MetricCard {
  if (end !== lastUtcClose(now)) throw new Error('Daily boundary changed');
  return { key: 'avgRsi', label: 'BTC+ETH Daily RSI(14) Average',
    value: Math.round((dailyRsi(btc, end) + dailyRsi(eth, end)) / 2 * 100) / 100,
    source: 'Binance Spot (USDT)', period: '1d / RSI(14)', methodologyVersion: 'btc-eth-wilder14-250-utc-v1',
    sampleCount: 2, expectedCount: 2, asOf: new Date(end).toISOString(), fetchedAt: new Date(now).toISOString(),
    freshUntil: new Date(Math.min(now + 3_600_000, end + day + 1)).toISOString(),
    expiresAt: new Date(end + 2 * day).toISOString(), stale: false };
}
