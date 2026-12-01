import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';

import { SignalTableComponent } from './signal-table.component';

describe('SignalTableComponent', () => {
  let component: SignalTableComponent;
  let fixture: ComponentFixture<SignalTableComponent>;
  let http: HttpTestingController;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [SignalTableComponent],
      providers: [provideHttpClient(), provideHttpClientTesting()]
    })
    .compileComponents();

    fixture = TestBed.createComponent(SignalTableComponent);
    component = fixture.componentInstance;
    http = TestBed.inject(HttpTestingController);
    fixture.detectChanges();
  });

  afterEach(() => {
    fixture.destroy();
    http.verify();
  });

  it('should create and finish loading empty signal lists without requesting market prices', () => {
    expect(component).toBeTruthy();

    const requests = http.match(request =>
      request.method === 'GET' && request.url.includes('/api/signals/filtered?')
    );
    expect(requests.some(request => request.request.url.includes('status=open'))).toBeTrue();
    expect(requests.some(request => request.request.url.includes('status=closed'))).toBeTrue();

    for (const request of requests) {
      const params = new URL(request.request.url, 'http://localhost').searchParams;
      request.flush({
        items: [],
        page: Number(params.get('page')),
        pageSize: Number(params.get('pageSize')),
        totalCount: 0,
        totalPages: 0,
        timeframe: params.get('timeframe')
      });
    }
    fixture.detectChanges();

    expect(component.isLoading).toBeFalse();
    expect(component.isHistoryLoading).toBeFalse();
    expect(component.signals).toEqual([]);
    expect(component.historySignals).toEqual([]);
    expect(component.pagedResponse?.totalCount).toBe(0);
    expect(component.historyPagedResponse?.totalCount).toBe(0);
    http.expectNone(request => request.url.includes('/api/v3/ticker/price'));
  });
});
