import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';

import { SignalTableComponent } from './signal-table.component';

describe('SignalTableComponent', () => {
  let component: SignalTableComponent;
  let fixture: ComponentFixture<SignalTableComponent>;
  let http: HttpTestingController;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [SignalTableComponent],
      providers: [provideHttpClient(), provideHttpClientTesting()]
    })
    .compileComponents();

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
      request.method === 'GET' && request.url.includes('/api/signals/filtered?')
    );
    expect(requests.some(request => request.request.url.includes('status=open'))).toBeTrue();
    expect(requests.some(request => request.request.url.includes('status=closed'))).toBeTrue();

    for (const request of requests) {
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

describe('SignalTableComponent price precision', () => {
  let component: SignalTableComponent;
  let fixture: ComponentFixture<SignalTableComponent>;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [SignalTableComponent],
      providers: [provideHttpClient(), provideHttpClientTesting()]
    }).compileComponents();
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
      symbol: 'TESTUSDT', timeframe: '1h', direction: 'BUY', strength: 80,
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
