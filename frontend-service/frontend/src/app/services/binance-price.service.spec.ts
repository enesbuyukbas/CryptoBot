import { TestBed } from '@angular/core/testing';
import { provideHttpClient, withXhr } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { BinancePriceService } from './binance-price.service';

describe('BinancePriceService refresh', () => {
  let service: BinancePriceService;
  let http: HttpTestingController;
  beforeEach(() => {
    TestBed.configureTestingModule({ providers: [provideHttpClient(withXhr()), provideHttpClientTesting()] });
    service = TestBed.inject(BinancePriceService);
    http = TestBed.inject(HttpTestingController);
  });
  afterEach(() => http.verify());
  it('bypasses response-time cache on scheduled refresh instead of delaying to 60 seconds', () => {
    let now = 0;
    spyOn(Date, 'now').and.callFake(() => now);
    service.getPrices(['TESTUSDT']).subscribe();
    now = 1000;
    http.expectOne(r => r.url.includes('/ticker/price')).flush([{ symbol: 'TESTUSDT', price: '100' }]);
    now = 30000;
    service.getPrices(['TESTUSDT'], true).subscribe(prices => expect(prices.get('TESTUSDT')).toBe(102));
    http.expectOne(r => r.url.includes('/ticker/price')).flush([{ symbol: 'TESTUSDT', price: '102' }]);
  });
  it('propagates errors instead of disguising them as empty prices', () => {
    let failed = false;
    service.getPrices(['TESTUSDT']).subscribe({ error: () => failed = true });
    http.expectOne(r => r.url.includes('/ticker/price')).flush({}, { status: 500, statusText: 'Failure' });
    expect(failed).toBeTrue();
  });
  it('invalidates cached prices after a failed forced refresh', () => {
    spyOn(Date, 'now').and.returnValue(1000);
    service.getPrices(['TESTUSDT']).subscribe();
    http.expectOne(r => r.url.includes('/ticker/price')).flush([{ symbol: 'TESTUSDT', price: '100' }]);
    service.getPrices(['TESTUSDT'], true).subscribe({ error: () => {} });
    http.expectOne(r => r.url.includes('/ticker/price')).flush({}, { status: 500, statusText: 'Failure' });
    service.getPrices(['TESTUSDT']).subscribe(prices => expect(prices.get('TESTUSDT')).toBe(103));
    http.expectOne(r => r.url.includes('/ticker/price')).flush([{ symbol: 'TESTUSDT', price: '103' }]);
  });
});
