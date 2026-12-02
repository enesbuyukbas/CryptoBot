import { COIN_LOGOS } from './coin-logo-map';
import { TestBed } from '@angular/core/testing';
import { CoinSymbolComponent } from './coin-symbol.component';

describe('CoinSymbolComponent', () => {
  it('uses local logos and falls back on failure or an unknown ticker', () => {
    const fixture = TestBed.createComponent(CoinSymbolComponent);
    fixture.componentRef.setInput('value', 'BTCUSDT');
    fixture.detectChanges();
    const root: HTMLElement = fixture.nativeElement;
    expect(root.querySelector('img')!.getAttribute('src')).toBe(COIN_LOGOS['BTCUSDT']);
    root.querySelector('img')!.dispatchEvent(new Event('error'));
    fixture.detectChanges();
    expect(root.querySelector('img')).toBeNull();
    expect(root.querySelector('.coin-fallback')!.textContent).toContain('BT');
    fixture.componentRef.setInput('value', 'ETHUSDT');
    fixture.detectChanges();
    expect(root.querySelector('img')!.getAttribute('src')).toBe(COIN_LOGOS['ETHUSDT']);
    fixture.componentRef.setInput('value', 'UNKNOWNCOINUSDT');
    fixture.detectChanges();
    expect(root.querySelector('img')).toBeNull();
    expect(root.querySelector('.coin-fallback')!.textContent).toContain('UN');
    expect(root.textContent).toContain('UNKNOWNCOINUSDT');
    fixture.destroy();
  });
  it('maps newer and numeric-prefix coins to their exact local logos', () => {
    const component = new CoinSymbolComponent();
    for (const symbol of ['PNUTUSDT', 'BOMEUSDT', 'REZUSDT', '1000CHEEMSUSDT', 'ORDIUSDT']) {
      component.value = symbol;
      expect(component.logoUrl).toBeTruthy();
      expect(component.logoUrl).toBe(COIN_LOGOS[symbol]);
      expect(component.logoUrl).toContain('coin-logos/binance/');
    }
    component.value = 'UNKNOWNUSDT';
    expect(component.logoUrl).toBeNull();
  });
});
