import { fakeAsync, TestBed, tick } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { SignalTableComponent } from './signal-table.component';

describe('BIST market isolation', () => {
  it('cancels Binance requests, pauses polling, and reloads Spot on return', fakeAsync(() => {
    TestBed.configureTestingModule({imports:[SignalTableComponent], providers:[provideHttpClient(),provideHttpClientTesting()]});
    const fixture=TestBed.createComponent(SignalTableComponent);
    const component=fixture.componentInstance;
    const http=TestBed.inject(HttpTestingController);
    component.ngOnInit();
    const initial=http.match(()=>true);
    expect(initial.length).toBeGreaterThan(0);
    component.showBistPreview();
    expect(initial.every(r=>r.cancelled)).toBeTrue();
    tick(60000);
    http.expectNone(()=>true);
    component.onMarketChange('spot');
    expect(component.bistPreview).toBeFalse();
    const resumed=http.match(()=>true);
    expect(resumed.length).toBeGreaterThan(0);
    expect(resumed.every(r=>r.request.url.includes('market=spot') || r.request.params.get('market')==='spot')).toBeTrue();
    fixture.destroy();
    http.verify();
  }));
});
