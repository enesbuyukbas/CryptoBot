import { TestBed } from '@angular/core/testing';
import { provideHttpClient, withXhr } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { BinancePriceService } from './binance-price.service';
import { SignalMarket } from '../models/signal-filter.model';

describe('BinancePriceService refresh', () => {
  let service: BinancePriceService;
  let http: HttpTestingController;
  beforeEach(() => {
    TestBed.configureTestingModule({ providers: [provideHttpClient(withXhr()), provideHttpClientTesting()] });
    service = TestBed.inject(BinancePriceService);
    http = TestBed.inject(HttpTestingController);
  });
  afterEach(() => http.verify());
  it('rejects non-Binance markets without HTTP or an empty success', () => {
    for (const symbols of [[], ['THYAO']]) {
      let failed = false;
      service.getPrices(symbols, false, 'equity' as SignalMarket).subscribe({
        next: () => fail('Unsupported market must not produce Binance prices'),
        error: () => failed = true
      });
      expect(failed).toBeTrue();
    }
    http.expectNone(() => true);
  });
  it('isolates identical symbols and caches by market without a Futures symbols parameter', () => {
    service.getPrices(['BTCUSDT']).subscribe(p => expect(p.get('BTCUSDT')).toBe(100));
    const spot = http.expectOne(r => r.url.startsWith('https://api.binance.com/'));
    service.getPrices(['BTCUSDT'], false, 'usdt_perpetual').subscribe(p => {
      expect(p.get('BTCUSDT')).toBe(200);
      expect(p.has('ETHUSDT')).toBeFalse();
    });
    const futures = http.expectOne('https://fapi.binance.com/fapi/v2/ticker/price');
    futures.flush([{symbol: 'BTCUSDT', price: '200'}, {symbol: 'ETHUSDT', price: '300'}]);
    spot.flush([{symbol: 'BTCUSDT', price: '100'}]);
    service.getPrices(['BTCUSDT'], false, 'usdt_perpetual').subscribe(p => expect(p.get('BTCUSDT')).toBe(200));
    service.getPrices(['BTCUSDT']).subscribe(p => expect(p.get('BTCUSDT')).toBe(100));
    http.expectNone(r => r.url.includes('binance.com'));
  });
  it('does not fall back to spot on Futures failure and excludes invalid quotes', () => {
    service.getPrices(['哈基米USDT', 'BADUSDT'], false, 'usdt_perpetual').subscribe(p => {
      expect(p.get('哈基米USDT')).toBe(0.02);
      expect(p.has('BADUSDT')).toBeFalse();
    });
    http.expectOne('https://fapi.binance.com/fapi/v2/ticker/price').flush([
      {symbol: '哈基米USDT', price: '0.02'}, {symbol: 'BADUSDT', price: 'NaN'}]);
    let failed = false;
    service.getPrices(['哈基米USDT'], true, 'usdt_perpetual').subscribe({error: () => failed = true});
    http.expectOne('https://fapi.binance.com/fapi/v2/ticker/price').flush({}, {status: 500, statusText: 'Failure'});
    expect(failed).toBeTrue();
    http.expectNone(r => r.url.startsWith('https://api.binance.com/'));
  });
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
