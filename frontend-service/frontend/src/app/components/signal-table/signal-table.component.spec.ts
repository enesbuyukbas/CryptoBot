import { LanguageService } from '../../i18n/language.service';
import { ComponentFixture, TestBed, fakeAsync, tick } from '@angular/core/testing';
import { provideHttpClient, withXhr } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';

import { SignalTableComponent } from './signal-table.component';
import { Signal } from '../../models/signal.model';

describe('SignalTableComponent', () => {
  let component: SignalTableComponent;
  let fixture: ComponentFixture<SignalTableComponent>;
  let http: HttpTestingController;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [SignalTableComponent],
      providers: [provideHttpClient(withXhr()), provideHttpClientTesting()]
    })
    .compileComponents();

    TestBed.inject(LanguageService).setLanguage('en');
    fixture = TestBed.createComponent(SignalTableComponent);
    component = fixture.componentInstance;
    http = TestBed.inject(HttpTestingController);
    fixture.detectChanges();
  });

  afterEach(() => {
    fixture.destroy();
    http.verify();
  });

  it('should create and finish loading empty signal lists without requesting market prices', () => {
    expect(component).toBeTruthy();

    const requests = http.match(request =>
      request.method === 'GET' && request.url.includes('/api/v1/signals/filtered?')
    );
    expect(requests.some(request => request.request.url.includes('status=open'))).toBeTrue();
    expect(requests.some(request => request.request.url.includes('status=closed'))).toBeTrue();

    for (const request of requests) {
      if (request.request.url.endsWith('/signals/top')) { request.flush([]); continue; }
      const params = new URL(request.request.url, 'http://localhost').searchParams;
      request.flush({
        items: [],
        page: Number(params.get('page')),
        pageSize: Number(params.get('pageSize')),
        totalCount: 0,
        totalPages: 0,
        timeframe: params.get('timeframe')
      });
    }
    http.expectOne(r => r.url.endsWith('/signals/top')).flush([]);
    fixture.detectChanges();

    expect(component.isLoading).toBeFalse();
    expect(component.isHistoryLoading).toBeFalse();
    expect(component.signals).toEqual([]);
    expect(component.historySignals).toEqual([]);
    expect(component.pagedResponse?.totalCount).toBe(0);
    expect(component.historyPagedResponse?.totalCount).toBe(0);
    http.expectNone(request => request.url.includes('/api/v3/ticker/price'));
  });
});

describe('SignalTableComponent A08 data lifecycle', () => {
  let fixture: ComponentFixture<SignalTableComponent>;
  let component: SignalTableComponent;
  let http: HttpTestingController;
  const sample = (timeframe = '15m'): Signal => ({
    id: '000000000000000000000001', symbol: 'TESTUSDT', timeframe, direction: 'BUY', strength: 80, reason: [],
    price: 100, targetPrice: 110, stopLoss: 95, riskReward: 2, riskAmount: 5,
    rewardAmount: 10, atr: 2, openedAt: '2026-12-01T00:00:00Z',
    createdAt: '2026-12-01T00:00:00Z', updatedAt: '2026-12-01T00:00:00Z'
  });
  const queries = () => http.match(r => r.url.includes('/api/v1/signals/filtered?') || r.url.endsWith('/signals/top'));
  function flushLists(items: Signal[] = []) {
    for (const request of queries()) {
      if (request.request.url.endsWith('/signals/top')) { request.flush(items); continue; }
      const params = new URL(request.request.url, 'http://localhost').searchParams;
      request.flush({ items, page: Number(params.get('page')), pageSize: Number(params.get('pageSize')),
        totalCount: items.length, totalPages: items.length ? 1 : 0 });
    }
  }
  function flushPrices() {
    for (const request of http.match(r => r.url.includes('/ticker/price'))) {
      request.flush([{ symbol: 'TESTUSDT', price: '101' }]);
    }
  }
  beforeEach(async () => {
    await TestBed.configureTestingModule({ imports: [SignalTableComponent],
      providers: [provideHttpClient(withXhr()), provideHttpClientTesting()] }).compileComponents();
    TestBed.inject(LanguageService).setLanguage('en');
    fixture = TestBed.createComponent(SignalTableComponent);
    component = fixture.componentInstance;
    http = TestBed.inject(HttpTestingController);
  });
  afterEach(() => {
    fixture.destroy();
    http.verify({ ignoreCancelled: true });
  });

  it('keeps the selected market, tab, timeframe and rows during background updates', fakeAsync(() => {
    fixture.detectChanges(); flushLists();
    component.onMarketChange('usdt_perpetual'); flushLists();
    component.onTimeframeChange('4h'); flushLists();
    component.onTabChange('closed'); flushLists([sample('4h')]); flushPrices();
    fixture.detectChanges();
    const row = fixture.nativeElement.querySelector('.desktop-table tbody tr');
    tick(30000); fixture.detectChanges();
    expect(component.selectedMarket).toBe('usdt_perpetual');
    expect(component.selectedTimeframe).toBe('4h'); expect(component.activeTab).toBe('closed');
    expect(component.isLoading).toBeFalse(); expect(component.isHistoryLoading).toBeFalse();
    expect(fixture.nativeElement.querySelector('.desktop-table tbody tr')).toBe(row);
    flushLists([sample('4h')]); flushPrices();
  }));

  it('stops hidden-tab requests and refreshes badges less often without duplicate price requests', fakeAsync(() => {
    let hidden = false;
    spyOnProperty(document, 'hidden', 'get').and.callFake(() => hidden);
    fixture.detectChanges(); flushLists([sample()]); flushPrices();
    tick(30000);
    const first = queries();
    expect(first.length).toBe(3); // active page, history count/page and ranked top
    for (const request of first) request.flush(request.request.url.endsWith('/signals/top') ? [] :
      {items:[sample()],totalCount:1,page:1,pageSize:10,totalPages:1});
    const prices = http.match(r=>r.url.includes('/ticker/price'));
    expect(prices.length).toBe(1);
    prices[0].flush([{symbol:'TESTUSDT',price:'102'}]);
    hidden = true; document.dispatchEvent(new Event('visibilitychange'));
    tick(300000); http.expectNone(()=>true);
    hidden = false; document.dispatchEvent(new Event('visibilitychange'));
    expect(queries().length).toBe(7);
    fixture.destroy();
  }));

  it('requests server-ranked top signals with every filter and preserves server order', () => {
    fixture.detectChanges(); flushLists();
    component.selectedTimeframe = '4h';
    component.symbolSearch = 'BTC USDT&X';
    component.selectedDirection = 'SELL';
    component.minStrength = 70;
    component.currentPage = 12;
    component.loadFilteredSignals();
    const top = http.expectOne(r => r.url.endsWith('/signals/top'));
    expect(top.request.params.get('timeframe')).toBe('4h');
    expect(top.request.params.get('symbol')).toBe('BTC USDT&X');
    expect(top.request.params.get('direction')).toBe('SELL');
    expect(top.request.params.get('minStrength')).toBe('70');
    expect(top.request.params.has('page')).toBeFalse();
    expect(top.request.params.has('pageSize')).toBeFalse();
    const strongest = {...sample('4h'), id: 'outside-first-thousand', strength: 99};
    top.flush([strongest]);
    flushLists();
    expect(component.top3Signals).toEqual([strongest]);
  });

  it('combines failed requests into one translated notice and retries without flashing it away', () => {
    fixture.detectChanges();
    for (const request of queries()) request.flush({}, {status: 503, statusText: 'Unavailable'});
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelectorAll('.data-notice').length).toBe(1);
    expect(fixture.nativeElement.querySelectorAll('.data-notice button').length).toBe(1);
    expect(fixture.nativeElement.querySelector('.data-notice').textContent).toContain('Some data could not be updated.');
    TestBed.inject(LanguageService).setLanguage('tr');
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('.data-notice').textContent).toContain('Bazı veriler güncellenemedi.');
    fixture.nativeElement.querySelector('.data-notice button').click();
    component.retryFailedData(); // Repeated clicks cannot duplicate in-flight requests.
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('.data-notice button').disabled).toBeTrue();
    expect(fixture.nativeElement.querySelector('.data-notice')).not.toBeNull();
    const pending = queries();
    expect(pending.length).toBe(7);
    for (const request of pending) {
      request.flush(request.request.url.endsWith('/signals/top') ? [] : {items: [], totalCount: 0});
    }
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('.data-notice')).toBeNull();
  });

  it('retains loaded signals during an unsuccessful background update', () => {
    fixture.detectChanges(); flushLists([sample()]); flushPrices();
    component.loadFilteredSignals(true);
    for (const request of queries()) request.flush({}, {status: 503, statusText: 'Unavailable'});
    fixture.detectChanges();
    expect(component.signals.length).toBe(1);
    expect(fixture.nativeElement.querySelector('.data-notice').textContent).toContain('Previously loaded data remains visible.');
  });

  it('keeps a failed timeframe warning until that timeframe recovers', () => {
    fixture.detectChanges(); flushLists();
    component.loadMultiTimeframeData(true);
    const requests = queries();
    requests[0].flush({}, {status: 503, statusText: 'Unavailable'});
    for (const request of requests.slice(1)) request.flush({items: [], totalCount: 0});
    expect(component.availabilityError).not.toBeNull();
    component.loadMultiTimeframeData(true);
    expect(component.availabilityError).not.toBeNull();
    flushLists();
    expect(component.availabilityError).toBeNull();
  });

  it('distinguishes candle closure waiting, real gaps and expired validity', () => {
    const signal: Signal = { ...sample(), contract: {
      status: 'open', validUntil: new Date(Date.now() + 3600000).toISOString(), endedAt: null,
      entry: { price: 100, observedAt: new Date().toISOString() }, coverage: { status: 'awaiting_close' }
    }};
    expect(component.getOutcomeLabel(signal)).toBe('Open');
    signal.contract!.coverage.status = 'gap';
    expect(component.getOutcomeLabel(signal)).toBe('Open · data gap');
    signal.contract!.coverage.status = 'complete';
    expect(component.getOutcomeLabel(signal)).toBe('Open');
    signal.contract!.coverage.status = 'awaiting_close';
    signal.contract!.validUntil = new Date(Date.now() - 1000).toISOString();
    expect(component.getOutcomeLabel(signal)).toBe('Awaiting result · validity ended');
  });

  it('cancels obsolete requests across all lanes on timeframe change', () => {
    fixture.detectChanges();
    const old = queries();
    component.onTimeframeChange('1h');
    expect(old.every(r => r.cancelled)).toBeTrue();
    flushLists([sample('1h')]);
    flushPrices();
    expect(component.signals[0].timeframe).toBe('1h');
    expect(component.historySignals[0].timeframe).toBe('1h');
    expect(component.top3Signals[0].timeframe).toBe('1h');
  });

  it('switches every data lane and cancels old prices while preserving default Spot', () => {
    fixture.detectChanges();
    expect(component.selectedMarket).toBe('spot');
    flushLists([sample()]);
    const oldPrice = http.expectOne(r => r.url.startsWith('https://api.binance.com/'));
    component.currentPrices.set('TESTUSDT', 100);
    component.currentPage = 4;
    component.historyCurrentPage = 3;
    component.loadFilteredSignals(true);
    component.loadHistorySignals(true);
    component.loadMultiTimeframeData(true);
    const old = queries();
    component.onMarketChange('usdt_perpetual');
    expect(oldPrice.cancelled).toBeTrue();
    expect(old.every(r => r.cancelled)).toBeTrue();
    expect(component.currentPrices.size).toBe(0);
    expect(component.signals.length).toBe(0);
    expect(component.historySignals.length).toBe(0);
    expect(component.top3Signals.length).toBe(0);
    expect(component.allTimeframeSignals.size).toBe(0);
    expect(component.currentPage).toBe(1);
    expect(component.historyCurrentPage).toBe(1);
    for (const request of queries()) {
      expect(new URL(request.request.urlWithParams, 'http://localhost').searchParams.get('market')).toBe('usdt_perpetual');
      request.flush(request.request.url.endsWith('/signals/top') ? [sample()] : {items: [sample()], totalCount: 1});
    }
    http.expectOne('https://fapi.binance.com/fapi/v2/ticker/price').flush([{symbol: 'TESTUSDT', price: '202'}]);
    expect(component.getCurrentPrice(sample())).toBe(202);
    component.onMarketChange('spot');
    expect(component.currentPrices.size).toBe(0);
    flushLists();
    fixture.detectChanges();
    const active = fixture.nativeElement.querySelector('.market-selector button[aria-pressed="true"]');
    expect(active.textContent.trim()).toBe('Binance Spot');
  });

  it('cancels obsolete symbol/direction/strength requests and clears old visible data', () => {
    fixture.detectChanges();
    flushLists([sample()]); flushPrices();
    component.symbolSearch = 'OTHER'; component.onSymbolSearchChange();
    expect(component.signals).toEqual([]);
    const search = queries();
    component.selectedDirection = 'SELL'; component.onDirectionChange();
    expect(search.every(r => r.cancelled)).toBeTrue();
    const direction = queries();
    component.onStrengthPresetChange(90);
    expect(direction.every(r => r.cancelled)).toBeTrue();
    flushLists();
  });

  it('renders HTTP errors distinctly from successful empty results and recovers', () => {
    fixture.detectChanges();
    for (const request of queries()) request.flush({}, { status: 500, statusText: 'Failure' });
    fixture.detectChanges();
    expect(component.signalsError).toBeTruthy();
    expect(component.historyError).toBeTruthy();
    expect(fixture.nativeElement.querySelector('.data-notice[role="status"]')).toBeTruthy();
    expect(fixture.nativeElement.textContent).not.toContain('No signals found');
    component.loadFilteredSignals(true);
    component.loadHistorySignals(true);
    flushLists();
    expect(component.signalsError).toBeNull();
    expect(component.historyError).toBeNull();
    expect(component.pagedResponse?.totalCount).toBe(0);
  });

  it('refreshes signals and closed outcomes at 30 seconds without resetting pages', fakeAsync(() => {
    fixture.detectChanges(); flushLists([sample()]); flushPrices();
    component.historyCurrentPage = 2;
    tick(30_000);
    const requests = queries();
    expect(requests.length).toBe(3); // badge snapshots refresh at 60 seconds
    for (const request of requests) {
      if (request.request.url.endsWith('/signals/top')) { request.flush([]); continue; }
      const params = new URL(request.request.url, 'http://localhost').searchParams;
      const closed = params.get('status') === 'closed';
      if (closed) expect(params.get('page')).toBe('2');
      request.flush({ items: closed ? [{ ...sample(), tpHit: true }] : [],
        page: closed ? 2 : 1, pageSize: 10, totalCount: closed ? 1 : 0, totalPages: closed ? 2 : 0 });
    }
    // Empty open list cancels the now-unneeded price request.
    http.match(r => r.url.includes('/ticker/price'));
    expect(component.signals).toEqual([]);
    expect(component.historySignals[0].tpHit).toBeTrue();
    expect(component.historyCurrentPage).toBe(2);
    fixture.destroy();
  }));

  it('retains last data with a warning on periodic failure', fakeAsync(() => {
    fixture.detectChanges(); flushLists([sample()]); flushPrices();
    tick(30_000);
    for (const request of queries()) request.flush({}, { status: 500, statusText: 'Failure' });
    flushPrices();
    expect(component.signals.length).toBe(1);
    expect(component.signalsError).toContain('last successful');
    fixture.destroy();
  }));

  it('times out stalled requests and can retry on the next refresh', fakeAsync(() => {
    fixture.detectChanges();
    const stalled = queries();
    tick(15_001);
    expect(stalled.every(r => r.cancelled)).toBeTrue();
    expect(component.isLoading).toBeFalse();
    expect(component.signalsError).toBeTruthy();
    tick(14_999); flushLists();
    expect(component.signalsError).toBeNull();
    fixture.destroy();
  }));

  it('destroys pending requests, refresh timer and scroll listener', fakeAsync(() => {
    fixture.detectChanges();
    const pending = queries();
    const remove = spyOn(window, 'removeEventListener').and.callThrough();
    component.toggleReasonPopover('test', { target: document.createElement('button') } as unknown as Event);
    fixture.destroy();
    expect(pending.every(r => r.cancelled)).toBeTrue();
    expect(remove).toHaveBeenCalledWith('scroll', jasmine.any(Function), true);
    tick(60_000);
    http.expectNone(() => true);
    expect(component.openPopoverId).toBeNull();
  }));

  it('cancels stale price requests and surfaces price failures', () => {
    fixture.detectChanges(); flushLists([sample()]);
    const prices = http.expectOne(r => r.url.includes('/ticker/price'));
    component.onTimeframeChange('1h');
    expect(prices.cancelled).toBeTrue();
    flushLists([sample('1h')]);
    http.expectOne(r => r.url.includes('/ticker/price')).flush({}, { status: 500, statusText: 'Failure' });
    expect(component.pricesError).toBeTruthy();
    expect(component.currentPrices.size).toBe(0);
  });
});

describe('SignalTableComponent price precision', () => {
  let component: SignalTableComponent;
  let fixture: ComponentFixture<SignalTableComponent>;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [SignalTableComponent],
      providers: [provideHttpClient(withXhr()), provideHttpClientTesting()]
    }).compileComponents();
    TestBed.inject(LanguageService).setLanguage('en');
    fixture = TestBed.createComponent(SignalTableComponent);
    component = fixture.componentInstance;
  });

  afterEach(() => {
    fixture.destroy();
    TestBed.inject(HttpTestingController).verify();
  });

  it('keeps nearby small entry, target and stop prices distinct', () => {
    expect(component.formatPrice(0.000012)).toBe('0.000012');
    expect(component.formatPrice(0.000013)).toBe('0.000013');
    expect(component.formatPrice(0.000011)).toBe('0.000011');
  });

  it('preserves price precision without unnecessary trailing digits', () => {
    expect(component.formatPrice(100)).toBe('100.00000');
    expect(component.formatPrice(1.123456789)).toBe('1.123456789');
    expect(component.formatPrice(0.00000001)).toBe('0.00000001');
    expect(Number(component.formatPrice(1e-21))).toBe(1e-21);
    expect(component.formatPrice(0)).toBe('0.00000');
  });

  it('shows unavailable instead of invalid prices', () => {
    for (const price of [NaN, Infinity, -Infinity, -1, null, undefined]) {
      expect(component.formatPrice(price)).toBe('—');
    }
  });

  it('renders distinct levels in the signal table', () => {
    // Rendering-only test: no startup polling or backend requests.
    spyOn(component, 'loadFilteredSignals');
    spyOn(component, 'loadHistorySignals');
    spyOn(component, 'loadMultiTimeframeData');
    component.signals = [{
      id: '000000000000000000000001', symbol: 'TESTUSDT', timeframe: '1h', direction: 'BUY', strength: 80,
      reason: [], price: 0.000012, firstPrice: 0.000012,
      targetPrice: 0.000013, stopLoss: 0.000011, riskReward: 1,
      riskAmount: 0.000001, rewardAmount: 0.000001, atr: 0.000001,
      openedAt: '2026-11-30T00:00:00Z', createdAt: '2026-11-30T00:00:00Z',
      updatedAt: '2026-11-30T00:00:00Z'
    }];
    fixture.detectChanges();
    const cells = Array.from((fixture.nativeElement as HTMLElement).querySelectorAll('tbody td'))
      .map(cell => cell.textContent?.trim());
    expect(cells).toContain('0.000012');
    expect(cells).toContain('0.000013');
    expect(cells).toContain('0.000011');
  });
});
