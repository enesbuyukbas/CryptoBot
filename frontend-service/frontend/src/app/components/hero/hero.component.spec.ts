import { LanguageService } from '../../i18n/language.service';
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
    TestBed.inject(LanguageService).setLanguage('tr');
    fixture = TestBed.createComponent(HeroComponent);
    component = fixture.componentInstance;
  });
  afterEach(() => { fixture.destroy(); http.verify({ ignoreCancelled: true }); });

  it('swipes through mobile slides without turning a swipe into a card flip', () => {
    flushAll();
    spyOnProperty(window, 'innerWidth', 'get').and.returnValue(390);
    const touch = (x: number, y: number) => ({ touches: [{clientX:x, clientY:y}], changedTouches:[{clientX:x,clientY:y}] } as unknown as TouchEvent);
    component.startSwipe(touch(250, 100)); component.finishSwipe(touch(100, 105));
    expect(component.current()).toBe(1); expect(component.currentMetric()).toBe(0);
    component.startSwipe(touch(250, 100)); component.finishSwipe(touch(100, 105));
    expect(component.currentMetric()).toBe(1);
    component.toggleFlip('fng'); expect(component.flippedCards()['fng']).toBeUndefined();
    component.startSwipe(touch(100, 100)); component.finishSwipe(touch(250, 105));
    expect(component.currentMetric()).toBe(0);
    component.startSwipe(touch(100, 100)); component.finishSwipe(touch(110, 250));
    expect(component.currentMetric()).toBe(0); expect(component.current()).toBe(1);
    component.startSwipe(touch(250, 100)); component.cancelSwipe(); component.finishSwipe(touch(100, 100));
    expect(component.currentMetric()).toBe(0);
  });

  it('shows source classification, timestamps and attribution without synthetic history', () => {
    flushAll(); fixture.detectChanges();
    expect(component.getFngLabel(45)).toBe('Neutral');
    const element: HTMLElement = fixture.nativeElement;
    expect(element.querySelector('.mcap-chart')).toBeNull();
    expect(element.querySelector('.mcap-change')!.textContent).toContain('—');
    expect(element.textContent).toContain('Çekilme:');
    expect(element.querySelector('a[href="https://alternative.me/crypto/fear-and-greed-index/"]')).toBeTruthy();
    expect(element.querySelector('a[href="https://www.coingecko.com/en/api"]')?.textContent).toContain('Data provided by CoinGecko');
    expect(element.textContent).toContain('BTC+ETH Günlük RSI(14)');
    expect(element.textContent).toContain('30 gün');
  });

  it('keeps provenance on the back and plots only the supplied 24h change', () => {
    flushAll(); fixture.detectChanges();
    const root = fixture.nativeElement as HTMLElement;
    root.querySelectorAll('.card-face--front').forEach(face => expect(face.querySelector('.metric-meta')).toBeNull());
    expect(root.querySelectorAll('.card-face--back .metric-meta').length).toBe(4);
    expect(root.querySelector('.mcap-change-track')).toBeNull();
    for (const value of [-4, 4, 0, -15, 15]) {
      component.market.update(m => m ? { ...m, change24h: value } : m);
      fixture.detectChanges();
      const fill = root.querySelector('.mcap-change-fill') as HTMLElement;
      expect(fill.style.width).toBe(`${Math.min(Math.abs(value), 10) * 5}%`);
      expect(fill.style.left).toBe(`${value < 0 ? 50 - Math.min(Math.abs(value), 10) * 5 : 50}%`);
      expect(fill.classList.contains('is-negative')).toBe(value < 0);
      expect(root.querySelector('.mcap-change-track')!.getAttribute('aria-label')).toContain(`${value}%`);
    }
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

  it('aligns chart areas and values despite wrapped titles and a stale provider', () => {
    flushAll(); component.market.update(m => m ? { ...m, stale: true } : m);
    component.go(1); fixture.detectChanges();
    const root = fixture.nativeElement as HTMLElement;
    const grid = root.querySelector('.metrics-grid') as HTMLElement;
    grid.style.cssText = 'display:grid;width:1120px;grid-template-columns:repeat(4,minmax(0,1fr));';
    root.querySelectorAll<HTMLElement>('.metric-card').forEach(card => {
      card.style.display = 'flex'; card.style.animation = 'none';
    });
    const tops = ['.fng-value-box', '.mcap-value-box', '.alt-value-box', '.rsi-value-box']
      .map(selector => root.querySelector(selector)!.getBoundingClientRect().top);
    expect(Math.max(...tops) - Math.min(...tops)).toBeLessThan(1);
    const alt = root.querySelector('.alt-progress-bar')!.getBoundingClientRect();
    const rsi = root.querySelector('.rsi-scale-bar')!.getBoundingClientRect();
    expect(Math.abs(alt.top - rsi.top)).toBeLessThan(1);
    expect(alt.height).toBeGreaterThan(0);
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

  it('shows provider stale flags except on the market cap card', () => {
    flushAll({ stale: true }); fixture.detectChanges();
    expect(fixture.nativeElement.querySelectorAll('.metric-stale').length).toBe(3);
    expect(fixture.nativeElement.querySelector('.metric-card--mcap .metric-stale')).toBeNull();
  });

  it('refreshes only when visible and immediately after returning to tab', fakeAsync(() => {
    fixture.destroy(); http.match(() => true);
    TestBed.inject(LanguageService).setLanguage('tr');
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
    TestBed.inject(LanguageService).setLanguage('tr');
    fixture = TestBed.createComponent(HeroComponent); component = fixture.componentInstance;
    const now = Date.now();
    flushAll({ freshUntil: new Date(now + 1000).toISOString(), expiresAt: new Date(now + 6000).toISOString() });
    tick(1000);
    expect(component.market()?.stale).toBeTrue();
    document.dispatchEvent(new Event('visibilitychange'));
    for (const request of http.match(() => true)) request.flush({}, {status: 503, statusText: 'Unavailable'});
    for (const request of http.match(r => r.url.startsWith('https://api.coingecko.com/'))) request.flush({}, {status: 503, statusText: 'Unavailable'});
    expect(component.market()?.value).toBe(45);
    expect(component.market()?.stale).toBeTrue();
    tick(5000); fixture.detectChanges();
    expect(component.market()).toBeNull();
    expect(component.errorMcap()).toBe('Veri alınamadı / geçerli veri yok');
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
    TestBed.inject(LanguageService).setLanguage('tr');
    fixture = TestBed.createComponent(HeroComponent); component = fixture.componentInstance;
    const requests = http.match(() => true);
    tick(25_001);
    expect(requests.every(r => r.cancelled)).toBeTrue();
    const publicRequests = http.match(r => r.url.startsWith("https://api.coingecko.com/"));
    expect(publicRequests.length).toBe(2);
    expect(publicRequests.every(r => r.cancelled)).toBeTrue();
    expect(component.loading()).toBeFalse();
    expect(component.error()).toBeTruthy();
    fixture.destroy(); tick(600_000); http.expectNone(() => true);
  }));
});
