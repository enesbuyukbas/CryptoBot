export interface MetricCard {
  key: 'fng' | 'marketCap' | 'altseason' | 'avgRsi';
  label: string;
  value: number;
  unit?: string | null;
  change24h?: number | null;
  source: string;
  methodologyVersion: string;
  period: string;
  asOf: string | null;
  updatedAt?: string | null;
  fetchedAt: string;
  freshUntil: string;
  expiresAt: string;
  stale: boolean;
  sampleCount: number;
  expectedCount: number;
  classification?: string | null;
}
