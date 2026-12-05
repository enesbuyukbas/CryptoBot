import { Injectable, inject } from '@angular/core';
import { HttpClient } from '@angular/common/http';
import { Observable, catchError, defer, finalize, forkJoin, map, of, shareReplay, tap, throwError, timeout } from 'rxjs';
import { parsePublicMetric } from './public-metrics';
import { lastUtcClose, publicRsi } from './public-rsi';
import { API_BASE_URL } from '../api-base-url';
import { MetricCard } from '../models/metric-card.model';

@Injectable({ providedIn: 'root' })
export class MetricsService {
  private http = inject(HttpClient);
  private base = `${inject(API_BASE_URL)}/api/metrics`; // proxy'li veya aynı origin
  private cached = new Map<string, MetricCard>();
  private inflight = new Map<string, Observable<MetricCard>>();
  private retryAt = new Map<string, number>();

  private resilient(key: MetricCard['key'], endpoint: string, publicPath?: string): Observable<MetricCard> {
    return defer(() => {
      const previous = this.cached.get(key);
      if (previous && Date.parse(previous.freshUntil) > Date.now() && Date.parse(previous.expiresAt) > Date.now()) return of(previous);
      const running = this.inflight.get(key);
      if (running) return running;
      const request = this.http.get<MetricCard>(`${this.base}/${endpoint}`).pipe(
        timeout(publicPath || key === 'avgRsi' ? 8_000 : 22_000),
        catchError(error => {
          if (Date.now() < (this.retryAt.get(key) ?? 0)) return throwError(() => error);
          if (key === 'avgRsi') {
            this.retryAt.set(key, Date.now() + 300_000);
            const end = lastUtcClose();
            const candles = (symbol: string) => this.http.get<unknown>(
              `https://data-api.binance.vision/api/v3/klines?symbol=${symbol}&interval=1d&timeZone=0&limit=250&endTime=${end}`);
            return forkJoin([candles('BTCUSDT'), candles('ETHUSDT')]).pipe(
              timeout(12_000), map(([btc, eth]) => publicRsi(btc, eth, end)),
              catchError(failure => {
                const seconds = Number(failure.headers?.get('Retry-After'));
                if (Number.isFinite(seconds) && seconds > 300) this.retryAt.set(key, Date.now() + seconds * 1000);
                return throwError(() => failure);
              })
            );
          }
          if (!publicPath || (key !== 'marketCap' && key !== 'altseason')) return throwError(() => error);
          // Public CORS API: no key, cookies, paid endpoint, or repeated retry loop.
          this.retryAt.set(key, Date.now() + 300_000);
          return this.http.get<unknown>(`https://api.coingecko.com/api/v3/${publicPath}`).pipe(
            timeout(12_000), map(data => parsePublicMetric(key, data)),
            catchError(failure => {
              const seconds = Number(failure.headers?.get('Retry-After'));
              if (Number.isFinite(seconds) && seconds > 300) this.retryAt.set(key, Date.now() + seconds * 1000);
              return throwError(() => failure);
            })
          );
        }),
        tap(data => this.cached.set(key, data)),
        catchError(error => previous && Date.parse(previous.expiresAt) > Date.now()
          ? of({ ...previous, stale: true }) : throwError(() => error)),
        finalize(() => this.inflight.delete(key)),
        shareReplay({bufferSize:1, refCount:true})
      );
      this.inflight.set(key, request);
      return request;
    });
  }

  getFng(): Observable<MetricCard> {
    return this.resilient('fng', 'fng');
  }

  getMarketCap() {
    return this.resilient('marketCap', 'market-cap', 'global');
  }

  getAltseason() {
    return this.resilient('altseason', 'altseason', 'coins/markets?vs_currency=btc&order=market_cap_desc&per_page=250&page=1&sparkline=false&price_change_percentage=30d');

  }

  getAverageRsi() {
    return this.resilient('avgRsi', 'avg-rsi');
  }

}

