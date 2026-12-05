import { ChangeDetectionStrategy, Component, inject, OnDestroy, OnInit } from '@angular/core';
import { HttpClient } from '@angular/common/http';
import { Subscription, catchError, of, timeout } from 'rxjs';
import { API_BASE_URL } from '../../api-base-url';
import { LanguageService } from '../../i18n/language.service';
import { visiblePolling } from '../../services/visible-polling';

export interface IndexQuote { symbol: string; value: number | null; changePercent: number | null; asOf: string | null; series: number[]; }
@Component({
  selector: 'app-bist-market', standalone: true, changeDetection: ChangeDetectionStrategy.Eager,
  templateUrl: './bist-market.component.html', styleUrl: './bist-market.component.css'
})
export class BistMarketComponent implements OnInit, OnDestroy {
  readonly language = inject(LanguageService);
  private readonly http = inject(HttpClient);
  private readonly url = `${inject(API_BASE_URL)}/api/metrics/bist`;
  private request?: Subscription;
  private polling?: Subscription;
  readonly definitions = [
    {symbol:'XU100.IS', code:'XU100', name:'BIST 100', tr:'Borsa İstanbul', en:'Borsa Istanbul', unit:'Puan', unitEn:'Points', source:'Yahoo Finance'},
    {symbol:'XAUUSD', code:'XAU', name:'XAU/USD', tr:'Ons altın', en:'Gold spot', unit:'USD / ons', unitEn:'USD / troy oz', source:'Gold API'},
    {symbol:'USDTRY=X', code:'USD', name:'USD/TRY', tr:'Dolar / Türk lirası', en:'US dollar / Turkish lira', unit:'TRY / USD', unitEn:'TRY / USD', source:'Yahoo Finance'}
  ];
  quotes: IndexQuote[] = [];
  loading = true;
  text(tr:string,en:string) { return this.language.language() === 'tr' ? tr : en; }
  ngOnInit() {
    this.polling = visiblePolling(300000, () => {
      if (this.request && !this.request.closed) return;
      this.request = this.http.get<IndexQuote[]>(this.url).pipe(
      timeout(18000), catchError(() => of([] as IndexQuote[]))
      ).subscribe(data => { this.quotes = Array.isArray(data) ? data : []; this.loading = false; });
    });
  }
  ngOnDestroy() { this.polling?.unsubscribe(); this.request?.unsubscribe(); }
  quote(symbol:string) { return this.quotes.find(q=>q.symbol === symbol); }
  number(value:number|null|undefined, digits=2) { return value == null || !Number.isFinite(value) ? '—' :
    new Intl.NumberFormat(this.language.locale(),{minimumFractionDigits:digits,maximumFractionDigits:digits}).format(value); }
  change(value:number|null|undefined) { return value == null || !Number.isFinite(value) ? '—' : `${value > 0 ? '+' : ''}${this.number(value)}%`; }
  date(value:string|null|undefined) { return !value || !Number.isFinite(Date.parse(value)) ? '—' : new Intl.DateTimeFormat(this.language.locale(),{
    day:'2-digit',month:'short',hour:'2-digit',minute:'2-digit',hour12:false,timeZone:'Europe/Istanbul'
  }).format(new Date(value)); }
}
