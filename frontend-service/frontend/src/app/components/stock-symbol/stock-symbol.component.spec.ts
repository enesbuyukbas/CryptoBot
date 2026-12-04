import { TestBed } from '@angular/core/testing';
import { StockSymbolComponent } from './stock-symbol.component';
import { BIST_LOGOS } from './bist-logo-map';

describe('BIST company logos', () => {
  it('maps all 100 tracked stocks to local assets without using crypto logos', () => {
    const fixture = TestBed.createComponent(StockSymbolComponent);
    expect(Object.keys(BIST_LOGOS).length).toBe(100);
    for (const [symbol, path] of Object.entries(BIST_LOGOS)) {
      fixture.componentRef.setInput('value', symbol);
      fixture.detectChanges();
      const image = fixture.nativeElement.querySelector('img');
      expect(image.getAttribute('src')).withContext(symbol).toBe(path);
      expect(path.startsWith('bist-logos/')).toBeTrue();
      expect(image.getAttribute('alt')).toBe('');
      expect(fixture.nativeElement.textContent).toContain(symbol);
    }
    fixture.destroy();
  });

  it('keeps the ticker visible after an image error and resets for another stock', () => {
    const fixture = TestBed.createComponent(StockSymbolComponent);
    fixture.componentRef.setInput('value', 'THYAO'); fixture.detectChanges();
    fixture.nativeElement.querySelector('img').dispatchEvent(new Event('error'));
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('img')).toBeNull();
    expect(fixture.nativeElement.textContent).toContain('THYAO');
    fixture.componentRef.setInput('value', 'ASELS.IS'); fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('img').getAttribute('src')).toBe(BIST_LOGOS['ASELS']);
    fixture.componentRef.setInput('value', 'UNKNOWN'); fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('img')).toBeNull();
    expect(fixture.nativeElement.querySelector('.stock-fallback').textContent).toBe('UN');
    fixture.destroy();
  });
});
