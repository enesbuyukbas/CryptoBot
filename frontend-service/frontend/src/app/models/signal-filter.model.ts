import { Signal } from './signal.model';
export type SignalMarket = 'spot' | 'usdt_perpetual';

export interface SignalFilter {
  market?: SignalMarket;
  timeframe: '15m' | '1h' | '4h' | '1d';
  symbol?: string;
  direction?: 'BUY' | 'SELL';
  minStrength?: number;
  status?: 'open' | 'closed';
  page: number;
  pageSize: number;
}

export interface SignalPagedResponse {
  items: Signal[];
  page: number;
  pageSize: number;
  totalCount: number;
  totalPages: number;
  timeframe: string;
}

