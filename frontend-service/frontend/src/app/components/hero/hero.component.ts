import { TranslatePipe } from '../../i18n/translate.pipe';
import { Component, signal, OnDestroy, WritableSignal, ChangeDetectionStrategy, inject } from '@angular/core';
import { LanguageService } from '../../i18n/language.service';
import { Observable, Subscription, timeout } from 'rxjs';
import { CommonModule } from '@angular/common';
import { MetricsService } from '../../services/metrics.service';
import { MetricCard } from '../../models/metric-card.model';

@Component({
  selector: 'app-hero',
  standalone: true,
  imports: [TranslatePipe, CommonModule],
  templateUrl: './hero.component.html',
  changeDetection: ChangeDetectionStrategy.Eager,
  styleUrls: ['./hero.component.css']
})
export class HeroComponent implements OnDestroy {
  readonly language = inject(LanguageService);
  formatMetricDate(value: string | null | undefined): string {
    if (!value || !Number.isFinite(Date.parse(value))) return this.language.translate('tarihi bilinmiyor');
    return new Intl.DateTimeFormat(this.language.locale(), { dateStyle: 'short', timeStyle: 'short', timeZone: 'UTC', hour12: false }).format(new Date(value)) + ' UTC';
  }
  // 0 = metin sayfası, 1 = kartlar sayfası
  current = signal<0 | 1>(0);
  direction = signal<'left' | 'right' | null>(null); // null = ilk yükleme, animasyon yok

  // FNG kart verisi (ilk kart)
  fng = signal<MetricCard | null>(null);
  loading = signal(true);
  error = signal<string | null>(null);

  // Market Cap verisi
  market= signal<MetricCard | null>(null);
  loadingMcap = signal(true);
  errorMcap = signal<string | null>(null);

  // Altseason verisi
  alt = signal<MetricCard | null>(null);
  loadingAlt = signal(true);
  errorAlt = signal<string | null>(null);

  // Average RSI verisi
  avgRsi = signal<MetricCard | null>(null);
  loadingAvgRsi = signal(true);
  errorAvgRsi = signal<string | null>(null);

  // Per-card flip state — her kart bağımsız
  flippedCards = signal<Record<string, boolean>>({});

  // Mobile metric carousel index (0–3)
  currentMetric = signal<number>(0);
  // Direction of metric card transition on mobile
  metricDirection = signal<'left' | 'right' | null>(null);

  private requests = new Map<string, Subscription>();
  private destroyed = false;
  private lastRefresh = 0;
  private timer: ReturnType<typeof setInterval>;
  private readonly visibilityChanged = () => {
    this.expireValues();
    if (!document.hidden && (!this.lastRefresh || Date.now() - this.lastRefresh >= 300_000)) this.refresh();
  };

  constructor(private metrics: MetricsService) {
    this.refresh();
    document.addEventListener('visibilitychange', this.visibilityChanged);
    this.timer = setInterval(() => {
      this.expireValues();
      if (!document.hidden && Date.now() - this.lastRefresh >= 300_000) this.refresh();
    }, 1000);
  }

  ngOnDestroy() {
    this.destroyed = true;
    clearInterval(this.timer);
    document.removeEventListener('visibilitychange', this.visibilityChanged);
    this.requests.forEach(request => request.unsubscribe());
    this.requests.clear();
  }

  private refresh() {
    if (this.destroyed || document.hidden) return;
    this.lastRefresh = Date.now();
    this.load('fng', this.metrics.getFng(), this.fng, this.loading, this.error);
    this.load('marketCap', this.metrics.getMarketCap(), this.market, this.loadingMcap, this.errorMcap);
    this.load('altseason', this.metrics.getAltseason(), this.alt, this.loadingAlt, this.errorAlt);
    this.load('avgRsi', this.metrics.getAverageRsi(), this.avgRsi, this.loadingAvgRsi, this.errorAvgRsi);
  }

  private load(key: MetricCard['key'], source: Observable<MetricCard>, value: WritableSignal<MetricCard | null>,
               loading: WritableSignal<boolean>, error: WritableSignal<string | null>) {
    if (this.requests.get(key) && !this.requests.get(key)!.closed) return;
    loading.set(value() === null);
    const failed = () => {
      loading.set(false);
      const previous = value();
      if (previous && Date.parse(previous.expiresAt) > Date.now()) {
        value.set({ ...previous, stale: true });
        error.set(null);
      } else { value.set(null); error.set('Veri alınamadı / geçerli veri yok'); }
    };
    this.requests.set(key, source.pipe(timeout(25_000)).subscribe({
      next: data => {
        if (!this.valid(data, key)) { failed(); return; }
        value.set({ ...data, stale: data.stale || Date.parse(data.freshUntil) <= Date.now() });
        error.set(null); loading.set(false);
      }, error: failed
    }));
  }

  private valid(data: MetricCard, key: MetricCard['key']): boolean {
    if (!data) return false;
    const expected = key === 'altseason' ? 50 : key === 'avgRsi' ? 2 : 1;
    const fetched = Date.parse(data.fetchedAt), fresh = Date.parse(data.freshUntil), expires = Date.parse(data.expiresAt);
    const maxAge = (key === 'marketCap' ? 1 : key === 'altseason' ? 6 : 48) * 3_600_000;
    const observed = data.asOf == null ? null : Date.parse(data.asOf);
    return data.key === key && Number.isFinite(data.value) &&
      (key === 'marketCap' ? data.value > 0 : data.value >= 0 && data.value <= 100) &&
      (data.change24h == null || Number.isFinite(data.change24h) && data.change24h >= -100) &&
      data.sampleCount === expected && data.expectedCount === expected &&
      !!data.source && !!data.period && !!data.methodologyVersion && typeof data.stale === 'boolean' &&
      Number.isFinite(fetched) && Number.isFinite(fresh) && Number.isFinite(expires) &&
      fresh <= expires && expires > Date.now() && expires <= fetched + maxAge &&
      fetched <= Date.now() + 60_000 &&
      (observed === null ? key === 'marketCap' || key === 'altseason' :
        Number.isFinite(observed) && observed <= fetched && expires <= observed + maxAge) &&
      (key !== 'fng' || ['Extreme Fear', 'Fear', 'Neutral', 'Greed', 'Extreme Greed'].includes(data.classification ?? ''));
  }

  private expireValues() {
    const pairs: [WritableSignal<MetricCard | null>, WritableSignal<string | null>][] = [
      [this.fng, this.error], [this.market, this.errorMcap], [this.alt, this.errorAlt], [this.avgRsi, this.errorAvgRsi]
    ];
    for (const [value, error] of pairs) {
      const data = value();
      if (!data) continue;
      if (Date.parse(data.expiresAt) <= Date.now()) {
        value.set(null); error.set(data.key === 'marketCap' ? 'Veri alınamadı / geçerli veri yok' : 'Veri güncelliğini yitirdi');
      } else if (!data.stale && Date.parse(data.freshUntil) <= Date.now()) value.set({ ...data, stale: true });
    }
  }

  // ==================== COLOR TOKENS ====================
  // Anlamsal renk haritası — chart zone renkleriyle birebir eşleşir
  private static readonly ALT_TOKENS = {
    altseason:    { bg: '#7c3aed', text: '#fff', label: 'Altcoin üstünlüğü'     }, // mor — zone rengiyle uyumlu
    neutral:      { bg: '#4b5563', text: '#fff', label: 'Karışık'       }, // nötr gri
    bitcoin:      { bg: '#92400e', text: '#fff', label: 'BTC üstünlüğü'}, // kahve — zone rengiyle uyumlu
  } as const;

  private static readonly RSI_TOKENS = {
    overbought: { bg: '#b91c1c', text: '#fff', label: 'Overbought' }, // kırmızı — zone rengiyle uyumlu
    neutral:    { bg: '#4b5563', text: '#fff', label: 'Neutral'    }, // nötr gri
    oversold:   { bg: '#0284c7', text: '#fff', label: 'Oversold'   }, // mavi — zone rengiyle uyumlu
  } as const;

  private static readonly FNG_TOKENS = {
    extremeFear:  { bg: '#b91c1c', text: '#fff', label: 'Extreme Fear'  },
    fear:         { bg: '#c2410c', text: '#fff', label: 'Fear'          },
    neutral:      { bg: '#a16207', text: '#fff', label: 'Neutral'       },
    greed:        { bg: '#15803d', text: '#fff', label: 'Greed'         },
    extremeGreed: { bg: '#166534', text: '#fff', label: 'Extreme Greed' },
  } as const;

  private getAltToken(v?: number | null) {
    const T = HeroComponent.ALT_TOKENS;
    if (v == null)  return T.neutral;
    if (v >= 75)    return T.altseason;
    if (v <= 25)    return T.bitcoin;
    return T.neutral;
  }

  private getRsiToken(v?: number | null) {
    const T = HeroComponent.RSI_TOKENS;
    if (v == null)  return T.neutral;
    if (v >= 70)    return T.overbought;
    if (v <= 30)    return T.oversold;
    return T.neutral;
  }

  private getFngToken() {
    const tokens = Object.values(HeroComponent.FNG_TOKENS);
    return tokens.find(t => t.label === this.fng()?.classification);
  }

  // Public helpers tüketen template'e açık
  badgeText(v?: number | null): string  { return this.getAltToken(v).label; }
  badgeColor(v?: number | null): string { return this.getAltToken(v).bg;    }

  go(idx: 0 | 1) {
    if (idx === this.current()) return;
    this.direction.set(idx > this.current() ? 'right' : 'left');
    this.current.set(idx);
  }

  // On mobile (≤768px), arrows cycle through: Intro → M0 → M1 → M2 → M3 → Intro → ...
  next() {
    const onMobile = typeof window !== 'undefined' && window.innerWidth <= 576;
    if (onMobile) {
      if (this.current() === 1) {
        if (this.currentMetric() < 3) {
          this.metricDirection.set('left');
          this.currentMetric.update(i => i + 1);
          return;
        } else {
          // M3 → back to intro, reset metric for next entry
          this.currentMetric.set(0);
          this.direction.set('left');
          this.current.set(0);
          return;
        }
      } else {
        // Intro → M0
        this.currentMetric.set(0);
        this.direction.set('left');
        this.current.set(1);
        return;
      }
    }
    this.direction.set('left');
    this.current.set(this.current() === 0 ? 1 : 0);
  }

  // On mobile, reverse cycle: Intro → M3 → M2 → M1 → M0 → Intro → ...
  prev() {
    const onMobile = typeof window !== 'undefined' && window.innerWidth <= 576;
    if (onMobile) {
      if (this.current() === 1) {
        if (this.currentMetric() > 0) {
          this.metricDirection.set('right');
          this.currentMetric.update(i => i - 1);
          return;
        } else {
          // M0 → back to intro
          this.direction.set('right');
          this.current.set(0);
          return;
        }
      } else {
        // Intro → M3 (enter from the end when going backwards)
        this.currentMetric.set(3);
        this.direction.set('right');
        this.current.set(1);
        return;
      }
    }
    this.direction.set('right');
    this.current.set(this.current() === 0 ? 1 : 0);
  }

  private touchOrigin: { x: number; y: number } | null = null;
  private suppressClickUntil = 0;

  startSwipe(event: TouchEvent): void {
    this.touchOrigin = event.touches.length === 1
      ? { x: event.touches[0].clientX, y: event.touches[0].clientY } : null;
  }

  cancelSwipe(): void { this.touchOrigin = null; }

  finishSwipe(event: TouchEvent): void {
    const origin = this.touchOrigin;
    this.touchOrigin = null;
    if (!origin || event.changedTouches.length !== 1) return;
    const dx = event.changedTouches[0].clientX - origin.x;
    const dy = event.changedTouches[0].clientY - origin.y;
    if (Math.abs(dx) < 45 || Math.abs(dx) < Math.abs(dy) * 1.3) return;
    this.suppressClickUntil = Date.now() + 400;
    if (dx < 0) this.next(); else this.prev();
  }

  guardSwipeClick(event: MouseEvent): void {
    if (Date.now() < this.suppressClickUntil) {
      event.preventDefault(); event.stopPropagation();
    }
  }

  marketChangeWidth(value: number | null | undefined): number {
    return value == null || !Number.isFinite(value) ? 0 : Math.min(Math.abs(value), 10) * 5;
  }

  toggleFlip(card: string): void {
    if (Date.now() < this.suppressClickUntil) return;
    this.flippedCards.update(s => ({ ...s, [card]: !s[card] }));
  }

  prevMetric() { this.metricDirection.set('right'); this.currentMetric.update(i => i === 0 ? 3 : i - 1); }
  nextMetric() { this.metricDirection.set('left');  this.currentMetric.update(i => i === 3 ? 0 : i + 1); }
  goMetric(idx: number) { this.metricDirection.set(idx > this.currentMetric() ? 'left' : 'right'); this.currentMetric.set(idx); }

  // RSI status label — token'dan gelir, zone rengiyle uyumlu
  getRsiLabel(v?: number | null): string    { return this.getRsiToken(v).label; }
  getRsiBgColor(v?: number | null): string  { return this.getRsiToken(v).bg;    }

  // FNG badge helpers — gauge segment rengiyle uyumlu
  getFngBadgeLabel(v?: number | null): string   { return this.getFngToken()?.label ?? '—'; }
  getFngBadgeColor(v?: number | null): string   { return this.getFngToken()?.bg ?? '#6b7280';    }


  //basit kısaltma helper'ı (1.2K / 3.4M / 1.1B / 2.0T)
  short(n?: number | null): string {
    if (n == null) return '-';
    const abs = Math.abs(n);
    const sign = n < 0 ? '-' : '';
    if (abs >= 1e12) return sign + (abs / 1e12).toFixed(2) + 'T';
    if (abs >= 1e9)  return sign + (abs / 1e9 ).toFixed(2) + 'B';
    if (abs >= 1e6)  return sign + (abs / 1e6 ).toFixed(2) + 'M';
    if (abs >= 1e3)  return sign + (abs / 1e3 ).toFixed(2) + 'K';
    return sign + abs.toFixed(0);
  }

  // ==================== SVG HELPER METHODS ====================

  /**
   * Calculate needle rotation for FNG gauge (0-100 → -90 to +90 degrees)
   * 0 = left (-90°), 50 = middle (0°), 100 = right (+90°)
   */
  calculateFngNeedle(value?: number | null): number {
    if (value == null) return -90;
    const normalized = Math.max(0, Math.min(100, value));
    return -90 + (normalized * 1.8); // 0-100 → -90 to +90 (semicircle from left to right)
  }

  /**
   * Get Fear & Greed label based on value — token ile senkronize
   */
  getFngLabel(value?: number | null): string {
    return this.getFngToken()?.label ?? '—';
  }

  /**
   * Get progress dot color based on altseason value — zone rengiyle uyumlu
   */
  getAltProgressColor(value?: number | null): string {
    return this.getAltToken(value).bg;
  }

  /**
   * Calculate progress bar position for Altseason (0-100 scale, maps to 0-200 SVG units)
   */
  calculateAltProgress(value?: number | null): number {
    if (value == null) return 100;
    const normalized = Math.max(0, Math.min(100, value));
    return (normalized / 100) * 200;
  }

  /**
   * Calculate RSI cursor position (0-100 scale, maps to 0-200 SVG units)
   */
  calculateRsiPosition(value?: number | null): number {
    if (value == null) return 100;
    const normalized = Math.max(0, Math.min(100, value));
    return (normalized / 100) * 200;
  }
}
