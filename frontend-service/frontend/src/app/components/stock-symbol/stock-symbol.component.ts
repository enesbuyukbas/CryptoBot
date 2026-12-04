import { ChangeDetectionStrategy, Component, Input } from '@angular/core';
import { BIST_LOGOS } from './bist-logo-map';

@Component({
  selector: 'app-stock-symbol',
  standalone: true,
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <span class="stock-identity">
      @if (logoUrl && !failed) {
        <img [src]="logoUrl" width="28" height="28" alt="" loading="lazy" decoding="async" (error)="failed = true">
      } @else {
        <span class="stock-fallback" aria-hidden="true">{{ symbol.slice(0, 2) || '?' }}</span>
      }
      <span>{{ symbol }}</span>
    </span>
  `,
  styles: [`
    :host { display: inline-block; vertical-align: middle; }
    .stock-identity { display: inline-flex; align-items: center; gap: 9px; vertical-align: middle; white-space: nowrap; }
    img, .stock-fallback { width: 28px; height: 28px; flex: 0 0 28px; border-radius: 6px; box-sizing: border-box; }
    img { object-fit: contain; padding: 2px; background: #fff; }
    .stock-fallback { display: grid; place-items: center; background: #20334c; border: 1px solid #36506c; color: #b9cbde; font: 600 10px/1 sans-serif; }
    @media (max-width: 600px) { img, .stock-fallback { width: 24px; height: 24px; flex-basis: 24px; } }
  `]
})
export class StockSymbolComponent {
  symbol = '';
  logoUrl: string | null = null;
  failed = false;

  @Input({ required: true }) set value(value: string) {
    const symbol = value.trim().toUpperCase().replace(/\.IS$/, '');
    if (symbol === this.symbol) return;
    this.symbol = symbol;
    this.failed = false;
    this.logoUrl = BIST_LOGOS[symbol] ?? null;
  }
}
