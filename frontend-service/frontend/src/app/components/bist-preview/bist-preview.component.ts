import { DashboardViewService } from '../../services/dashboard-view.service';
import { visiblePolling } from '../../services/visible-polling';
import { CommonModule } from '@angular/common';
import { HttpClient } from '@angular/common/http';
import { ChangeDetectionStrategy, Component, inject, OnInit, OnDestroy, HostListener } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Subscription, timeout, timer } from 'rxjs';
import { API_BASE_URL } from '../../api-base-url';
import { BIST_ANALYSIS_SOURCE } from '../../bist-analysis-source';
import { LanguageService } from '../../i18n/language.service';
import { BistMarketComponent } from '../bist-market/bist-market.component';
import { StockSymbolComponent } from '../stock-symbol/stock-symbol.component';

export interface BistRow {
  todayKey?: string; firstSeenAt?: string; lastCheckedAt?: string; latestStatus?: 'continuing' | 'not_present' | 'unavailable';
  symbol: string; basisTimeframe: '1h'; decision: 'signal' | 'no_signal' | 'unavailable';
  analysisId: string; analyzedAt: string | null; candleClosedAt: string | null; publishable: false;
  referencePrice: {value: number} | null;
  candidate: {direction: 'BUY' | 'SELL'; strength: number; reasons: string[];
    levels: {targetPrice: number; stopLoss: number; riskReward: number}} | null;
  indicators: Record<string, number | null>;
  history: {bars: number} | null;
  selectedMethod: 'trend_continuation' | null;
}
export interface BistSnapshot {
  schema: string; venue: string; market: string; currency: string; live: boolean;
  basisTimeframe: string; implementedMethods: string[];
  generatedAt: string; rows: BistRow[];
  summary: {attempted: number; signal: number; no_signal: number; unavailable: number};
}

@Component({
  selector: 'app-bist-preview', standalone: true, imports: [CommonModule, FormsModule, StockSymbolComponent, BistMarketComponent],
  changeDetection: ChangeDetectionStrategy.Eager,
  templateUrl: './bist-preview.component.html', styleUrl: './bist-preview.component.css'
})
export class BistPreviewComponent implements OnInit, OnDestroy {
  readonly language = inject(LanguageService);
  private readonly http = inject(HttpClient);
  readonly source = inject(BIST_ANALYSIS_SOURCE);
  private readonly url = `${inject(API_BASE_URL)}${this.source === 'database' ? '/api/v1/bist/analysis' : '/api/dev/bist-preview'}`;
  private todayRequest?: Subscription;
  private midnight?: Subscription;
  private readonly todayUrl = `${inject(API_BASE_URL)}/api/v1/bist/today`;
  todayView = false;
  todayRows: BistRow[] = [];
  todayDay = '';
  todayLoading = false;
  todayFailed = false;
  todayPreview = false;
  private request?: Subscription;
  private refresh?: Subscription;
  snapshot: BistSnapshot | null = null;
  loading = false;
  failed = false;
  pending = false;
  search = '';
  signalsOnly = true;
  favoritesOnly = false;
  private readonly favoritesKey = 'trendiepilot.bist.favorites.v1';
  favorites = new Set<string>();
  favoritesStorageFailed = false;
  private parseFavorites(raw: string | null): Set<string> {
    try {
      const values: unknown = JSON.parse(raw ?? '[]');
      return new Set(Array.isArray(values) ? values.filter((v): v is string =>
        typeof v === 'string' && /^[A-Z0-9]{2,12}$/.test(v)).slice(0, 500) : []);
    } catch { return new Set(); }
  }
  private readFavorites() {
    try { this.favorites = this.parseFavorites(localStorage.getItem(this.favoritesKey)); }
    catch { this.favoritesStorageFailed = true; }
  }
  @HostListener('window:storage', ['$event'])
  syncFavorites(event: StorageEvent) {
    if (event.key === this.favoritesKey || event.key === null) {
      this.readFavorites(); this.expandedSymbol = null;
    }
  }
  isFavorite(symbol: string) { return this.favorites.has(symbol); }
  toggleFavorite(symbol: string) {
    // Merge the latest browser selection, including changes made in another tab.
    if (!this.favoritesStorageFailed) this.readFavorites();
    if (this.favorites.has(symbol)) this.favorites.delete(symbol);
    else this.favorites.add(symbol);
    try {
      localStorage.setItem(this.favoritesKey, JSON.stringify([...this.favorites]));
      this.favoritesStorageFailed = false;
    } catch { this.favoritesStorageFailed = true; }
    if (this.favoritesOnly && !this.favorites.has(symbol)) this.expandedSymbol = null;
  }
  selectStocks(mode: 'signals' | 'all' | 'favorites') {
    this.signalsOnly = mode === 'signals'; this.favoritesOnly = mode === 'favorites';
    this.expandedSymbol = null;
  }
  expandedSymbol: string | null = null;
  private readonly reasonLabels: Record<string, string> = {
    TREND_PERFECT:'Perfect Trend', MOMENTUM_STRONG:'Strong Momentum', MOMENTUM_GOOD:'Good Momentum',
    MOMENTUM_BULLISH:'Bullish Momentum', MOMENTUM_BEARISH:'Bearish Momentum',
    ADX_VERY_STRONG:'Very Strong', ADX_STRONG:'Strong Signal', ADX_MODERATE:'Moderate Signal',
    RSI_OPTIMAL:'Optimal RSI', RSI_HEALTHY:'Healthy RSI', MACD_BULLISH:'Bullish MACD',
    MACD_BEARISH:'Bearish MACD', MACD_CROSS_UP:'MACD Crossover Up', MACD_CROSS_DOWN:'MACD Crossover Down',
    VOLUME_HIGH:'High Volume', VOLUME_ABOVE_AVG:'Volume Above Avg'
  };
  reasonLabel(reason: string) { return this.language.translate(this.reasonLabels[reason] ?? reason); }
  readonly indicatorGroups = [
    {tr:'Trend', en:'Trend', noteTr:'Fiyat ve hareketli ortalamaların konumu.', noteEn:'Price and moving-average positions.',
      values:[{key:'ema20',label:'EMA20'},{key:'ema50',label:'EMA50'},{key:'ema200',label:'EMA200'}]},
    {tr:'Trend gücü', en:'Trend strength', noteTr:'ADX gücü, +DI / −DI yön desteğini gösterir.', noteEn:'ADX measures strength; +DI / −DI provide directional context.',
      values:[{key:'adx',label:'ADX'},{key:'plus_di',label:'+DI'},{key:'minus_di',label:'−DI'}]},
    {tr:'Momentum', en:'Momentum', noteTr:'RSI ve ROC analiz anındaki momentum değerleridir.', noteEn:'RSI and ROC describe momentum at analysis time.',
      values:[{key:'rsi',label:'RSI'},{key:'roc',label:'ROC (%)'}]},
    {tr:'MACD', en:'MACD', noteTr:'MACD ile sinyal çizgisi arasındaki fark histogramdır.', noteEn:'The histogram is the difference between MACD and its signal line.',
      values:[{key:'macd',label:'MACD'},{key:'macd_signal',label:'MACD Signal'},{key:'macd_hist',label:'Histogram'}]},
    {tr:'Hacim', en:'Volume', noteTr:'20 mum ortalaması son kapanmış mumu içerir. Oran, hacim / ortalamadır.', noteEn:'The 20-bar mean includes the latest closed candle. Ratio is volume / mean.',
      values:[{key:'volume',label:'Volume'},{key:'volumeMean20',label:'Mean (20)'},{key:'volumeRatio',label:'Ratio (×)'}]},
    {tr:'Oynaklık', en:'Volatility', noteTr:'ATR fiyat birimindedir ve stop/hedef hesabında kullanılır.', noteEn:'ATR is in price units and is used to calculate stop and target.',
      values:[{key:'atr',label:'ATR (TRY)'}]}
  ];
  text(tr: string, en: string) { return this.language.language() === 'tr' ? tr : en; }
  private readonly view = inject(DashboardViewService);
  private unregisterView?: () => void;
  ngAfterViewChecked() { if (!this.loading && !this.todayLoading) this.view.restoreViewport(); }
  ngOnInit() {
    const saved = this.view.read('bist');
    this.todayView = saved['todayView'] === true;
    this.favoritesOnly = saved['favoritesOnly'] === true;
    this.signalsOnly = this.favoritesOnly ? false : saved['signalsOnly'] !== false;
    if (typeof saved['search'] === 'string') this.search = saved['search'].slice(0,100);
    this.unregisterView = this.view.register('bist', () => ({ todayView:this.todayView, favoritesOnly:this.favoritesOnly, signalsOnly:this.signalsOnly, search:this.search }));
    this.readFavorites();
    let firstRefresh = true;
    this.refresh = visiblePolling(60000, () => {
      this.reload(!firstRefresh); if (this.todayView) this.loadToday(!firstRefresh);
      firstRefresh = false;
    }); }
  ngOnDestroy() { this.unregisterView?.(); this.request?.unsubscribe(); this.refresh?.unsubscribe(); this.todayRequest?.unsubscribe(); this.midnight?.unsubscribe(); }
  reload(preserve = false) {
    if (preserve && this.request && !this.request.closed) return;
    this.request?.unsubscribe();
    this.loading = !preserve; this.failed = false; this.pending = false;
    if (!preserve) { this.snapshot = null; this.expandedSymbol = null; }
    this.request = this.http.get<BistSnapshot>(this.url).pipe(timeout(15000)).subscribe({
      next: data => {
        if (data.schema !== 'bist-equity-snapshot-v1' || data.venue !== 'bist' ||
            data.market !== 'equity' || data.currency !== 'TRY' || data.live !== false ||
            data.basisTimeframe !== '1h' || data.implementedMethods?.length !== 1 ||
            data.implementedMethods[0] !== 'trend_continuation' || !Array.isArray(data.rows) ||
            data.rows.some(r => r.basisTimeframe !== '1h' || r.publishable !== false) ||
            new Set(data.rows.map(r=>r.symbol)).size !== data.rows.length) {
          this.failed = true;
        } else this.snapshot = data;
        this.loading = false;
      },
      error: error => {
        this.pending = this.source === 'database' && error.status === 404 &&
          error.error?.code === 'bist_analysis_pending';
        this.failed = !this.pending;
        this.loading = false;
      }
    });
  }
  private dayNow() { return new Intl.DateTimeFormat('en-CA', {timeZone:'Europe/Istanbul',year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date()); }
  selectView(today: boolean) {
    this.todayView = today; this.expandedSymbol = null;
    if (today) this.loadToday();
  }
  loadToday(background = false) {
    if (background && this.todayRequest && !this.todayRequest.closed) return;
    this.todayRequest?.unsubscribe();
    if (!background) this.todayLoading = true; this.todayFailed = false;
    this.todayRequest = this.http.get<{schema:string;venue:string;market:string;currency:string;day:string;preview?:boolean;rows:BistRow[]}>(this.todayUrl).pipe(timeout(15000)).subscribe({
      next: data => {
        const keys = new Set<string>();
        const valid = data.schema==='bist-equity-today-v1' && data.venue==='bist' && data.market==='equity' && data.currency==='TRY' && Array.isArray(data.rows) && data.rows.length<=200 && data.rows.every(row => {
          const key=row.symbol+':'+row.candidate?.direction;
          if (!row.candidate || !['BUY','SELL'].includes(row.candidate.direction) || row.todayKey!==key || keys.has(key) || row.basisTimeframe!=='1h' || row.publishable!==false || !['continuing','not_present','unavailable'].includes(row.latestStatus ?? '') || !row.firstSeenAt || !Number.isFinite(Date.parse(row.firstSeenAt))) return false;
          keys.add(key); return true;
        });
        this.todayFailed = !valid; this.todayLoading = false;
        if (!valid) { this.todayRows=[]; return; }
        this.todayDay=data.day; this.todayPreview=data.preview===true;
        this.todayRows=data.day===this.dayNow()?data.rows:[];
        this.midnight?.unsubscribe();
        const end=Date.parse(this.dayNow()+'T00:00:00+03:00')+86400000;
        this.midnight=timer(Math.max(1,end-Date.now())).subscribe(()=> { this.todayRows=[]; if (!document.hidden && this.todayView) this.loadToday(); });
      },
      error: () => { this.todayLoading=false; this.todayFailed=true; this.todayRows=[]; }
    });
  }
  rowKey(row:BistRow) { return this.todayView ? row.todayKey! : row.symbol; }
  status(row:BistRow) { return row.latestStatus==='continuing' ? this.text('Devam ediyor','Continuing') : row.latestStatus==='not_present' ? this.text('Artık oluşmuyor','No longer present') : this.text('Veri bekleniyor','Awaiting data'); }
  toggle(row: BistRow) { this.expandedSymbol = this.expandedSymbol === this.rowKey(row) ? null : this.rowKey(row); }
  get rows() {
    return (this.todayView ? (this.todayDay===this.dayNow()?this.todayRows:[]) : this.snapshot?.rows ?? []).filter(r =>
      r.symbol.includes(this.search.trim().toUpperCase()) && (this.todayView || (this.favoritesOnly ? this.isFavorite(r.symbol) : !this.signalsOnly || r.decision === 'signal')))
      .sort((a,b) => (b.candidate?.strength ?? -1) - (a.candidate?.strength ?? -1) || a.symbol.localeCompare(b.symbol));
  }
  number(value: number | null | undefined) {
    return value == null || !Number.isFinite(value) ? '—' : new Intl.NumberFormat(this.language.locale(), {
      maximumFractionDigits: 4
    }).format(value);
  }
  price(value: number | null | undefined) {
    return value == null || !Number.isFinite(value) ? '—' : new Intl.NumberFormat(this.language.locale(), {
      style: 'currency', currency: 'TRY', minimumFractionDigits: 2, maximumFractionDigits: 2
    }).format(value);
  }
  date(value: string | null) {
    return value === null ? '—' : new Intl.DateTimeFormat(this.language.locale(), {
      timeZone: 'Europe/Istanbul', day: '2-digit', month: 'short',
      hour: '2-digit', minute: '2-digit', hour12: false
    }).format(new Date(value));
  }
}
