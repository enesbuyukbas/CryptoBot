import { TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { dailyRsi, lastUtcClose, publicRsi } from './public-rsi';
import { MetricsService } from './metrics.service';

describe('Public daily RSI', () => {
  const now = Date.UTC(2026, 11, 5, 12), end = lastUtcClose(now), day = 86_400_000;
  const rows = (price: (i:number)=>number = i=>100+i, at=end): any[][] => Array.from({length:250},(_,i)=> {
    const start = at + 1 - (250-i)*day, p = price(i); return [start, p, p+1, p-1, p, 1, start+day-1];
  });
  it('matches flat, rising, falling Wilder results and averages both assets', () => {
    expect(dailyRsi(rows(()=>100),end)).toBe(50);
    expect(dailyRsi(rows(),end)).toBe(100);
    expect(dailyRsi(rows(i=>400-i),end)).toBe(0);
    const card=publicRsi(rows(),rows(i=>400-i),end,now);
    expect(card.value).toBe(50); expect(card.sampleCount).toBe(2);
    expect(Date.parse(card.asOf!)).toBe(end); expect(Date.parse(card.expiresAt)).toBe(end+2*day);
  });
  it('rejects gaps, duplicates, missing assets, invalid OHLC and stale last days', () => {
    for (const mutate of [(r:any[][])=>r.splice(20,1), (r:any[][])=>r[20]=r[19],
      (r:any[][])=>r[20][4]=null, (r:any[][])=>r[20][4]=9999, (r:any[][])=>r.pop()]) {
      const r=rows(); mutate(r); expect(()=>dailyRsi(r,end)).toThrow();
    }
    expect(()=>publicRsi(rows(),[],end,now)).toThrow();
    expect(()=>dailyRsi(rows(undefined,end-day),end)).toThrow();
    expect(()=>publicRsi(rows(),rows(),end,now+day)).toThrow();
  });
  it('ignores an open day and requires both public requests, sharing the result', () => {
    const r=rows(); r.push([end+1,1,2,1,1,1,end+day]);
    expect(dailyRsi(r,end)).toBe(100);
    TestBed.configureTestingModule({providers:[provideHttpClient(),provideHttpClientTesting()]});
    const http=TestBed.inject(HttpTestingController), service=TestBed.inject(MetricsService);
    let count=0; service.getAverageRsi().subscribe(()=>count++); service.getAverageRsi().subscribe(()=>count++);
    http.expectOne('/api/metrics/avg-rsi').flush({}, {status:503,statusText:'Unavailable'});
    const requests=http.match(r=>r.url.startsWith('https://data-api.binance.vision/'));
    expect(requests.length).toBe(2); requests[0].flush(rows(undefined,lastUtcClose())); expect(count).toBe(0);
    requests[1].flush(rows(undefined,lastUtcClose())); expect(count).toBe(2);
    service.getAverageRsi().subscribe(()=>count++); expect(count).toBe(3); http.verify();
  });
});
