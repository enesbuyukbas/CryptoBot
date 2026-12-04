import { LanguageService } from '../../i18n/language.service';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideHttpClient, withXhr } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { SignalTableComponent } from './signal-table.component';
import { Signal } from '../../models/signal.model';

describe('SignalTable A11 history and identity', () => {
  let fixture: ComponentFixture<SignalTableComponent>;
  let component: SignalTableComponent;
  let http: HttpTestingController;
  const sample = (id: string): Signal => ({
    id, symbol: 'BTCUSDT', timeframe: '15m', direction: 'BUY', strength: 80,
    reason: ['RSI_LOW'], price: 100, targetPrice: 110, stopLoss: 90, riskReward: 1,
    riskAmount: 10, rewardAmount: 10, atr: 1, openedAt: '2026-12-02T00:00:00Z',
    createdAt: '2026-12-02T00:00:00Z', updatedAt: '2026-12-02T00:00:00Z', tpHit: true
  });
  function flushEmpty() {
    for (const req of http.match(r => r.url.endsWith('/signals/top'))) req.flush([]);
    for (const req of http.match(r => r.url.includes('/api/v1/signals/filtered?'))) {
      const params = new URL(req.request.url, 'http://localhost').searchParams;
      req.flush({ items: [], page: Number(params.get('page')), pageSize: Number(params.get('pageSize')),
        totalCount: 0, totalPages: 0, timeframe: params.get('timeframe') });
    }
  }
  function history(page = 1, totalPages = 4) {
    component.activeTab = 'closed';
    component.historyCurrentPage = page;
    component.historySignals = [sample('a'), sample('b')];
    component.historyPagedResponse = { items: component.historySignals, page, pageSize: 10,
      totalCount: 40, totalPages, timeframe: '15m' };
    fixture.detectChanges();
  }
  beforeEach(async () => {
    await TestBed.configureTestingModule({ imports: [SignalTableComponent],
      providers: [provideHttpClient(withXhr()), provideHttpClientTesting()] }).compileComponents();
    TestBed.inject(LanguageService).setLanguage('en');
    fixture = TestBed.createComponent(SignalTableComponent);
    component = fixture.componentInstance;
    http = TestBed.inject(HttpTestingController);
    fixture.detectChanges(); flushEmpty();
  });
  afterEach(() => { fixture.destroy(); http.verify({ ignoreCancelled: true }); });

  it('keeps relative time stable between render and verification, then updates next render', () => {
    const now = Date.UTC(2026, 11, 4, 16, 0, 0);
    const clock = spyOn(Date, 'now').and.returnValue(now);
    const row = sample('clock');
    row.openedAt = new Date(now - 59_999).toISOString();
    row.tpHit = undefined;
    component.signals = [row];
    component.top3Signals = [row];
    fixture.detectChanges(false);
    expect(component.getRelativeFreshness(row.openedAt)).toBe('now');
    clock.and.returnValue(now + 2);
    expect(() => fixture.checkNoChanges()).not.toThrow();
    expect(component.getRelativeFreshness(row.openedAt)).toBe('now');
    fixture.detectChanges();
    expect(component.getRelativeFreshness(row.openedAt)).toBe('1m ago');
    expect(fixture.nativeElement.textContent).toContain('1m ago');
  });

  it('does not change the outcome label midway through a validity boundary', () => {
    const now = Date.UTC(2026, 11, 4, 16, 0, 0);
    const clock = spyOn(Date, 'now').and.returnValue(now);
    const row = sample('expiry-clock');
    row.tpHit = undefined;
    row.contract = { status: 'open', endedAt: null, validUntil: new Date(now + 1).toISOString(),
      entry: { price: 100, observedAt: row.openedAt }, coverage: { status: 'awaiting_close' } };
    component.signals = [row];
    fixture.detectChanges(false);
    expect(component.getOutcomeLabel(row)).toBe('Open');
    clock.and.returnValue(now + 2);
    expect(() => fixture.checkNoChanges()).not.toThrow();
    fixture.detectChanges();
    expect(component.getOutcomeLabel(row)).toBe('Awaiting result · validity ended');
  });

  it('gives both pagination gaps unique keys on desktop, mobile and history', () => {
    const warn = spyOn(console, 'warn');
    const error = spyOn(console, 'error');
    component.signals = [sample('pages')];
    component.currentPage = 10;
    component.pagedResponse = { items: component.signals, page: 10, pageSize: 10,
      totalCount: 200, totalPages: 20, timeframe: '15m' };
    fixture.detectChanges();
    expect(component.getPageNumbers().filter(p => p === -1).length).toBe(2);
    expect(component.getMobilePageNumbers().filter(p => p === -1).length).toBe(2);
    history(10, 20);
    expect(component.getHistoryMobilePageNumbers().filter(p => p === -1).length).toBe(2);
    const messages = [...warn.calls.allArgs(), ...error.calls.allArgs()].flat().map(String).join('\n');
    expect(messages).not.toContain('NG0955');
  });

  it('switches labels and dates without resetting filters, signals or fetching new data', () => {
    component.selectedTimeframe = '4h';
    component.minStrength = 70;
    component.signals = [sample('language-check')];
    const signals = component.signals;
    const language = TestBed.inject(LanguageService);
    language.setLanguage('tr'); fixture.detectChanges();
    expect(component.getReasonLabel('TREND_PERFECT')).toBe('Kusursuz Trend');
    expect(component.formatCompactDateTime('2026-12-02T12:00:00Z')).toContain('Ara');
    expect(component.getRelativeFreshness(new Date(Date.now() - 301_000).toISOString())).toBe('5 dk önce');
    language.setLanguage('en'); fixture.detectChanges();
    expect(component.getReasonLabel('TREND_PERFECT')).toBe('Perfect Trend');
    expect(component.formatCompactDateTime('2026-12-02T12:00:00Z')).toContain('Dec');
    expect(component.signals).toBe(signals);
    expect(component.selectedTimeframe).toBe('4h');
    expect(component.minStrength).toBe(70);
    http.expectNone(() => true);
  });

  it('mobile history next/previous controls request the correct history page', () => {
    history();
    const next: HTMLButtonElement = fixture.nativeElement.querySelector('[aria-label="Next history page"]');
    const previous: HTMLButtonElement = fixture.nativeElement.querySelector('[aria-label="Previous history page"]');
    expect(previous.disabled).toBeTrue();
    next.click();
    const request = http.expectOne(r => r.url.includes('status=closed'));
    expect(new URL(request.request.url, 'http://localhost').searchParams.get('page')).toBe('2');
    request.flush({items: [sample('c')], page: 2, pageSize: 10, totalCount: 40, totalPages: 4, timeframe: '15m'});
    fixture.detectChanges();
    (fixture.nativeElement.querySelector('[aria-label="Previous history page"]') as HTMLButtonElement).click();
    const back = http.expectOne(r => r.url.includes('status=closed'));
    expect(new URL(back.request.url, 'http://localhost').searchParams.get('page')).toBe('1');
    back.flush({items: [], page: 1, pageSize: 10, totalCount: 40, totalPages: 4, timeframe: '15m'});
    history(4);
    expect((fixture.nativeElement.querySelector('[aria-label="Next history page"]') as HTMLButtonElement).disabled).toBeTrue();
  });

  it('page size uses numeric values and updates only the selected tab', () => {
    history(3);
    const select: HTMLSelectElement = fixture.nativeElement.querySelector('[aria-label="Page size"]');
    select.selectedIndex = 1; select.dispatchEvent(new Event('change')); fixture.detectChanges();
    expect(component.historyPageSize).toBe(25);
    expect(component.historyCurrentPage).toBe(1);
    expect(component.pageSize).toBe(10);
    const req = http.expectOne(r => r.url.includes('status=closed'));
    expect(req.request.url).toContain('pageSize=25'); flushRequest(req);
    component.activeTab = 'open'; component.currentPage = 3;
    component.onPageSizeChange(50);
    expect(component.pageSize).toBe(50); expect(component.currentPage).toBe(1);
    expect(component.historyPageSize).toBe(25); flushEmpty();
    function flushRequest(request: any) {
      request.flush({items: [], page: 1, pageSize: 25, totalCount: 0, totalPages: 0, timeframe: '15m'});
    }
  });

  it('keeps the redesigned reasons panel in the viewport and restores focus on close', () => {
    history();
    // Karma's narrow viewport normally hides the desktop table.
    (fixture.nativeElement.querySelector('.desktop-table') as HTMLElement).style.display = 'block';
    const button = fixture.nativeElement.querySelector('.reasons-badge') as HTMLButtonElement;
    spyOn(button, 'getBoundingClientRect').and.returnValue({
      left: window.innerWidth - 40, right: window.innerWidth - 4,
      top: window.innerHeight - 40, bottom: window.innerHeight - 4,
      width: 36, height: 36, x: window.innerWidth - 40, y: window.innerHeight - 40,
      toJSON: () => ({})
    } as DOMRect);
    button.click(); fixture.detectChanges();
    expect(component.popoverPosition!.left).toBeGreaterThanOrEqual(12);
    expect(component.popoverPosition!.left + 260).toBeLessThanOrEqual(window.innerWidth - 12);
    expect(component.popoverPosition!.top + 220).toBeLessThanOrEqual(window.innerHeight - 12);
    const panel = fixture.nativeElement.querySelector('.reasons-popover') as HTMLElement;
    expect(panel.querySelectorAll('.reasons-list li').length).toBe(component.historySignals[0].reason.length);
    const close = panel.querySelector('.reasons-close') as HTMLButtonElement;
    close.focus(); close.click(); fixture.detectChanges();
    expect(component.openPopoverId).toBeNull();
    expect(document.activeElement).toBe(button);
  });

  it('preserves history page and page size when switching tabs', () => {
    history(3); component.historyPageSize = 25;
    component.onTabChange('open'); component.onTabChange('closed');
    const req = http.expectOne(r => r.url.includes('status=closed'));
    expect(req.request.url).toContain('page=3'); expect(req.request.url).toContain('pageSize=25');
    req.flush({items: [], page: 3, pageSize: 25, totalCount: 0, totalPages: 0, timeframe: '15m'});
  });

  it('uses persistent IDs for repeated-symbol rows and independent popovers', () => {
    history();
    const rows = Array.from(fixture.nativeElement.querySelectorAll('tbody tr')) as HTMLElement[];
    const badges = rows.map(r => r.querySelector('[data-popover-id]') as HTMLElement);
    expect(badges[0].dataset['popoverId']).not.toBe(badges[1].dataset['popoverId']);
    badges[1].click(); fixture.detectChanges();
    expect(fixture.nativeElement.querySelectorAll('.reasons-popover').length).toBe(1);
    expect(rows[1].querySelector('.reasons-popover')).toBeTruthy();
    component.historySignals = [{...sample('b'), price: 200}, sample('a')];
    fixture.detectChanges();
    const reordered = fixture.nativeElement.querySelectorAll('tbody tr');
    expect(reordered[0]).toBe(rows[1]); expect(reordered[1]).toBe(rows[0]);
    expect(reordered[0].textContent).toContain('200');
    expect(reordered[0].querySelector('.reasons-popover')).toBeTruthy();
    component.loadHistorySignals(true);
    http.expectOne(r => r.url.includes('status=closed')).flush({
      items: [sample('a')], page: 1, pageSize: 10, totalCount: 1, totalPages: 1, timeframe: '15m'
    });
    expect(component.openPopoverId).toBeNull();
  });

  it('A12 uses native reason buttons with Escape dismissal and labelled filters', () => {
    history();
    const button = fixture.nativeElement.querySelector('.reasons-badge') as HTMLButtonElement;
    expect(button.tagName).toBe('BUTTON'); button.click(); fixture.detectChanges();
    expect(button.getAttribute('aria-expanded')).toBe('true');
    expect(document.getElementById(button.getAttribute('aria-controls')!)).toBeTruthy();
    document.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape'})); fixture.detectChanges();
    expect(component.openPopoverId).toBeNull();
    expect(button.getAttribute('aria-expanded')).toBe('false');
    for (const id of ['symbol-search', 'signal-direction', 'page-size']) {
      expect(fixture.nativeElement.querySelector('label[for="' + id + '"]')).toBeTruthy();
      expect(fixture.nativeElement.querySelector('#' + id)).toBeTruthy();
    }
    expect(fixture.nativeElement.querySelector('a[href="javascript:void(0)"]')).toBeNull();
  });

  it('queries only open signals for badges and excludes closed/weak/opposite records', () => {
    component.minStrength = 70; component.selectedDirection = 'BUY';
    component.loadMultiTimeframeData();
    const requests = http.match(r => r.url.includes('/filtered?'));
    expect(requests.length).toBe(4);
    for (const req of requests) {
      const params = new URL(req.request.url, 'http://localhost').searchParams;
      expect(params.get('status')).toBe('open'); expect(params.get('minStrength')).toBe('70');
      req.flush({items: [], totalCount: 0, totalPages: 0, page: 1, pageSize: 1000});
    }
    component.allTimeframeSignals.set('1h', [sample('closed')]);
    component.allTimeframeSignals.set('4h', [{...sample('weak'), tpHit: null, strength: 60}]);
    component.allTimeframeSignals.set('1d', [{...sample('opposite'), tpHit: null, direction: 'SELL'}]);
    expect(component.getActiveTimeframes('BTCUSDT')).toEqual([]);
    component.allTimeframeSignals.set('1h', [{...sample('open'), tpHit: null}]);
    expect(component.getActiveTimeframes('BTCUSDT')).toEqual(['1h']);
  });

  it('reports truncated badge data instead of implying complete availability', () => {
    component.loadMultiTimeframeData();
    for (const req of http.match(r => r.url.includes('/filtered?'))) {
      req.flush({items: [], totalCount: 1001, totalPages: 2, page: 1, pageSize: 1000});
    }
    expect(component.availabilityError).toContain('incomplete');
  });

  it('shows 0 to 0 for empty history and computes compact page ranges', () => {
    component.activeTab = 'closed'; fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('[aria-label="History page navigation"]').textContent).toContain('Showing 0–0 of 0 signals');
    history(6, 12);
    expect(component.getHistoryMobilePageNumbers()).toEqual([1, -1, 6, -1, 12]);
    history(12, 12);
    expect(component.getHistoryMobilePageNumbers()).toEqual([1, -1, 10, 11, 12]);
  });

  it('renders history navigation at 375px and desktop navigation at 1200px using bundled CSS', () => {
    history();
    for (const width of [375, 1200]) {
      const frame = document.createElement('iframe');
      frame.style.cssText = `position:absolute;left:0;top:0;width:${width}px;height:800px;border:0`;
      document.body.appendChild(frame);
      try {
        const doc = frame.contentDocument!;
        const style = doc.createElement('style');
        style.textContent = Array.from(document.styleSheets).flatMap(sheet =>
          Array.from(sheet.cssRules).map(rule => rule.cssText)).join('\n');
        doc.head.appendChild(style);
        doc.body.style.display = 'block'; doc.body.style.margin = '0';
        doc.body.innerHTML = fixture.nativeElement.outerHTML;
        const nav = doc.querySelector('.history-mobile-pagination')!;
        expect(frame.contentWindow!.getComputedStyle(nav).display).toBe(width === 375 ? 'flex' : 'none');
        expect(frame.contentWindow!.getComputedStyle(doc.querySelector('.desktop-table')!).display)
          .toBe(width === 375 ? 'none' : 'block');
        if (width === 375) {
          expect(doc.querySelector('[aria-label="Next history page"]')!.getBoundingClientRect().width).toBeGreaterThan(0);
        }
      } finally { frame.remove(); }
    }
  });

  it('A14 distinguishes all terminal states and expiry pending from an actionable signal', () => {
    const signal = sample('v1');
    signal.recordClass = 'contract_v1';
    signal.tpHit = null;
    signal.contract = { status: 'open', validUntil: new Date(Date.now()+60000).toISOString(),
      endedAt: null, entry: {price: 100, observedAt: '2026-12-01T01:02:03Z'}, coverage: {status: 'complete'} };
    expect(component.isActionable(signal)).toBeTrue();
    const labels = {tp_hit: 'TP Hit', sl_hit: 'SL Hit', expired: 'Expired', superseded: 'Superseded', ambiguous: 'Ambiguous'} as const;
    for (const status of Object.keys(labels) as (keyof typeof labels)[]) {
      signal.contract.status = status;
      expect(component.isActionable(signal)).toBeFalse();
      expect(component.getOutcomeLabel(signal)).toBe(labels[status]);
    }
    signal.contract.status = 'open';
    signal.contract.validUntil = new Date(Date.now()-1000).toISOString();
    expect(component.isActionable(signal)).toBeFalse();
    expect(component.getOutcomeLabel(signal)).toContain('Awaiting result');
    expect(component.entryTime(signal)).toBe(signal.contract.entry.observedAt);
    signal.endedAt = '2026-12-02T01:02:03Z';
    expect(component.historyTime(signal)).toBe(signal.endedAt);
  });

  it('history uses only the current signal endpoint and has no legacy switch', () => {
    component.onTabChange('closed');
    const req = http.expectOne(r => r.url.includes('/api/v1/signals/filtered?') && r.url.includes('status=closed'));
    req.flush({items: [], page: 1, pageSize: 10, totalCount: 0, totalPages: 0, timeframe: '15m'});
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).not.toContain('Doğrulanmamış eski kayıtlar');
    http.expectNone(r => r.url.includes('/legacy'));
  });
});
