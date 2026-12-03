import { TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { BistPreviewComponent } from './bist-preview.component';

describe('BIST local preview', () => {
  beforeEach(() => TestBed.configureTestingModule({imports:[BistPreviewComponent],
    providers:[provideHttpClient(), provideHttpClientTesting()]}));

  it('keeps real analysis separate from unverified outcomes and filters timeframes', () => {
    const fixture = TestBed.createComponent(BistPreviewComponent);
    const component = fixture.componentInstance;
    const http = TestBed.inject(HttpTestingController);
    fixture.detectChanges();
    http.expectOne('/api/dev/bist-preview').flush({schema:'bist-local-dashboard-v1', venue:'bist',
      market:'equity', currency:'TRY', live:false, generatedAt:'2026-12-03T12:00:00Z', summary:{},
      rows:[{symbol:'THYAO', timeframe:'15m', decision:'signal', strength:70, outcome:'unverified', reasons:[]},
            {symbol:'BIMAS', timeframe:'1h', decision:'signal', strength:80, outcome:'unverified', reasons:[]},
            {symbol:'ASELS', timeframe:'15m', decision:'no_signal', strength:null, reasons:[]}]});
    expect(component.rows.map(r=>r.symbol)).toEqual(['THYAO']);
    component.timeframe='1h';
    expect(component.rows.map(r=>r.symbol)).toEqual(['BIMAS']);
    component.timeframe='15m'; component.signalsOnly=false;
    expect(component.rows.length).toBe(2);
    component.search='asels';
    expect(component.rows[0].decision).toBe('no_signal');
    http.verify(); fixture.destroy();
  });

  it('rejects Binance/live responses and clears old data on failed reload', () => {
    const fixture = TestBed.createComponent(BistPreviewComponent);
    const component=fixture.componentInstance;
    const http=TestBed.inject(HttpTestingController);
    component.reload();
    http.expectOne('/api/dev/bist-preview').flush({schema:'bist-local-dashboard-v1', venue:'binance', market:'spot', currency:'USDT', live:true});
    expect(component.failed).toBeTrue(); expect(component.snapshot).toBeNull();
    component.reload();
    http.expectOne('/api/dev/bist-preview').flush({}, {status:404, statusText:'Not Found'});
    expect(component.failed).toBeTrue(); expect(component.rows).toEqual([]);
    http.verify(); fixture.destroy();
  });
});
