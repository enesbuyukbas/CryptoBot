import { Injectable, inject } from '@angular/core';
import { HttpClient } from '@angular/common/http';
import { Observable } from 'rxjs';
import { Signal } from '../models/signal.model';
import { SignalFilter, SignalPagedResponse } from '../models/signal-filter.model';
import { API_BASE_URL } from '../api-base-url';

@Injectable({
  providedIn: 'root'
})
export class SignalService {
  private apiUrl = `${inject(API_BASE_URL)}/api/v1/signals`;

  constructor(private http: HttpClient) {}

  getSignals(): Observable<Signal[]> {
    return this.http.get<Signal[]>(`${this.apiUrl}`);
  }

  getTopSignals(filter: SignalFilter): Observable<Signal[]> {
    const params: Record<string, string> = { timeframe: filter.timeframe, market: filter.market ?? 'spot' };
    if (filter.symbol) params['symbol'] = filter.symbol;
    if (filter.direction) params['direction'] = filter.direction;
    if (filter.minStrength != null) params['minStrength'] = String(filter.minStrength);
    return this.http.get<Signal[]>(`${this.apiUrl}/top`, { params });
  }

  getFilteredSignals(filter: SignalFilter): Observable<SignalPagedResponse> {
    let url = `${this.apiUrl}/filtered?timeframe=${filter.timeframe}&page=${filter.page}&pageSize=${filter.pageSize}&market=${filter.market ?? 'spot'}`;

    if (filter.symbol) {
      url += `&symbol=${encodeURIComponent(filter.symbol)}`;
    }

    if (filter.direction) {
      url += `&direction=${filter.direction}`;
    }

    if (filter.minStrength !== undefined && filter.minStrength !== null) {
      url += `&minStrength=${filter.minStrength}`;
    }

    if (filter.status) {
      url += `&status=${filter.status}`;
    }

    return this.http.get<SignalPagedResponse>(url);
  }
}

