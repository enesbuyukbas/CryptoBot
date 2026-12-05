import { TestBed, fakeAsync, tick } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { BistMarketComponent } from './bist-market.component';

describe('BIST index cards', () => {
  beforeEach(()=>TestBed.configureTestingModule({imports:[BistMarketComponent],providers:[provideHttpClient(),provideHttpClientTesting()]}));
  it('waits for visibility and does not refetch fresh quotes on quick tab switches',fakeAsync(()=>{
    let hidden=true; spyOnProperty(document,'hidden','get').and.callFake(()=>hidden);
    const f=TestBed.createComponent(BistMarketComponent), http=TestBed.inject(HttpTestingController);
    f.detectChanges(); tick(600000); http.expectNone(()=>true);
    hidden=false; document.dispatchEvent(new Event('visibilitychange'));
    http.expectOne('/api/metrics/bist').flush([]);
    hidden=true; document.dispatchEvent(new Event('visibilitychange')); tick(1000);
    hidden=false; document.dispatchEvent(new Event('visibilitychange')); http.expectNone(()=>true);
    hidden=true; document.dispatchEvent(new Event('visibilitychange')); tick(600000); http.expectNone(()=>true);
    hidden=false; document.dispatchEvent(new Event('visibilitychange')); http.expectOne('/api/metrics/bist').flush([]);
    f.destroy(); http.verify();
  }));
  it('renders three independent indices and preserves missing values',fakeAsync(()=>{
    const f=TestBed.createComponent(BistMarketComponent), http=TestBed.inject(HttpTestingController);
    f.detectChanges(); tick(0);
    http.expectOne('/api/metrics/bist').flush([
      {symbol:'XU100.IS',value:121,changePercent:10,asOf:'2026-12-04T12:00:00Z',series:[100,110,121]},
      {symbol:'USDTRY=X',value:98,changePercent:-2,asOf:'2026-12-04T12:00:00Z',series:[100,99,98]}
    ]); f.detectChanges();
    const cards=f.nativeElement.querySelectorAll('.index-card');
    expect(cards.length).toBe(3); expect(cards[0].querySelector('.change').textContent).toContain('+10');
    expect(cards[1].querySelector('.index-value strong').textContent).toBe('—');
    expect(cards[2].querySelector('.change').classList.contains('negative')).toBeTrue();
    tick(300000); http.expectOne('/api/metrics/bist').flush([], {status:503,statusText:'Unavailable'});
    f.detectChanges(); expect(f.nativeElement.querySelector('.index-value strong').textContent).toBe('—');
    f.destroy();tick(300000);http.verify();
  }));
});
