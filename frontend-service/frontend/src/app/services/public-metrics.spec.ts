import { TestBed, fakeAsync, tick } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { MetricsService } from './metrics.service';
import { parsePublicMetric } from './public-metrics';

describe('Account-free metric fallback', () => {
  const now = Date.now();
  const global = () => ({data:{total_market_cap:{usd:123456}, updated_at:Math.floor(Date.now()/1000)}});
  const coins = () => Array.from({length:51}, (_,i)=>({id:`coin-${i}`,market_cap_rank:i+1,market_cap:1000-i,
    price_change_percentage_30d_in_currency:i<25 ? 1 : 0,last_updated:new Date(now).toISOString()}));
  it('preserves the top50 BTC-relative calculation and rejects replacement of missing returns', () => {
    expect(parsePublicMetric('altseason',coins(),now).value).toBe(50);
    const bad:any[]=coins();bad[0].price_change_percentage_30d_in_currency=null;
    expect(()=>parsePublicMetric('altseason',bad,now)).toThrow();
  });
  it('rejects duplicates, wrong ranks and old constituents even when another date is absent', () => {
    for(const mutate of [(c:any[])=>c[1].id=c[0].id,(c:any[])=>c[1].market_cap_rank=1,
      (c:any[])=>{c[0].last_updated=null;c[1].last_updated=new Date(now-7*3600000).toISOString();}]) {
      const c=coins();mutate(c);expect(()=>parsePublicMetric('altseason',c,now)).toThrow();
    }
  });
  it('excludes Bitcoin/stablecoin/wrapped IDs, not symbols; ties do not win', () => {
    const c=coins(); c[0].id='bitcoin'; c[1].id='tether';
    expect(()=>parsePublicMetric('altseason',c,now)).toThrow();
    expect(parsePublicMetric('altseason',coins().map(x=>({...x,price_change_percentage_30d_in_currency:0})),now).value).toBe(0);
  });
  it('retains observation time and never extends its expiry', () => {
    const d=global();d.data.updated_at=Math.floor((now-1800000)/1000);
    const parsed=parsePublicMetric('marketCap',d,now);
    expect(Date.parse(parsed.expiresAt)).toBe(d.data.updated_at*1000+3600000);
    expect(()=>parsePublicMetric('marketCap',{data:{total_market_cap:{usd:0}}},now)).toThrow();
  });
  describe('transport',()=> {
    let service:MetricsService, http:HttpTestingController;
    beforeEach(()=>{TestBed.configureTestingModule({providers:[provideHttpClient(),provideHttpClientTesting()]});service=TestBed.inject(MetricsService);http=TestBed.inject(HttpTestingController);});
    afterEach(()=>http.verify());
    const fail=(request:any)=>request.flush({}, {status:503,statusText:'Unavailable'});
    it('uses the backend normally without contacting the public API',()=> {
      let result:any;service.getMarketCap().subscribe(x=>result=x);
      http.expectOne('/api/metrics/market-cap').flush({value:123});expect(result.value).toBe(123);
      http.expectNone(r=>r.url.startsWith('https://api.coingecko.com'));
    });
    it('shares a fallback request and caches it across navigation',()=> {
      let count=0;service.getMarketCap().subscribe(()=>count++);service.getMarketCap().subscribe(()=>count++);
      fail(http.expectOne('/api/metrics/market-cap'));
      const r=http.expectOne('https://api.coingecko.com/api/v3/global');expect(r.request.withCredentials).toBeFalse();
      expect(r.request.headers.has('x-cg-demo-api-key')).toBeFalse();r.flush(global());
      service.getMarketCap().subscribe(()=>count++);expect(count).toBe(3);http.expectNone(()=>true);
    });
    it('backs off public failures for five minutes',fakeAsync(()=> {
      service.getMarketCap().subscribe({error:()=>{}});fail(http.expectOne('/api/metrics/market-cap'));
      http.expectOne('https://api.coingecko.com/api/v3/global').flush({}, {status:429,statusText:'Limited'});
      tick(60000);service.getMarketCap().subscribe({error:()=>{}});fail(http.expectOne('/api/metrics/market-cap'));
      http.expectNone(r=>r.url.startsWith('https://api.coingecko.com'));
    }));
    it('falls back within the UI timeout when the backend hangs',fakeAsync(()=> {
      service.getMarketCap().subscribe();const backend=http.expectOne('/api/metrics/market-cap');tick(8001);
      expect(backend.cancelled).toBeTrue();http.expectOne('https://api.coingecko.com/api/v3/global').flush(global());
    }));
  });
});
