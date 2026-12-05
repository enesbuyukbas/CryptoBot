import { Component } from '@angular/core';
import { BistMarketComponent } from '../bist-market/bist-market.component';
import { TestBed, fakeAsync, tick } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { BistPreviewComponent } from './bist-preview.component';
import { BIST_ANALYSIS_SOURCE } from '../../bist-analysis-source';
import { LanguageService, LANGUAGE_STORAGE_KEY } from '../../i18n/language.service';

const row = (symbol: string, signal = true) => ({
  symbol, basisTimeframe:'1h', decision:signal ? 'signal' : 'no_signal', publishable:false,
  analysisId:symbol, analyzedAt:'2026-12-04T00:00:00Z', candleClosedAt:'2026-12-03T14:30:00Z',
  referencePrice:{value:100}, history:{bars:1081}, selectedMethod:signal ? 'trend_continuation' : null,
  indicators:{ema20:98.1234, adx:35, atr:2, volumeRatio:null, macd_hist:0},
  candidate:signal ? {direction:'BUY',strength:70,reasons:['TREND_PERFECT'],
    levels:{targetPrice:106.48,stopLoss:96.4,riskReward:1.8}} : null
});
const snapshot = () => ({schema:'bist-equity-snapshot-v1',venue:'bist',market:'equity',currency:'TRY',
  live:false,basisTimeframe:'1h',implementedMethods:['trend_continuation'],generatedAt:'2026-12-04T00:00:00Z',
  summary:{attempted:3,signal:2,no_signal:1,unavailable:0},rows:[row('THYAO'),row('BIMAS'),row('ASELS',false)]});

@Component({selector:'app-bist-market',standalone:true,template:''})
class MarketStub {}

describe('BIST single-stock local preview', () => {
  beforeEach(() => localStorage.removeItem('trendiepilot.bist.favorites.v1'));
  afterEach(() => {
    localStorage.removeItem('trendiepilot.bist.favorites.v1');
    localStorage.removeItem(LANGUAGE_STORAGE_KEY);
  });
  beforeEach(() => TestBed.configureTestingModule({imports:[BistPreviewComponent],
    providers:[provideHttpClient(), provideHttpClientTesting(), {provide:BIST_ANALYSIS_SOURCE,useValue:'preview'}]}).overrideComponent(BistPreviewComponent, {remove:{imports:[BistMarketComponent]},add:{imports:[MarketStub]}}));
  function setup() {
    TestBed.inject(LanguageService).setLanguage('tr');
    const fixture=TestBed.createComponent(BistPreviewComponent);
    const http=TestBed.inject(HttpTestingController);
    fixture.detectChanges();
    http.expectOne('/api/dev/bist-preview').flush(snapshot());
    fixture.detectChanges();
    return {fixture,http,component:fixture.componentInstance};
  }
  it('persists starred stocks across component recreation and shows non-signals with fresh analyses', () => {
    const first=setup();
    first.component.selectStocks('all'); first.fixture.detectChanges();
    const star=first.fixture.nativeElement.querySelector('.favorite-toggle');
    star.click(); first.fixture.detectChanges();
    expect(first.component.expandedSymbol).toBeNull();
    expect(star.getAttribute('aria-pressed')).toBe('true');
    first.component.toggleFavorite('ASELS');
    first.fixture.destroy(); first.http.verify();
    const next=setup(); next.component.selectStocks('favorites');
    expect(next.component.rows.map(r=>r.symbol)).toEqual(['BIMAS','ASELS']);
    next.component.reload();
    const fresh=snapshot(); fresh.rows[2].referencePrice.value=125;
    next.http.expectOne('/api/dev/bist-preview').flush(fresh);
    expect(next.component.rows.find(r=>r.symbol==='ASELS')?.referencePrice?.value).toBe(125);
    next.component.search='asels'; expect(next.component.rows.length).toBe(1);
    next.component.toggleFavorite('ASELS'); expect(next.component.rows.length).toBe(0);
    next.fixture.destroy(); next.http.verify();
  });
  it('handles invalid storage and unavailable persistence without breaking analysis', () => {
    localStorage.setItem('trendiepilot.bist.favorites.v1','broken');
    const {component,fixture,http}=setup();
    expect(component.favorites.size).toBe(0);
    spyOn(Storage.prototype,'setItem').and.throwError('QuotaExceededError');
    expect(()=>component.toggleFavorite('THYAO')).not.toThrow();
    expect(component.isFavorite('THYAO')).toBeTrue();
    expect(component.favoritesStorageFailed).toBeTrue();
    component.toggleFavorite('ASELS');
    expect(component.favorites.size).toBe(2);
    fixture.destroy(); http.verify();
  });
  it('syncs other tabs and keeps favorite filtering out of daily signals', () => {
    const {component,fixture,http}=setup();
    localStorage.setItem('trendiepilot.bist.favorites.v1',JSON.stringify(['ASELS','ASELS',null,'bad!']));
    component.syncFavorites(new StorageEvent('storage',{key:'trendiepilot.bist.favorites.v1'}));
    component.selectStocks('favorites'); expect(component.rows.map(r=>r.symbol)).toEqual(['ASELS']);
    const day=new Intl.DateTimeFormat('en-CA',{timeZone:'Europe/Istanbul',year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date());
    component.selectView(true);
    http.expectOne('/api/v1/bist/today').flush({schema:'bist-equity-today-v1',venue:'bist',market:'equity',currency:'TRY',day,rows:[{...row('THYAO'),todayKey:'THYAO:BUY',firstSeenAt:day+'T10:00:00+03:00',latestStatus:'continuing'}]});
    expect(component.rows.map(r=>r.symbol)).toEqual(['THYAO']);
    component.selectView(false); expect(component.rows.map(r=>r.symbol)).toEqual(['ASELS']);
    fixture.destroy(); http.verify();
  });
  it('refreshes automatically, retains the snapshot on failure and stops on destroy', fakeAsync(() => {
    const {fixture,http,component}=setup();
    component.expandedSymbol='BIMAS';
    const original=component.snapshot;
    tick(60000);
    expect(component.snapshot).toBe(original);
    http.expectOne('/api/dev/bist-preview').flush({}, {status:503,statusText:'Unavailable'});
    expect(component.failed).toBeTrue();
    expect(component.snapshot).toBe(original);
    expect(component.expandedSymbol).toBe('BIMAS');
    tick(60000);
    http.expectOne('/api/dev/bist-preview').flush(snapshot());
    expect(component.failed).toBeFalse();
    fixture.destroy(); tick(60000); http.verify();
  }));
  it('pauses hidden analysis polling and preserves filters and expanded stock on resume', fakeAsync(() => {
    let hidden=false; spyOnProperty(document,'hidden','get').and.callFake(()=>hidden);
    const {fixture,http,component}=setup();
    component.search='BIM'; component.expandedSymbol='BIMAS';
    hidden=true; document.dispatchEvent(new Event('visibilitychange'));
    tick(600000); http.expectNone(()=>true);
    hidden=false; document.dispatchEvent(new Event('visibilitychange'));
    http.expectOne('/api/dev/bist-preview').flush(snapshot());
    expect(component.search).toBe('BIM'); expect(component.expandedSymbol).toBe('BIMAS');
    hidden=true; document.dispatchEvent(new Event('visibilitychange')); tick(1000);
    hidden=false; document.dispatchEvent(new Event('visibilitychange')); http.expectNone(()=>true);
    fixture.destroy(); http.verify();
  }));
  it('uses one list and filters stocks without timeframe controls', () => {
    const {fixture,http,component}=setup();
    expect(component.rows.map(r=>r.symbol)).toEqual(['BIMAS','THYAO']);
    expect(fixture.nativeElement.textContent).not.toContain('Görünümü yenile');
    expect(fixture.nativeElement.textContent).not.toContain('Son tamamlanan taramanın analizleri');
    expect(fixture.nativeElement.querySelectorAll('select').length).toBe(0);
    component.signalsOnly=false; component.search='asels'; fixture.detectChanges();
    expect(component.rows.map(r=>r.symbol)).toEqual(['ASELS']);
    expect(component.rows[0].candidate).toBeNull();
    http.verify(); fixture.destroy();
  });
  it('isolates daily rows and rejects duplicates and previous-day responses', fakeAsync(() => {
    const {fixture,http,component}=setup();
    const day=new Intl.DateTimeFormat('en-CA',{timeZone:'Europe/Istanbul',year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date());
    const daily={...row('THYAO'),todayKey:'THYAO:BUY',firstSeenAt:day+'T10:00:00+03:00',lastCheckedAt:day+'T11:00:00+03:00',latestStatus:'not_present'};
    const payload={schema:'bist-equity-today-v1',venue:'bist',market:'equity',currency:'TRY',day,preview:true,rows:[daily]};
    component.selectView(true);
    http.expectOne('/api/v1/bist/today').flush(payload); fixture.detectChanges();
    expect(component.rows.length).toBe(1);
    expect(fixture.nativeElement.querySelector('.daily-state').textContent).toContain('Artık oluşmuyor');
    expect(fixture.nativeElement.querySelector('.preview-note')).not.toBeNull();
    component.selectView(false); expect(component.rows.length).toBe(2);
    component.selectView(true); http.expectOne('/api/v1/bist/today').flush({...payload,rows:[daily,daily]});
    expect(component.todayFailed).toBeTrue(); expect(component.rows.length).toBe(0);
    component.selectView(true); http.expectOne('/api/v1/bist/today').flush({...payload,day:'2000-01-01'});
    expect(component.rows.length).toBe(0);
    fixture.destroy(); http.verify();
  }));
  it('opens details from the row while keeping the star independent and the symbol accessible', () => {
    const {fixture,http,component}=setup();
    const row=fixture.nativeElement.querySelector('.analysis-row');
    const symbol=row.querySelector('.stock-toggle');
    expect(row.querySelector('.chevron')).toBeNull();
    expect(symbol.querySelector('app-stock-symbol')).not.toBeNull();
    expect(symbol.tagName).toBe('BUTTON');
    row.click(); fixture.detectChanges();
    expect(symbol.getAttribute('aria-expanded')).toBe('true');
    const opened=component.expandedSymbol;
    row.querySelector('.favorite-toggle').click(); fixture.detectChanges();
    expect(component.expandedSymbol).toBe(opened);
    symbol.click(); fixture.detectChanges();
    expect(component.expandedSymbol).toBeNull();
    expect(symbol.getAttribute('aria-expanded')).toBe('false');
    http.verify(); fixture.destroy();
  });
  it('opens one accessible detail panel and preserves values and missing data', () => {
    const {fixture,http,component}=setup();
    const buttons=fixture.nativeElement.querySelectorAll('.stock-toggle');
    buttons[0].click(); fixture.detectChanges();
    expect(buttons[0].getAttribute('aria-expanded')).toBe('true');
    expect(fixture.nativeElement.querySelector('.reasons').textContent).not.toContain('TREND_PERFECT');
    expect(fixture.nativeElement.querySelector('[data-indicator="ema20"]').textContent.trim()).toBe(component.number(98.1234));
    expect(fixture.nativeElement.querySelector('[data-indicator="volumeRatio"]').textContent.trim()).toBe('—');
    expect(fixture.nativeElement.querySelector('[data-indicator="macd_hist"]').textContent.trim()).toBe('0');
    expect(fixture.nativeElement.querySelector('.analysis-row time').getAttribute('datetime')).toBe('2026-12-03T14:30:00Z');
    buttons[1].click(); fixture.detectChanges();
    expect(component.expandedSymbol).toBe('THYAO');
    expect(fixture.nativeElement.querySelectorAll('.analysis-detail').length).toBe(1);
    expect(fixture.nativeElement.querySelector('#bist-detail-BIMAS')).toBeNull();
    buttons[1].click(); fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('.analysis-detail')).toBeNull();
    http.verify(); fixture.destroy();
  });
  it('rejects foreign, live, mixed-basis, experimental and duplicate snapshots', () => {
    const {fixture,http,component}=setup();
    const invalid = [
      {...snapshot(),venue:'binance'}, {...snapshot(),live:true}, {...snapshot(),basisTimeframe:'15m'},
      {...snapshot(),implementedMethods:['pullback']},
      {...snapshot(),rows:[row('THYAO'),row('THYAO')]},
      {...snapshot(),rows:[{...row('THYAO'),basisTimeframe:'1d'}]}
    ];
    for (const data of invalid) {
      component.reload();
      expect(component.snapshot).toBeNull();
      http.expectOne('/api/dev/bist-preview').flush(data);
      expect(component.failed).toBeTrue(); expect(component.rows).toEqual([]);
    }
    http.verify(); fixture.destroy();
  });
  it('clears prior values and details when reload fails', () => {
    const {fixture,http,component}=setup();
    component.toggle(component.rows[0]); component.reload();
    http.expectOne('/api/dev/bist-preview').flush({}, {status:404,statusText:'Not Found'});
    fixture.detectChanges();
    expect(component.expandedSymbol).toBeNull(); expect(component.snapshot).toBeNull();
    expect(fixture.nativeElement.querySelector('[role="alert"]')).not.toBeNull();
    http.verify(); fixture.destroy();
  });
  it('reads the database API without falling back to a preview or crypto endpoint', () => {
    TestBed.overrideProvider(BIST_ANALYSIS_SOURCE,{useValue:'database'});
    const fixture=TestBed.createComponent(BistPreviewComponent);
    const http=TestBed.inject(HttpTestingController);
    fixture.detectChanges();
    http.expectOne('/api/v1/bist/analysis').flush(snapshot());
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelectorAll('.analysis-row').length).toBe(2);
    fixture.nativeElement.querySelector('.stock-toggle').click(); fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('[data-indicator="adx"]').textContent.trim()).toBe('35');
    fixture.componentInstance.reload();
    http.expectOne('/api/v1/bist/analysis').flush({}, {status:503,statusText:'Unavailable'});
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelectorAll('.analysis-row').length).toBe(0);
    expect(fixture.nativeElement.querySelector('[role="alert"]')).not.toBeNull();
    http.expectNone('/api/dev/bist-preview');
    http.verify(); fixture.destroy();
  });
  it('distinguishes awaiting the first scan from missing routes and storage errors', () => {
    TestBed.overrideProvider(BIST_ANALYSIS_SOURCE,{useValue:'database'});
    const fixture=TestBed.createComponent(BistPreviewComponent);
    const http=TestBed.inject(HttpTestingController);
    fixture.detectChanges();
    http.expectOne('/api/v1/bist/analysis').flush({code:'bist_analysis_pending'}, {status:404,statusText:'Not Found'});
    fixture.detectChanges();
    expect(fixture.componentInstance.pending).toBeTrue();
    expect(fixture.nativeElement.querySelector('[role="status"]')).not.toBeNull();
    expect(fixture.nativeElement.querySelector('[role="alert"]')).toBeNull();
    for (const status of [404,503]) {
      fixture.componentInstance.reload();
      http.expectOne('/api/v1/bist/analysis').flush({}, {status,statusText:'Failure'});
      fixture.detectChanges();
      expect(fixture.componentInstance.pending).toBeFalse();
      expect(fixture.nativeElement.querySelector('[role="alert"]')).not.toBeNull();
    }
    fixture.componentInstance.reload();
    http.expectOne('/api/v1/bist/analysis').flush(snapshot());
    fixture.detectChanges();
    expect(fixture.componentInstance.failed).toBeFalse();
    expect(fixture.nativeElement.querySelectorAll('.analysis-row').length).toBe(2);
    http.expectNone('/api/dev/bist-preview');
    http.verify(); fixture.destroy();
  });
});

describe('BIST default source', () => {
  it('uses the database without requiring a production build', () => {
    TestBed.configureTestingModule({});
    expect(TestBed.inject(BIST_ANALYSIS_SOURCE)).toBe('database');
  });
});
