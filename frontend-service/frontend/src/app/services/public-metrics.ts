import { MetricCard } from '../models/metric-card.model';

// Keep the exclusion universe identical to CoingeckoAltseasonClient methodology v1.
const excluded = new Set(["bitcoin", "wrapped-bitcoin", "coinbase-wrapped-btc", "tbtc", "bitcoin-avalanche-bridged-btc-b", "tether", "usd-coin", "binance-usd", "true-usd", "dai", "frax", "usdd", "liquity-usd", "ethena-usde", "ethena-staked-usde", "susd", "paypal-usd", "first-digital-usd", "gemini-dollar", "stasis-eurs", "tether-eurt", "usual-usd", "usd0-liquid-bond", "usds", "savings-usds", "usdtb", "global-dollar", "usd1-wlfi", "ripple-usd", "usdai", "falcon-usd", "usx", "staked-ether", "wrapped-steth", "rocket-pool-eth", "coinbase-wrapped-staked-eth", "weth", "wrapped-ether", "ether-fi-staked-eth", "wrapped-eeth", "renzo-restaked-eth", "kelp-dao-restaked-eth", "binance-staked-sol", "jito-staked-sol", "msol", "staked-frax-ether", "frax-ether", "lombard-staked-btc", "solv-btc", "solv-protocol-solvbtc-bbn"]);
const hour = 3_600_000;
function number(value: unknown): number {
  if (typeof value !== 'number' && (typeof value !== 'string' || !value.trim())) throw new Error('Missing metric number');
  const parsed = Number(value);
  if (!Number.isFinite(parsed)) throw new Error('Invalid metric number');
  return parsed;
}
function date(value: unknown): number | null {
  if (value == null) return null;
  const parsed = typeof value === 'number' ? value * 1000 : Date.parse(String(value));
  if (!Number.isFinite(parsed)) throw new Error('Invalid metric date');
  return parsed;
}
export function parsePublicMetric(key: 'marketCap' | 'altseason', payload: any, now = Date.now()): MetricCard {
  let value: number, change: number | null = null, observed: number | null;
  if (key === 'marketCap') {
    value = number(payload.data.total_market_cap.usd);
    change = payload.data.market_cap_change_percentage_24h_usd == null ? null : number(payload.data.market_cap_change_percentage_24h_usd);
    observed = date(payload.data.updated_at);
    if (value <= 0 || change !== null && change < -100) throw new Error('Invalid capitalization');
  } else {
    if (!Array.isArray(payload)) throw new Error('Invalid basket');
    const seen = new Set<string>();
    const eligible = payload.filter(coin => {
      if (typeof coin.id !== 'string' || !coin.id.trim() || seen.has(coin.id.toLowerCase())) throw new Error('Duplicate/missing coin');
      seen.add(coin.id.toLowerCase());
      if (excluded.has(coin.id.toLowerCase())) return false;
      if (!Number.isInteger(coin.market_cap_rank) || coin.market_cap_rank <= 0 || number(coin.market_cap) <= 0) throw new Error('Invalid ranking');
      return true;
    }).sort((a,b) => a.market_cap_rank - b.market_cap_rank).slice(0,50);
    if (eligible.length !== 50 || new Set(eligible.map(c => c.market_cap_rank)).size !== 50) throw new Error('Incomplete basket');
    const returns = eligible.map(c => number(c.price_change_percentage_30d_in_currency));
    if (returns.some(v => v < -100)) throw new Error('Invalid relative return');
    const dates = eligible.map(c => date(c.last_updated));
    if (dates.some(d => d !== null && (d > now || now - d >= 6 * hour))) throw new Error('Expired constituent');
    observed = dates.every(d => d !== null) ? Math.min(...dates as number[]) : null;
    value = returns.filter(v => v > 0).length * 2;
  }
  const maxAge = key === 'marketCap' ? hour : 6 * hour;
  const ttl = key === 'marketCap' ? 300_000 : hour;
  if (observed !== null && (observed > now || now-observed >= maxAge)) throw new Error('Expired metric');
  const expires = Math.min(now+maxAge, (observed ?? now)+maxAge);
  const fresh = Math.min(now+ttl, (observed ?? now)+ttl, expires);
  return {key, label:key === 'marketCap' ? 'Global Market Cap' : 'Altcoin BTC Outperformance (30 days)',
    value, change24h:change, unit:key === 'marketCap' ? 'USD' : '%', source:'CoinGecko',
    period:key === 'marketCap' ? '24h' : '30d',
    methodologyVersion:key === 'marketCap' ? 'coingecko-global-usd-v1' : 'top50-btc-relative-30d-exclusions-v1',
    asOf:observed === null ? null : new Date(observed).toISOString(), fetchedAt:new Date(now).toISOString(),
    freshUntil:new Date(fresh).toISOString(), expiresAt:new Date(expires).toISOString(), stale:now >= fresh,
    sampleCount:key === 'marketCap' ? 1 : 50, expectedCount:key === 'marketCap' ? 1 : 50};
}
