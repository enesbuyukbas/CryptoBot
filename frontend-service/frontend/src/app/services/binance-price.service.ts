import { Injectable } from '@angular/core';
import { HttpClient } from '@angular/common/http';
import { Observable, of, throwError } from 'rxjs';
import { map, tap } from 'rxjs/operators';
import { SignalMarket } from '../models/signal-filter.model';

const CACHE_TTL_MS = 30_000;
interface PriceCache { prices: Map<string, number>; time: number; symbols: string; }

@Injectable({ providedIn: 'root' })
export class BinancePriceService {
  private cache = new Map<SignalMarket, PriceCache>();
  constructor(private http: HttpClient) {}

  getPrices(symbols: string[], forceRefresh = false, market: SignalMarket = 'spot'): Observable<Map<string, number>> {
    // Adding another market to the dashboard must never send it to Futures.
    if (market !== 'spot' && market !== 'usdt_perpetual')
      return throwError(() => new Error('Unsupported Binance market'));
    if (!symbols.length) return of(new Map());
    const selected = [...new Set(symbols)].sort();
    const key = JSON.stringify(selected);
    const cached = this.cache.get(market);
    if (!forceRefresh && cached?.symbols === key && Date.now() - cached.time < CACHE_TTL_MS)
      return of(new Map(cached.prices));

    // Futures supports a single symbol or all symbols, not Spot's symbols array.
    const url = market === 'spot'
      ? `https://api.binance.com/api/v3/ticker/price?symbols=${encodeURIComponent(JSON.stringify(selected))}`
      : 'https://fapi.binance.com/fapi/v2/ticker/price';
    const wanted = new Set(selected);
    return this.http.get<{ symbol: string; price: string }[]>(url).pipe(
      map(data => {
        const prices = new Map<string, number>();
        for (const item of data) {
          const price = Number(item.price);
          if (wanted.has(item.symbol) && Number.isFinite(price) && price > 0) prices.set(item.symbol, price);
        }
        return prices;
      }),
      tap({ next: prices => this.cache.set(market, { prices: new Map(prices), time: Date.now(), symbols: key }),
            error: () => this.cache.delete(market) }),
      map(prices => new Map(prices))
    );
  }
}
