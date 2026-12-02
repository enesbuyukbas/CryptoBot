import { ComponentFixture, TestBed, fakeAsync, tick } from '@angular/core/testing';
import { provideHttpClient, withXhr } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { HeroComponent } from './hero.component';
import { MetricCard } from '../../models/metric-card.model';

describe('Hero A09 metrics', () => {
  let fixture: ComponentFixture<HeroComponent>;
  let component: HeroComponent;
  let http: HttpTestingController;
  let hidden: boolean;
  const keys: Record<string, MetricCard['key']> = {
    fng: 'fng', 'market-cap': 'marketCap', altseason: 'altseason', 'avg-rsi': 'avgRsi'
  };
  function data(key: MetricCard['key'], overrides: Partial<MetricCard> = {}): MetricCard {
    const now = Date.now();
    const expected = key === 'altseason' ? 50 : key === 'avgRsi' ? 2 : 1;
    return {
      key, label: key, value: 45, source: 'fixture', period: 'test', methodologyVersion: 'test-v1',
      sampleCount: expected, expectedCount: expected, asOf: new Date(now).toISOString(),
      fetchedAt: new Date(now).toISOString(), freshUntil: new Date(now + 300_000).toISOString(),
      expiresAt: new Date(now + 3_600_000).toISOString(), stale: false,
      classification: key === 'fng' ? 'Neutral' : null, change24h: null, ...overrides
    };
  }
  function flushAll(overrides: Partial<MetricCard> = {}) {
    for (const request of http.match(r => r.url.startsWith('/api/metrics/'))) {
      const key = keys[request.request.url.split('/').pop()!];
      request.flush(data(key, overrides));
    }
  }
  beforeEach(async () => {
    hidden = false;
    spyOnProperty(document, 'hidden', 'get').and.callFake(() => hidden);
    await TestBed.configureTestingModule({ imports: [HeroComponent],
      providers: [provideHttpClient(withXhr()), provideHttpClientTesting()] }).compileComponents();
    http = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(HeroComponent);
    component = fixture.componentInstance;
  });
  afterEach(() => { fixture.destroy(); http.verify({ ignoreCancelled: true }); });

  it('shows source classification, timestamps and attribution without synthetic history', () => {
    flushAll(); fixture.detectChanges();
    expect(component.getFngLabel(45)).toBe('Neutral');
    const element: HTMLElement = fixture.nativeElement;
    expect(element.querySelector('.mcap-chart')).toBeNull();
    expect(element.querySelector('.mcap-change')!.textContent).toContain('—');
    expect(element.textContent).toContain('Çekilme:');
    expect(element.querySelector('a[href="https://alternative.me/crypto/fear-and-greed-index/"]')).toBeTruthy();
    expect(element.textContent).toContain('BTC+ETH Günlük RSI(14)');
    expect(element.textContent).toContain('30 gün');
  });

  it('A12 keeps hidden slides inert and detail controls keyboard reachable', () => {
    flushAll(); fixture.detectChanges();
    const root: HTMLElement = fixture.nativeElement;
    expect(root.querySelector('.slide.inactive')?.hasAttribute('inert')).toBeTrue();
    component.go(1); fixture.detectChanges();
    const button = root.querySelector('.metric-card') as HTMLElement;
    expect(button.getAttribute('role')).toBe('button');
    expect(button.tabIndex).toBe(0);
    expect(root.querySelector('.metric-details-toggle')).toBeNull();
    button.click(); fixture.detectChanges();
    expect(button.getAttribute('aria-expanded')).toBe('true');
    expect(root.querySelector('#metric-detail-fng')?.getAttribute('aria-hidden')).toBe('false');
    expect(root.querySelector('.card-face--front')?.hasAttribute('inert')).toBeTrue();
    button.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
    fixture.detectChanges();
    expect(button.getAttribute('aria-expanded')).toBe('false');
    const space = new KeyboardEvent('keydown', { key: ' ', bubbles: true, cancelable: true });
    button.dispatchEvent(space); fixture.detectChanges();
    expect(space.defaultPrevented).toBeTrue();
    expect(button.getAttribute('aria-expanded')).toBe('true');
  });

  it('preserves unknown observation date instead of replacing it with fetch time', () => {
    for (const request of http.match(() => true)) {
      const key = keys[request.request.url.split('/').pop()!];
      request.flush(data(key, key === 'marketCap' ? { asOf: null } : {}));
    }
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('tarihi bilinmiyor');
  });

  it('rejects partial coverage, invalid numeric data and invalid source classification', () => {
    for (const request of http.match(() => true)) {
      const key = keys[request.request.url.split('/').pop()!];
      request.flush(data(key, key === 'altseason' ? {sampleCount: 49} :
        key === 'fng' ? {classification: 'made up'} : {value: -1}));
    }
    fixture.detectChanges();
    expect(component.fng()).toBeNull(); expect(component.market()).toBeNull();
    expect(component.alt()).toBeNull(); expect(component.avgRsi()).toBeNull();
    expect(fixture.nativeElement.textContent).toContain('Veri alınamadı');
    expect(fixture.nativeElement.querySelector('.fng-label')).toBeNull();
  });

  it('shows provider stale flag visibly', () => {
    flushAll({ stale: true }); fixture.detectChanges();
    expect(fixture.nativeElement.querySelectorAll('.metric-stale').length).toBe(4);
  });

  it('refreshes only when visible and immediately after returning to tab', fakeAsync(() => {
    fixture.destroy(); http.match(() => true);
    fixture = TestBed.createComponent(HeroComponent); component = fixture.componentInstance;
    flushAll();
    hidden = true; tick(300_000); http.expectNone(() => true);
    hidden = false; document.dispatchEvent(new Event('visibilitychange'));
    const requests = http.match(() => true); expect(requests.length).toBe(4);
    for (const request of requests) request.flush(data(keys[request.request.url.split('/').pop()!]));
    tick(300_000);
    expect(http.match(() => true).length).toBe(4);
    fixture.destroy();
  }));

  it('retains last valid data on refresh error, then removes it at hard expiry', fakeAsync(() => {
    // Fixture is created before fakeAsync starts; recreate so all timers use the controlled clock.
    fixture.destroy(); http.match(() => true);
    fixture = TestBed.createComponent(HeroComponent); component = fixture.componentInstance;
    const now = Date.now();
    flushAll({ freshUntil: new Date(now + 1000).toISOString(), expiresAt: new Date(now + 6000).toISOString() });
    tick(1000);
    expect(component.market()?.stale).toBeTrue();
    document.dispatchEvent(new Event('visibilitychange'));
    for (const request of http.match(() => true)) request.flush({}, {status: 503, statusText: 'Unavailable'});
    expect(component.market()?.value).toBe(45);
    expect(component.market()?.stale).toBeTrue();
    tick(5000); fixture.detectChanges();
    expect(component.market()).toBeNull();
    expect(fixture.nativeElement.textContent).toContain('Veri güncelliğini yitirdi');
    fixture.destroy();
  }));

  it('does not accept a fresh fetch time as proof of fresh source data', () => {
    flushAll({ asOf: new Date(Date.now() - 72 * 3_600_000).toISOString() });
    expect(component.market()).toBeNull(); expect(component.fng()).toBeNull();
  });

  it('does not overlap pending refreshes and cancels them on destroy', () => {
    document.dispatchEvent(new Event('visibilitychange'));
    const requests = http.match(() => true); expect(requests.length).toBe(4);
    const remove = spyOn(document, 'removeEventListener').and.callThrough();
    fixture.destroy();
    expect(requests.every(r => r.cancelled)).toBeTrue();
    expect(remove).toHaveBeenCalledWith('visibilitychange', jasmine.any(Function));
    document.dispatchEvent(new Event('visibilitychange'));
    http.expectNone(() => true);
  });

  it('times out requests and releases loading state', fakeAsync(() => {
    fixture.destroy(); http.match(() => true);
    fixture = TestBed.createComponent(HeroComponent); component = fixture.componentInstance;
    const requests = http.match(() => true);
    tick(25_001);
    expect(requests.every(r => r.cancelled)).toBeTrue();
    expect(component.loading()).toBeFalse();
    expect(component.error()).toBeTruthy();
    fixture.destroy(); tick(600_000); http.expectNone(() => true);
  }));
});
