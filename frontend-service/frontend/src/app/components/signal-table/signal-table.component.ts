import { DashboardViewService } from '../../services/dashboard-view.service';
import { visiblePolling } from '../../services/visible-polling';
import { CoinSymbolComponent } from '../coin-symbol/coin-symbol.component';
import { TranslatePipe } from '../../i18n/translate.pipe';
import { Component, HostListener, inject, OnDestroy, OnInit, DoCheck, ChangeDetectionStrategy } from '@angular/core';
import { Observable, Subscription, timeout } from 'rxjs';
import { CommonModule } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { LanguageService } from '../../i18n/language.service';
import { SignalService } from '../../services/signal.service';
import { BinancePriceService } from '../../services/binance-price.service';
import { Signal } from '../../models/signal.model';
import { SignalFilter, SignalPagedResponse, SignalMarket } from '../../models/signal-filter.model';
import { environment } from '../../../environments/environment';
import { BistPreviewComponent } from '../bist-preview/bist-preview.component';

@Component({
  selector: 'app-signal-table',
  standalone: true,
  imports: [TranslatePipe, CommonModule, FormsModule, CoinSymbolComponent, BistPreviewComponent],
  templateUrl: './signal-table.component.html',
  changeDetection: ChangeDetectionStrategy.Eager,
  styleUrls: ['./signal-table.component.css', './market-selector.css', './data-notice.css']
})
export class SignalTableComponent implements OnInit, OnDestroy, DoCheck {
  readonly language = inject(LanguageService);
  private renderNow = Date.now();

  ngDoCheck(): void {
    // One clock snapshot for the render and its development verification pass.
    // Template getters must not cross a minute/year/validity boundary mid-pass.
    this.renderNow = Date.now();
  }
  // Top signals section (now derived from filtered results)
  top3Signals: Signal[] = [];

  // Main table data
  signals: Signal[] = [];
  pagedResponse: SignalPagedResponse | null = null;

  // History tab data
  historySignals: Signal[] = [];
  historyPagedResponse: SignalPagedResponse | null = null;
  historyCurrentPage: number = 1;
  historyPageSize: number = 10;
  isHistoryLoading: boolean = false;

  // Active tab
  activeTab: 'open' | 'closed' = 'open';

  // All signals for multi-timeframe availability check
  allTimeframeSignals: Map<string, Signal[]> = new Map();

  selectedMarket: SignalMarket = 'spot';
  readonly bistPreviewEnabled = environment.bistAnalysisEnabled;
  bistPreview = false;

  showBistPreview(): void {
    if (!this.bistPreviewEnabled) return;
    this.bistPreview = true;
    this.requests.forEach(request => request.unsubscribe());
    this.requests.clear();
    this.closeReasonPopover();
  }

  // Filter state
  selectedTimeframe: '15m' | '1h' | '4h' | '1d' = '15m';
  symbolSearch: string = '';
  selectedDirection: 'BUY' | 'SELL' | '' = '';
  minStrength: number = 0;
  minStrengthPresets = [0, 60, 70, 80, 90]; // Quick filter presets
  currentPage: number = 1;
  pageSize: number = 10;

  signalsError: string | null = null;
  historyError: string | null = null;
  topError: string | null = null;
  pricesError: string | null = null;
  availabilityError: string | null = null;
  private availabilityIssues = new Map<string, string>();

  get dataNotice(): string | null {
    const mainError = this.activeTab === 'open' ? this.signalsError : this.historyError;
    if (mainError || this.topError) return 'Some data could not be updated.';
    if (this.activeTab === 'open' && this.pricesError) return 'Current prices are unavailable.';
    return this.availabilityError;
  }

  get hasRetainedErrorData(): boolean {
    return !!((this.topError && this.top3Signals.length) ||
      (this.activeTab === 'open' && this.signalsError && this.signals.length) ||
      (this.activeTab === 'closed' && this.historyError && this.historySignals.length));
  }

  get isDataRefreshing(): boolean {
    return [...this.requests.values()].some(request => !request.closed);
  }

  retryFailedData(): void {
    if (this.destroyed || this.bistPreview || this.isDataRefreshing) return;
    if (this.signalsError || this.topError) this.loadFilteredSignals(true);
    if (this.historyError) this.loadHistorySignals(true);
    if (this.availabilityError) this.loadMultiTimeframeData(true);
    if (this.pricesError) this.refreshPrices(true);
  }

  private destroyed = false;
  private requests = new Map<string, Subscription>();
  private priceSymbolsKey = '';

  private request<T>(key: string, source: Observable<T>, next: (value: T) => void,
                     error: () => void, background = false): void {
    if (this.destroyed) return;
    const previous = this.requests.get(key);
    if (background && previous && !previous.closed) return;
    previous?.unsubscribe();
    this.requests.set(key, source.pipe(timeout(15_000)).subscribe({ next, error }));
  }

  // Loading state
  isLoading: boolean = false;

  // Binance güncel fiyatları
  currentPrices: Map<string, number> = new Map();
  private priceRefreshInterval?: Subscription;
  private lastAvailabilityRefresh = 0;
  private readonly PRICE_REFRESH_MS = 30_000;

  // Popover state for reasons display
  openPopoverId: string | null = null;
  popoverPosition: { top: number; left: number } | null = null;
  private scrollListener: (() => void) | null = null;

  private signalService = inject(SignalService);
  private binancePriceService = inject(BinancePriceService);

  private readonly view = inject(DashboardViewService);
  private unregisterView?: () => void;
  ngAfterViewChecked(): void {
    if (!this.bistPreview && !this.isLoading && !this.isHistoryLoading) this.view.restoreViewport();
  }
  ngOnInit() {
    const saved = this.view.read('crypto');
    if (saved['selectedMarket'] === 'spot' || saved['selectedMarket'] === 'usdt_perpetual') this.selectedMarket = saved['selectedMarket'];
    this.bistPreview = this.bistPreviewEnabled && saved['bistPreview'] === true;
    if (saved['activeTab'] === 'open' || saved['activeTab'] === 'closed') this.activeTab = saved['activeTab'];
    if (['15m','1h','4h','1d'].includes(saved['selectedTimeframe'] as string)) this.selectedTimeframe = saved['selectedTimeframe'] as typeof this.selectedTimeframe;
    if (typeof saved['symbolSearch'] === 'string') this.symbolSearch = saved['symbolSearch'].slice(0,100);
    if (['','BUY','SELL'].includes(saved['selectedDirection'] as string)) this.selectedDirection = saved['selectedDirection'] as typeof this.selectedDirection;
    if (this.minStrengthPresets.includes(saved['minStrength'] as number)) this.minStrength = saved['minStrength'] as number;
    for (const key of ['pageSize','historyPageSize'] as const) if ([10,25,50,100].includes(saved[key] as number)) this[key] = saved[key] as number;
    for (const key of ['currentPage','historyCurrentPage'] as const) if (Number.isInteger(saved[key]) && Number(saved[key]) > 0 && Number(saved[key]) <= 100000) this[key] = saved[key] as number;
    this.unregisterView = this.view.register('crypto', () => ({ selectedMarket:this.selectedMarket, bistPreview:this.bistPreview, activeTab:this.activeTab,
      selectedTimeframe:this.selectedTimeframe, symbolSearch:this.symbolSearch, selectedDirection:this.selectedDirection, minStrength:this.minStrength,
      pageSize:this.pageSize, historyPageSize:this.historyPageSize, currentPage:this.currentPage, historyCurrentPage:this.historyCurrentPage }));
    let firstRefresh = true;
    this.priceRefreshInterval = visiblePolling(this.PRICE_REFRESH_MS, () => {
      if (this.bistPreview) return;
      this.loadFilteredSignals(!firstRefresh);
      this.loadHistorySignals(!firstRefresh);
      if (firstRefresh || Date.now() - this.lastAvailabilityRefresh >= 60_000)
        this.loadMultiTimeframeData(!firstRefresh);
      firstRefresh = false;
    });
  }

  ngOnDestroy(): void {
    this.unregisterView?.();
    this.destroyed = true;
    this.requests.forEach(request => request.unsubscribe());
    this.requests.clear();
    this.closeReasonPopover();
    this.priceRefreshInterval?.unsubscribe();
  }

  loadMultiTimeframeData(background = false): void {
    if (this.destroyed) return;
    this.lastAvailabilityRefresh = Date.now();
    if (!background) this.allTimeframeSignals.clear();
    if (!background) { this.availabilityIssues.clear(); this.availabilityError = null; }
    // Load all timeframes to show availability badges on symbols
    const timeframes: Array<'15m' | '1h' | '4h' | '1d'> = ['15m', '1h', '4h', '1d'];
    timeframes.forEach(tf => {
      const filter: SignalFilter = {
        market: this.selectedMarket,
        timeframe: tf,
        page: 1,
        pageSize: 1000, // Bounded availability snapshot; warn if truncated.
        status: 'open',
        minStrength: this.minStrength > 0 ? this.minStrength : undefined,
        symbol: this.symbolSearch || undefined,
        direction: this.selectedDirection ? (this.selectedDirection as 'BUY' | 'SELL') : undefined
      };
      this.request(`availability-${tf}`, this.signalService.getFilteredSignals(filter), data => {
        this.allTimeframeSignals.set(tf, data.items ?? []);
        this.availabilityIssues.delete(tf);
        if (data.totalCount > (data.items?.length ?? 0)) {
          this.availabilityIssues.set(tf, 'Some timeframe badges may be incomplete because the result limit was reached.');
        }
        this.availabilityError = [...this.availabilityIssues.values()][0] ?? null;
      }, () => {
        this.allTimeframeSignals.delete(tf);
        this.availabilityIssues.set(tf, 'Timeframe availability could not be updated.');
        this.availabilityError = [...this.availabilityIssues.values()][0] ?? null;
      }, background);
    });
  }

  loadFilteredSignals(background = false): void {
    if (this.destroyed) return;
    if (!background) {
      this.signals = [];
      this.top3Signals = [];
      this.pagedResponse = null;
      this.requests.get('prices')?.unsubscribe();
      this.currentPrices.clear();
      this.closeReasonPopover();
    }
    if (!background) { this.signalsError = null; this.topError = null; }
    if (!background) this.isLoading = true;

    const filter: SignalFilter = {
      market: this.selectedMarket,
      timeframe: this.selectedTimeframe,
      symbol: this.symbolSearch || undefined,
      direction: this.selectedDirection ? (this.selectedDirection as 'BUY' | 'SELL') : undefined,
      minStrength: this.minStrength > 0 ? this.minStrength : undefined,
      status: 'open',
      page: this.currentPage,
      pageSize: this.pageSize
    };

    this.request('signals', this.signalService.getFilteredSignals(filter), data => {
      this.signalsError = null;
      this.pagedResponse = data;
      this.signals = data.items ?? [];
      if (this.activeTab === 'open') this.reconcilePopover(this.signals);
      this.isLoading = false;
      if (!document.hidden) this.refreshPrices(background);
    }, () => {
      this.signalsError = 'Signals could not be updated. Any displayed data is from the last successful request.';
      this.isLoading = false;
    }, background);

    // Server ranks the complete filtered set before applying the top-three limit.
    this.request('top', this.signalService.getTopSignals(filter), items => {
      this.topError = null;
      this.top3Signals = items.filter(s => this.isActionable(s));
    }, () => {
      this.topError = 'Top signals could not be updated.';
    }, background);
  }

  loadHistorySignals(background = false): void {
    if (this.destroyed) return;
    if (!background) {
      this.historySignals = [];
      this.historyPagedResponse = null;
      this.closeReasonPopover();
    }
    if (!background) this.historyError = null;
    if (!background) this.isHistoryLoading = true;
    const filter: SignalFilter = {
      market: this.selectedMarket,
      timeframe: this.selectedTimeframe,
      symbol: this.symbolSearch || undefined,
      direction: this.selectedDirection || undefined,
      minStrength: this.minStrength > 0 ? this.minStrength : undefined,
      status: 'closed', page: this.historyCurrentPage, pageSize: this.historyPageSize
    };
    this.request('history', this.signalService.getFilteredSignals(filter), data => {
      this.historyError = null;
      this.historyPagedResponse = data;
      this.historySignals = data.items ?? [];
      if (this.activeTab === 'closed') this.reconcilePopover(this.historySignals);
      this.isHistoryLoading = false;
    }, () => {
      this.historyError = 'History could not be updated. Any displayed data is from the last successful request.';
      this.isHistoryLoading = false;
    }, background);
  }

  onTabChange(tab: 'open' | 'closed'): void {
    this.closeReasonPopover();
    this.activeTab = tab;
    if (tab === 'closed') {
      this.loadHistorySignals();
    }
  }

  onPageSizeChange(size: number): void {
    if (![10, 25, 50, 100].includes(size)) return;
    if (this.activeTab === 'closed') {
      this.historyPageSize = size;
      this.historyCurrentPage = 1;
      this.loadHistorySignals();
    } else {
      this.pageSize = size;
      this.currentPage = 1;
      this.loadFilteredSignals();
    }
  }

  onHistoryPageChange(newPage: number): void {
    if (newPage >= 1 && (this.historyPagedResponse?.totalPages || 0) >= newPage) {
      this.historyCurrentPage = newPage;
      this.loadHistorySignals();
    }
  }

  updateTop3Signals(allFilteredItems: Signal[]): void {
    // Derive top 3 from FULL filtered result (before pagination)
    // Receives all items matching current filters from first large page request
    if (!allFilteredItems || allFilteredItems.length === 0) {
      this.top3Signals = [];
      return;
    }
    // Sort by strength desc, then openedAt desc (same as backend logic)
    const sorted = [...allFilteredItems]
      .sort((a, b) => {
        const strengthDiff = b.strength - a.strength;
        if (strengthDiff !== 0) return strengthDiff;
        return new Date(b.openedAt).getTime() - new Date(a.openedAt).getTime();
      })
      .slice(0, 3);
    this.top3Signals = sorted;
  }

  onMarketChange(market: SignalMarket): void {
    if (market === this.selectedMarket && !this.bistPreview) return;
    this.bistPreview = false;
    this.requests.forEach(request => request.unsubscribe());
    this.requests.clear();
    this.selectedMarket = market;
    this.currentPrices.clear();
    this.priceSymbolsKey = '';
    this.pricesError = null;
    this.currentPage = 1;
    this.historyCurrentPage = 1;
    this.loadFilteredSignals();
    this.loadHistorySignals();
    this.loadMultiTimeframeData();
  }

  onTimeframeChange(timeframe: '15m' | '1h' | '4h' | '1d'): void {
    this.selectedTimeframe = timeframe;
    this.currentPage = 1;
    this.historyCurrentPage = 1;
    this.loadFilteredSignals();
    this.loadHistorySignals();
    this.loadMultiTimeframeData();
  }

  onSymbolSearchChange(): void {
    this.currentPage = 1;
    this.historyCurrentPage = 1;
    this.loadFilteredSignals();
    this.loadHistorySignals();
    this.loadMultiTimeframeData();
  }

  onDirectionChange(): void {
    this.currentPage = 1;
    this.historyCurrentPage = 1;
    this.loadFilteredSignals();
    this.loadHistorySignals();
    this.loadMultiTimeframeData();
  }

  onStrengthChange(): void {
    this.currentPage = 1;
    this.historyCurrentPage = 1;
    this.loadFilteredSignals();
    this.loadHistorySignals();
    this.loadMultiTimeframeData();
  }

  onStrengthPresetChange(preset: number): void {
    this.minStrength = preset;
    this.currentPage = 1;
    this.historyCurrentPage = 1;
    this.loadFilteredSignals();
    this.loadHistorySignals();
    this.loadMultiTimeframeData();
  }

  onPageChange(newPage: number): void {
    if (newPage >= 1 && (this.pagedResponse?.totalPages || 0) >= newPage) {
      this.currentPage = newPage;
      this.loadFilteredSignals();
    }
  }

  formatPrice(value: number | null | undefined): string {
    if (value == null || !Number.isFinite(value) || value < 0) return '—';
    // Preserve very small legacy prices instead of displaying a false zero.
    if (value > 0 && value < 1e-20) return value.toString();
    return value.toLocaleString('en-US', {
      useGrouping: false,
      minimumFractionDigits: 5,
      maximumFractionDigits: 20
    });
  }

  formatDateTime(dateString: string): string {
    const date = new Date(dateString);
    return date.toLocaleString(this.language.locale(), {
      year: '2-digit',
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
      second: '2-digit',
      hour12: false
    });
  }

  formatCompactDateTime(dateString: string): string {
    const date = new Date(dateString);
    if (!Number.isFinite(date.getTime())) return '—';
    const day = date.toLocaleDateString(this.language.locale(), {
      day: '2-digit', month: 'short',
      ...(date.getFullYear() !== new Date(this.renderNow).getFullYear() ? { year: 'numeric' as const } : {})
    });
    const time = date.toLocaleTimeString(this.language.locale(), { hour: '2-digit', minute: '2-digit', hour12: false });
    return `${day} · ${time}`;
  }

  formatRiskReward(value: number): string {
    return value.toFixed(2);
  }

  getDirectionLabel(direction: string): string {
    // Map BUY->LONG, SELL->SHORT for display
    return direction === 'BUY' ? 'LONG' : direction === 'SELL' ? 'SHORT' : direction;
  }

  // Reason labels mapping (English code → English label)
  private reasonLabels: { [key: string]: string } = {
    // Trend
    'TREND_PERFECT': 'Perfect Trend',
    'TREND_UP': 'Uptrend',
    'TREND_DOWN': 'Downtrend',
    'TREND_STRONG': 'Strong Trend',
    'TREND_WEAK': 'Weak Trend',

    // Momentum
    'MOMENTUM_STRONG': 'Strong Momentum',
    'MOMENTUM_GOOD': 'Good Momentum',
    'MOMENTUM_WEAK': 'Weak Momentum',
    'MOMENTUM_BULLISH': 'Bullish Momentum',
    'MOMENTUM_BEARISH': 'Bearish Momentum',

    // ADX
    'ADX_VERY_STRONG': 'Very Strong',
    'ADX_STRONG': 'Strong Signal',
    'ADX_MODERATE': 'Moderate Signal',
    'ADX_WEAK': 'Weak Signal',

    // RSI
    'RSI_OPTIMAL': 'Optimal RSI',
    'RSI_HEALTHY': 'Healthy RSI',
    'RSI_OVERSOLD': 'Oversold',
    'RSI_OVERBOUGHT': 'Overbought',
    'RSI_NEUTRAL': 'Neutral RSI',

    // MACD
    'MACD_BULLISH': 'Bullish MACD',
    'MACD_BEARISH': 'Bearish MACD',
    'MACD_CROSS_UP': 'MACD Crossover Up',
    'MACD_CROSS_DOWN': 'MACD Crossover Down',

    // Volume
    'VOLUME_HIGH': 'High Volume',
    'VOLUME_LOW': 'Low Volume',
    'VOLUME_SPIKE': 'Volume Spike'
  };

  // Reason color mapping by category
  private reasonColors: { [key: string]: { bg: string; color: string; border: string } } = {
    TREND: {
      bg: 'rgba(0, 211, 149, 0.12)',
      color: '#00d395',
      border: 'rgba(0, 211, 149, 0.25)'
    },
    MOMENTUM: {
      bg: 'rgba(139, 92, 246, 0.12)',
      color: '#a78bfa',
      border: 'rgba(139, 92, 246, 0.25)'
    },
    ADX: {
      bg: 'rgba(251, 146, 60, 0.12)',
      color: '#fb923c',
      border: 'rgba(251, 146, 60, 0.25)'
    },
    RSI: {
      bg: 'rgba(250, 204, 21, 0.12)',
      color: '#fbbf24',
      border: 'rgba(250, 204, 21, 0.25)'
    },
    MACD: {
      bg: 'rgba(56, 189, 248, 0.12)',
      color: '#38bdf8',
      border: 'rgba(56, 189, 248, 0.25)'
    },
    VOLUME: {
      bg: 'rgba(244, 114, 182, 0.12)',
      color: '#f472b6',
      border: 'rgba(244, 114, 182, 0.25)'
    }
  };

  getDirectionClass(direction: string): string {
    if (direction === 'BUY') return 'badge-success';
    if (direction === 'SELL') return 'badge-danger';
    return 'badge-secondary';
  }

  // Get Turkish label for reason code with fallback
  getReasonLabel(reason: string): string {
    if (this.reasonLabels[reason]) {
      return this.language.translate(this.reasonLabels[reason]);
    }
    // Fallback: replace underscores with spaces and capitalize
    return this.language.translate(reason
      .replace(/_/g, ' ')
      .split(' ')
      .map(word => word.charAt(0).toUpperCase() + word.slice(1).toLowerCase())
      .join(' '));
  }

  // Get category of reason (TREND, MOMENTUM, ADX, RSI, MACD, VOLUME)
  getReasonCategory(reason: string): string {
    if (reason.startsWith('TREND')) return 'TREND';
    if (reason.startsWith('MOMENTUM')) return 'MOMENTUM';
    if (reason.startsWith('ADX')) return 'ADX';
    if (reason.startsWith('RSI')) return 'RSI';
    if (reason.startsWith('MACD')) return 'MACD';
    if (reason.startsWith('VOLUME')) return 'VOLUME';
    return 'MACD'; // default
  }

  // Get CSS class for reason badge based on category
  getReasonBadgeClass(reason: string): string {
    const category = this.getReasonCategory(reason);
    return `reason-badge-${category.toLowerCase()}`;
  }

  // Get inline styles for reason badge
  getReasonBadgeStyle(reason: string) {
    const category = this.getReasonCategory(reason);
    const colors = this.reasonColors[category];
    return {
      background: colors.bg,
      color: colors.color,
      borderColor: colors.border
    };
  }

  getReasonSummary(reasons: string[]): string {
    if (!reasons || reasons.length === 0) return '-';
    if (reasons.length === 1) return this.getReasonLabel(reasons[0]);
    return `${this.getReasonLabel(reasons[0])} +${reasons.length - 1}`;
  }

  getReasonTooltip(reasons: string[]): string {
    return reasons.join(', ');
  }

  getRelativeFreshness(dateString: string): string {
    const date = new Date(dateString);
    const diffMs = this.renderNow - date.getTime();
    const diffMins = Math.floor(diffMs / 60000);
    const diffHours = Math.floor(diffMs / 3600000);
    const diffDays = Math.floor(diffMs / 86400000);

    if (!Number.isFinite(diffMs)) return '—';
    if (diffMins < 1) return this.language.translate('now');
    if (diffMins < 60) return this.language.translate('{n}m ago', { n: diffMins });
    if (diffHours < 24) return this.language.translate('{n}h ago', { n: diffHours });
    return this.language.translate('{n}d ago', { n: diffDays });
  }

  getActiveTimeframes(symbol: string): string[] {
    const active: string[] = [];
    const timeframes: Array<'15m' | '1h' | '4h' | '1d'> = ['15m', '1h', '4h', '1d'];
    timeframes.forEach(tf => {
      if (tf !== this.selectedTimeframe) {
        const signals = this.allTimeframeSignals.get(tf) ?? [];
        if (signals.some(s => s.symbol === symbol && this.isActionable(s) && s.tpHit == null && s.slHit == null &&
          s.strength >= this.minStrength && (!this.selectedDirection || s.direction === this.selectedDirection))) {
          active.push(tf);
        }
      }
    });
    return active;
  }

  /**
   * Desktop pagination — always returns exactly 7 items when totalPages > 7.
   * Layout stays stable as the user navigates.
   *
   *  cur ≤ 4        → [1, 2, 3, 4, 5, -1, total]
   *  cur ≥ total-3  → [1, -1, t-4, t-3, t-2, t-1, total]
   *  middle         → [1, -1, cur-1, cur, cur+1, -1, total]
   */
  getPageNumbers(): number[] {
    if (!this.pagedResponse) return [1];
    const total = this.pagedResponse.totalPages;
    const cur   = this.currentPage;
    if (total <= 7) return Array.from({ length: total }, (_, i) => i + 1);
    if (cur <= 4)          return [1, 2, 3, 4, 5, -1, total];
    if (cur >= total - 3)  return [1, -1, total - 4, total - 3, total - 2, total - 1, total];
    return [1, -1, cur - 1, cur, cur + 1, -1, total];
  }

  /**
   * Mobile pagination — always returns exactly 5 items when totalPages > 5.
   * Page 1 is always pinned as the first button.
   *
   *  cur <= 2       → [1, 2, 3, -1, total]
   *  cur >= total-1 → [1, -1, total-2, total-1, total]
   *  middle         → [1, -1, cur, -1, total]
   */
  getMobilePageNumbers(): number[] {
    return this.mobilePageNumbers(this.pagedResponse?.totalPages ?? 0, this.currentPage);
  }

  getHistoryMobilePageNumbers(): number[] {
    return this.mobilePageNumbers(this.historyPagedResponse?.totalPages ?? 0, this.historyCurrentPage);
  }

  private mobilePageNumbers(total: number, cur: number): number[] {
    if (total <= 5) return Array.from({ length: total }, (_, i) => i + 1);
    if (cur <= 2)          return [1, 2, 3, -1, total];
    if (cur >= total - 1)  return [1, -1, total - 2, total - 1, total];
    return [1, -1, cur, -1, total];
  }

  getHistoryPageNumbers(): number[] {
    if (!this.historyPagedResponse) return [1];
    const total = this.historyPagedResponse.totalPages;
    const cur   = this.historyCurrentPage;
    if (total <= 7) return Array.from({ length: total }, (_, i) => i + 1);
    if (cur <= 4)          return [1, 2, 3, 4, 5, -1, total];
    if (cur >= total - 3)  return [1, -1, total - 4, total - 3, total - 2, total - 1, total];
    return [1, -1, cur - 1, cur, cur + 1, -1, total];
  }

  getMin = Math.min;

  trackBySignalId = (_: number, item: Signal) => item.id;

  // Popover position for fixed positioning

  // Popover methods for reasons display
  toggleReasonPopover(popoverId: string, event?: Event): void {
    if (event && event.target && this.openPopoverId !== popoverId) {
      const element = (event.currentTarget || event.target) as HTMLElement;
      this.popoverPosition = this.reasonPopoverPosition(element.getBoundingClientRect());

      // Add scroll listener to update position
      this.setupScrollListener();
      this.openPopoverId = popoverId;
    } else {
      this.closeReasonPopover();
    }
  }

  private reasonPopoverPosition(rect: DOMRect): { top: number; left: number } {
    const margin = 12;
    const width = Math.min(260, window.innerWidth - margin * 2);
    const height = Math.min(220, window.innerHeight - margin * 2);
    return {
      left: Math.max(margin, Math.min(rect.left + rect.width / 2 - width / 2,
        window.innerWidth - width - margin)),
      top: Math.max(margin, Math.min(rect.bottom + 8, window.innerHeight - height - margin))
    };
  }

  private setupScrollListener(): void {
    if (this.scrollListener) return; // Already set up

    this.scrollListener = () => {
      // Update popover position on scroll
      const badge = document.querySelector(`[data-popover-id="${this.openPopoverId}"]`) as HTMLElement;
      if (badge) {
        this.popoverPosition = this.reasonPopoverPosition(badge.getBoundingClientRect());
      }
    };

    window.addEventListener('scroll', this.scrollListener, true);
  }

  @HostListener('document:click', ['$event'])
  closePopoverOutside(event: Event): void {
    if (this.openPopoverId && event.target instanceof Element && !event.target.closest('.reasons-cell')) {
      this.closeReasonPopover();
    }
  }

  private reconcilePopover(signals: Signal[]): void {
    if (this.openPopoverId && !signals.some(s => this.getReasonPopoverId(s) === this.openPopoverId)) {
      this.closeReasonPopover();
    }
  }

  @HostListener('document:keydown.escape')
  closeReasonPopover(): void {
    if (document.activeElement?.closest('.reasons-popover') && this.openPopoverId) {
      document.querySelector<HTMLElement>(`[data-popover-id="${this.openPopoverId}"]`)?.focus();
    }
    this.openPopoverId = null;
    this.popoverPosition = null;

    // Remove scroll listener
    if (this.scrollListener) {
      window.removeEventListener('scroll', this.scrollListener, true);
      this.scrollListener = null;
    }
  }

  getReasonPopoverId(signal: Signal): string {
    return `reasons-${encodeURIComponent(signal.id)}`;
  }

  // Get color for strength value
  getStrengthColor(strength?: number | null): string {
    if (strength == null) return '#94a3b8';
    if (strength >= 80) return '#00d395';  // Green - strong signal
    if (strength >= 60) return '#eab308';  // Yellow - moderate signal
    return '#94a3b8';                      // Gray - weak signal
  }

  // ==================== BİNANCE FİYAT ====================

  loadBinancePrices(signals: Signal[], forceRefresh = false): void {
    if (this.destroyed) return;
    const symbols = [...new Set(signals.map(s => s.symbol))].sort();
    const key = symbols.join(',');
    if (key !== this.priceSymbolsKey || !symbols.length) {
      this.requests.get('prices')?.unsubscribe();
      this.currentPrices.clear();
      this.priceSymbolsKey = key;
    }
    if (!symbols.length) { this.pricesError = null; return; }
    this.request('prices', this.binancePriceService.getPrices(symbols, forceRefresh, this.selectedMarket), prices => {
      this.pricesError = null;
      this.currentPrices = prices;
    }, () => {
      this.currentPrices.clear();
      this.pricesError = 'Current prices are unavailable.';
    }, true);
  }

  private refreshPrices(forceRefresh = false): void {
    this.loadBinancePrices(this.signals, forceRefresh);
  }

  getEntryPrice(signal: Signal): number {
    return signal.firstPrice ?? signal.price;
  }

  getCurrentPrice(signal: Signal): number | null {
    return this.currentPrices.get(signal.symbol) ?? null;
  }

  getPriceChange(signal: Signal): number | null {
    const current = this.getCurrentPrice(signal);
    const entry = this.getEntryPrice(signal);
    if (current == null || entry === 0) return null;
    return ((current - entry) / entry) * 100;
  }

  getPriceChangeClass(signal: Signal): string {
    const change = this.getPriceChange(signal);
    if (change == null) return 'text-secondary';
    return change >= 0 ? 'text-success' : 'text-danger';
  }

  // ==================== OUTCOME ====================

  isActionable(signal: Signal): boolean {
    return signal.contract ? signal.contract.status === 'open' &&
      Date.parse(signal.contract.validUntil) > this.renderNow && signal.isActionable !== false
      : signal.recordClass !== 'legacy_unverified';
  }

  entryTime(signal: Signal): string { return signal.contract?.entry.observedAt ?? signal.openedAt; }
  historyTime(signal: Signal): string { return signal.endedAt ?? signal.contract?.endedAt ?? signal.openedAt; }

  getOutcomeLabel(signal: Signal): string {
    if (signal.recordClass === 'legacy_unverified') return 'Legacy · unverified';
    if (signal.contract) {
      const status = signal.contract.status;
      if (status === 'open' && !this.isActionable(signal)) return 'Awaiting result · validity ended';
      if (status === 'open' && signal.contract.coverage.status === 'awaiting_close') return 'Open';
      if (status === 'open' && signal.contract.coverage.status === 'gap') return 'Open · data gap';
      return {open: 'Open', tp_hit: 'TP Hit', sl_hit: 'SL Hit', expired: 'Expired',
        superseded: 'Superseded', ambiguous: 'Ambiguous'}[status];
    }
    if (signal.tpHit === true) return 'TP Hit';
    if (signal.slHit === true) return 'SL Hit';
    return 'Open';
  }

  getOutcomeClass(signal: Signal): string {
    if (signal.recordClass === 'legacy_unverified') return 'outcome-badge outcome-open';
    if (signal.tpHit === true) return 'outcome-badge outcome-tp';
    if (signal.slHit === true) return 'outcome-badge outcome-sl';
    return 'outcome-badge outcome-open';
  }
}

