export interface Signal {
  recordClass?: 'contract_v1' | 'legacy_unverified';
  signalId?: string;
  firstOpenedAt?: string | null;
  endedAt?: string | null;
  isActionable?: boolean;
  contract?: {
    status: 'open' | 'tp_hit' | 'sl_hit' | 'expired' | 'superseded' | 'ambiguous';
    validUntil: string;
    endedAt: string | null;
    entry: { price: number; observedAt: string };
    coverage: { status: 'pending' | 'complete' | 'gap' | 'awaiting_close' };
  } | null;
  id: string; // Persistent API record identity, including repeated symbols in history.
  symbol: string;
  timeframe: string;
  direction: string;
  strength: number;
  reason: string[];
  price: number;
  firstPrice?: number | null;   // sinyalin ilk açıldığı fiyat (eski EC2 sinyallerinde yok)
  stopLoss: number;
  targetPrice: number;
  riskReward: number;
  riskAmount: number;
  rewardAmount: number;
  atr: number;
  openedAt: string; // ISO datetime
  createdAt: string;
  updatedAt: string;
  tpHit?: boolean | null;
  slHit?: boolean | null;
  outcomePrice?: number | null;
}
