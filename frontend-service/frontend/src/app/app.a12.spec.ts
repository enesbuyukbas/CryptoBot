import { LanguageService } from './i18n/language.service';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideHttpClient, withXhr } from '@angular/common/http';
import { provideHttpClientTesting, HttpTestingController } from '@angular/common/http/testing';
import { Router, provideRouter } from '@angular/router';
import { Title } from '@angular/platform-browser';
import { AppComponent } from './app.component';
import { routes } from './app.routes';
import { API_BASE_URL } from './api-base-url';
import { SignalService } from './services/signal.service';
import { MetricsService } from './services/metrics.service';
import { GuideComponent } from './pages/guide/guide.component';

describe('A12 API configuration', () => {
  afterEach(() => TestBed.inject(HttpTestingController).verify());
  for (const base of ['', 'https://offline.invalid/backend']) {
    it('uses one base for signal and metric requests: ' + (base || 'same origin'), () => {
      TestBed.configureTestingModule({providers: [
        provideHttpClient(withXhr()), provideHttpClientTesting(), {provide: API_BASE_URL, useValue: base}
      ]});
      const http = TestBed.inject(HttpTestingController);
      TestBed.inject(SignalService).getSignals().subscribe();
      const metrics = TestBed.inject(MetricsService);
      metrics.getFng().subscribe(); metrics.getMarketCap().subscribe();
      metrics.getAltseason().subscribe(); metrics.getAverageRsi().subscribe();
      for (const path of ['/v1/signals', '/metrics/fng', '/metrics/market-cap', '/metrics/altseason', '/metrics/avg-rsi']) {
        const request = http.expectOne(base + '/api' + path);
        expect(request.request.method).toBe('GET');
        request.flush({});
      }
    });
  }
});

describe('A12 routes and navigation', () => {
  let fixture: ComponentFixture<AppComponent>;
  let router: Router;
  let http: HttpTestingController;
  beforeEach(async () => {
    await TestBed.configureTestingModule({imports: [AppComponent],
      providers: [provideRouter(routes), provideHttpClient(withXhr()), provideHttpClientTesting()]}).compileComponents();
    http = TestBed.inject(HttpTestingController); router = TestBed.inject(Router);
    TestBed.inject(LanguageService).setLanguage('tr');
    fixture = TestBed.createComponent(AppComponent); fixture.detectChanges();
  });
  afterEach(() => { fixture.destroy(); http.verify({ignoreCancelled: true}); });

  it('loads guide/contact without starting dashboard polling and provides a 404 route', async () => {
    await router.navigateByUrl('/guide'); fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('app-guide')).toBeTruthy();
    expect(fixture.nativeElement.querySelector('app-hero')).toBeNull();
    expect(TestBed.inject(Title).getTitle()).toContain('Rehber');
    await router.navigateByUrl('/contact'); fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('a[href^="mailto:"]')).toBeTruthy();
    await router.navigateByUrl('/missing-page'); fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('Sayfa bulunamadı');
    http.expectNone(() => true);
  });

  it('redirects /home and renders the dashboard for root query strings/fragments', async () => {
    await router.navigateByUrl('/home'); fixture.detectChanges();
    expect(router.url).toBe('/');
    expect(fixture.nativeElement.querySelector('app-hero')).toBeTruthy();
    for (const req of http.match(() => true)) {
      if (req.request.url.includes('/signals/filtered')) req.flush({items: [], totalCount: 0, totalPages: 0});
      else req.flush({}, {status: 503, statusText: 'Fixture unavailable'});
    }
    await router.navigateByUrl('/?source=test#main-content'); fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('app-hero')).toBeTruthy();
    expect(fixture.nativeElement.querySelector('app-signal-table')).toBeTruthy();
    await router.navigateByUrl('/guide'); fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('app-hero')).toBeNull();
  });

  it('has a skip target, current-page indication and keyboard-closeable mobile menu', async () => {
    await router.navigateByUrl('/guide'); fixture.detectChanges();
    const root: HTMLElement = fixture.nativeElement;
    expect(root.querySelector('.skip-link')?.getAttribute('href')).toBe('#main-content');
    expect(root.querySelector('main')?.tabIndex).toBe(-1);
    expect(root.querySelector('a[aria-current="page"]')?.textContent).toContain('Rehber');
    const toggle = root.querySelector('.navbar-toggler') as HTMLButtonElement;
    toggle.click(); fixture.detectChanges();
    expect(toggle.getAttribute('aria-expanded')).toBe('true');
    root.querySelector('#navbarNav')!.dispatchEvent(new KeyboardEvent('keydown', {key:'Escape',bubbles:true}));
    fixture.detectChanges();
    expect(toggle.getAttribute('aria-expanded')).toBe('false');
    expect(document.activeElement).toBe(toggle);
    toggle.click(); fixture.detectChanges();
    await router.navigateByUrl('/contact'); fixture.detectChanges();
    expect(fixture.componentInstance.isNavOpen).toBeFalse();
  });
});

describe('A12 guide keyboard disclosures', () => {
  it('exposes indicator/FAQ buttons and supports Space on the LONG card', async () => {
    await TestBed.configureTestingModule({imports: [GuideComponent]}).compileComponents();
    TestBed.inject(LanguageService).setLanguage('tr');
    const fixture = TestBed.createComponent(GuideComponent);
    try {
      fixture.detectChanges();
      const root: HTMLElement = fixture.nativeElement;
      const indicator = root.querySelector('.ind-header') as HTMLButtonElement;
      expect(indicator.tagName).toBe('BUTTON');
      indicator.click(); fixture.detectChanges();
      expect(indicator.getAttribute('aria-expanded')).toBe('true');
      expect((root.querySelector('#indicator-0') as HTMLElement).hidden).toBeFalse();
      const faq = root.querySelector('.faq-question') as HTMLButtonElement;
      faq.click(); fixture.detectChanges();
      expect(faq.getAttribute('aria-expanded')).toBe('true');
      const flip = root.querySelector('.flip-card')!;
      const space = new KeyboardEvent('keydown', {key: ' ', bubbles: true, cancelable: true});
      flip.dispatchEvent(space); fixture.detectChanges();
      expect(space.defaultPrevented).toBeTrue();
      expect(flip.getAttribute('aria-pressed')).toBe('true');
      expect(root.textContent).not.toContain('Günlük Sinyal');
      expect(root.textContent).toContain('bir başarı olasılığı değildir');
    } finally { fixture.destroy(); }
  });
});
