import { COIN_LOGOS } from './coin-logo-map';
import { ChangeDetectionStrategy, Component, Input } from '@angular/core';

const LOGO_ASSETS = new Set(['BTC', 'ETH', 'BNB', 'SOL', 'XRP', 'ADA', 'DOGE', 'DOT', 'LTC', 'BCH', 'LINK', 'UNI', 'AVAX', 'ATOM', 'XLM', 'TRX', 'ETC', 'ALGO', 'VET', 'FIL', 'ICP', 'AAVE', 'SAND', 'MANA', 'GRT', 'EOS', 'XTZ', 'THETA', 'NEO', 'ZEC', 'DASH', 'COMP', 'CRV', 'SNX', 'SUSHI', 'ENJ', 'BAT', 'CHZ', 'ZIL', 'QTUM', 'ONT', 'RVN']);

@Component({
  selector: 'app-coin-symbol',
  standalone: true,
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <span class="coin-identity">
      @if (logoUrl && !failed) {
        <img [src]="logoUrl" width="22" height="22" alt="" loading="lazy" decoding="async" (error)="failed = true">
      } @else {
        <span class="coin-fallback" aria-hidden="true">{{ initials }}</span>
      }
      <span>{{ symbol }}</span>
    </span>
  `,
  styles: [`
    :host { display: inline-block; vertical-align: middle; }
    .coin-identity { display: inline-flex; align-items: center; gap: 8px; white-space: nowrap; vertical-align: middle; }
    img, .coin-fallback { width: 22px; height: 22px; flex: 0 0 22px; border-radius: 50%; }
    img { object-fit: contain; }
    .coin-fallback { display: inline-flex; align-items: center; justify-content: center; background: #20334c; border: 1px solid #36506c; color: #b9cbde; font: 600 9px/1 sans-serif; letter-spacing: 0; box-sizing: border-box; }
  `]
})
export class CoinSymbolComponent {
  symbol = '';
  logoUrl: string | null = null;
  initials = '?';
  failed = false;

  @Input({ required: true }) set value(value: string) {
    if (value === this.symbol) return;
    this.symbol = value;
    this.failed = false;
    const asset = value.toUpperCase().replace(/USDT$/, '');
    // Prefer exact exchange pairs, including numeric base assets such as 1000CHEEMS.
    this.logoUrl = COIN_LOGOS[value.toUpperCase()] ?? (LOGO_ASSETS.has(asset) ? 'coin-logos/' + asset.toLowerCase() + '.png' : null);
    this.initials = asset.replace(/^[0-9]+/, '').slice(0, 2) || '?';
  }
}
