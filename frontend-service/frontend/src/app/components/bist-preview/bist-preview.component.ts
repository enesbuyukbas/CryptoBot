import { CommonModule } from '@angular/common';
import { HttpClient } from '@angular/common/http';
import { ChangeDetectionStrategy, Component, inject, OnInit, OnDestroy } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Subscription, timeout } from 'rxjs';
import { API_BASE_URL } from '../../api-base-url';
import { LanguageService } from '../../i18n/language.service';

export interface BistRow {
  symbol: string; timeframe: '15m' | '1h' | '1d'; decision: 'signal' | 'no_signal' | 'blocked';
  observationId: string | null; analyzedAt: string | null; candleClosedAt: string | null;
  referencePrice: number | null; direction: 'BUY' | 'SELL' | null; strength: number | null;
  targetPrice: number | null; stopLoss: number | null; reasons: string[];
  outcome: 'unverified' | 'awaiting_publication' | 'not_applicable';
  outcomeAttemptedAt?: string;
  nextRetryAt?: string;
  analysisStatus?: string;
  availableIndicators?: Record<string, number>;
  history?: { latestSessionObserved?: boolean; pendingReason?: string };
}
export interface BistSnapshot {
  schema: string; venue: string; market: string; currency: string; live: boolean;
  generatedAt: string; rows: BistRow[];
  summary: Record<string, {attempted: number; signal: number; no_signal: number; blocked: number}>;
}

@Component({
  selector: 'app-bist-preview', standalone: true, imports: [CommonModule, FormsModule],
  changeDetection: ChangeDetectionStrategy.Eager,
  templateUrl: './bist-preview.component.html', styleUrl: './bist-preview.component.css'
})
export class BistPreviewComponent implements OnInit, OnDestroy {
  readonly language = inject(LanguageService);
  private readonly http = inject(HttpClient);
  private readonly url = `${inject(API_BASE_URL)}/api/dev/bist-preview`;
  private request?: Subscription;
  snapshot: BistSnapshot | null = null;
  loading = false;
  failed = false;
  timeframe = '15m';
  search = '';
  signalsOnly = true;
  readonly timeframes = ['15m', '1h', '1d'];
  text(tr: string, en: string) { return this.language.language() === 'tr' ? tr : en; }
  ngOnInit() { this.reload(); }
  ngOnDestroy() { this.request?.unsubscribe(); }
  reload() {
    this.request?.unsubscribe();
    this.loading = true;
    this.failed = false;
    this.snapshot = null;
    this.request = this.http.get<BistSnapshot>(this.url).pipe(timeout(15000)).subscribe({
      next: data => {
        if (data.schema !== 'bist-local-dashboard-v1' || data.venue !== 'bist' ||
            data.market !== 'equity' || data.currency !== 'TRY' || data.live !== false) {
          this.failed = true;
        } else this.snapshot = data;
        this.loading = false;
      },
      error: () => { this.failed = true; this.loading = false; }
    });
  }
  get summary() { return this.snapshot?.summary[this.timeframe]; }
  get awaitingDailyCount() {
    return (this.snapshot?.rows ?? []).filter(r => r.timeframe === '1d' &&
      r.history?.latestSessionObserved === false).length;
  }
  get rows() {
    return (this.snapshot?.rows ?? []).filter(r => r.timeframe === this.timeframe &&
      r.symbol.includes(this.search.trim().toUpperCase()) && (!this.signalsOnly || r.decision === 'signal'))
      .sort((a,b) => (b.strength ?? -1) - (a.strength ?? -1) || a.symbol.localeCompare(b.symbol));
  }
  price(value: number | null) {
    return value === null ? '—' : new Intl.NumberFormat(this.language.locale(), {
      style: 'currency', currency: 'TRY', minimumFractionDigits: 2, maximumFractionDigits: 4
    }).format(value);
  }
  date(value: string | null) {
    return value === null ? '—' : new Intl.DateTimeFormat(this.language.locale(), {
      timeZone: 'Europe/Istanbul', day: '2-digit', month: 'short', year: 'numeric',
      hour: '2-digit', minute: '2-digit', hour12: false
    }).format(new Date(value));
  }
}
