import { TestBed } from '@angular/core/testing';
import { GuideComponent } from './guide.component';
import { LanguageService } from '../../i18n/language.service';

describe('Guide table fields', () => {
  it('explains all three markets and translates their distinct workflows', async () => {
    await TestBed.configureTestingModule({ imports: [GuideComponent] }).compileComponents();
    const fixture = TestBed.createComponent(GuideComponent);
    const language = TestBed.inject(LanguageService);
    language.setLanguage('tr'); fixture.detectChanges();
    const cards = fixture.nativeElement.querySelectorAll('.market-guide-card');
    expect(cards.length).toBe(3);
    expect(cards[0].textContent).toContain('Binance Spot');
    expect(cards[1].textContent).toContain('Vadeli İşlemler');
    expect(cards[2].textContent).toContain('kapanmış 1 saatlik');
    language.setLanguage('en'); fixture.detectChanges();
    expect(cards[1].textContent).toContain('Futures Trading');
    expect(cards[2].textContent).toContain('closed hourly candles');
    expect(fixture.nativeElement.querySelector('h1').textContent).toContain('Understand Markets');
    fixture.destroy();
  });
  it('shows all fields and keeps only one accessible explanation open', async () => {
    await TestBed.configureTestingModule({ imports: [GuideComponent] }).compileComponents();
    const fixture = TestBed.createComponent(GuideComponent);
    const language = TestBed.inject(LanguageService);
    language.setLanguage('tr'); fixture.detectChanges();
    try {
      const component = fixture.componentInstance;
      expect(component.indicators.map(f => f.id)).toEqual(['symbol', 'timeframeBadges', 'direction', 'strength', 'entry', 'current', 'change', 'target', 'stop', 'opened', 'outcome', 'outcomePrice', 'ended', 'reasons']);
      const root: HTMLElement = fixture.nativeElement;
      expect(root.querySelector('.field-view-switch')).toBeNull();
      const buttons = root.querySelectorAll<HTMLButtonElement>('.field-guide-grid .ind-header');
      const panel = (button: HTMLButtonElement) => root.querySelector<HTMLElement>('#' + button.getAttribute('aria-controls'))!;
      buttons[0].click(); fixture.detectChanges();
      expect(buttons[0].getAttribute('aria-expanded')).toBe('true');
      expect(panel(buttons[0]).getAttribute('aria-hidden')).toBe('false');
      buttons[2].click(); fixture.detectChanges();
      expect(buttons[0].getAttribute('aria-expanded')).toBe('false');
      expect(panel(buttons[0]).hasAttribute('inert')).toBeTrue();
      expect(buttons[2].getAttribute('aria-expanded')).toBe('true');
      expect(component.indicators.filter(f => f.active).length).toBe(1);
      language.setLanguage('en'); fixture.detectChanges();
      expect(panel(buttons[2]).textContent).toContain('upward scenario');
      expect(root.querySelector('.field-guide-grid')!.textContent).toContain('Outcome Price');
      buttons[2].click(); fixture.detectChanges();
      expect(component.indicators.some(f => f.active)).toBeFalse();
    } finally { fixture.destroy(); }
  });
  it('opens one reason at a time and translates the current strategy explanations', async () => {
    await TestBed.configureTestingModule({ imports: [GuideComponent] }).compileComponents();
    const fixture = TestBed.createComponent(GuideComponent);
    const language = TestBed.inject(LanguageService);
    language.setLanguage('tr'); fixture.detectChanges();
    try {
      const root: HTMLElement = fixture.nativeElement;
      const first = root.querySelector<HTMLButtonElement>('[aria-controls="reason-guide-ADX_VERY_STRONG"]')!;
      const second = root.querySelector<HTMLButtonElement>('[aria-controls="reason-guide-VOLUME_ABOVE_AVG"]')!;
      first.click(); fixture.detectChanges();
      expect(first.getAttribute('aria-expanded')).toBe('true');
      expect(root.querySelector('#reason-guide-ADX_VERY_STRONG')!.textContent).toContain('ADX > 50');
      second.click(); fixture.detectChanges();
      expect(first.getAttribute('aria-expanded')).toBe('false');
      expect(root.querySelector('#reason-guide-ADX_VERY_STRONG')!.hasAttribute('inert')).toBeTrue();
      expect(second.getAttribute('aria-expanded')).toBe('true');
      language.setLanguage('en'); fixture.detectChanges();
      expect(second.textContent).toContain('Volume Above Avg');
      expect(root.querySelector('#reason-guide-VOLUME_ABOVE_AVG')!.textContent).toContain('1.2 times');
      second.click(); fixture.detectChanges();
      expect(fixture.componentInstance.openReasonCode).toBeNull();
    } finally { fixture.destroy(); }
  });

  it('keeps one FAQ open and preserves it when the language changes', async () => {
    await TestBed.configureTestingModule({ imports: [GuideComponent] }).compileComponents();
    const fixture = TestBed.createComponent(GuideComponent);
    const language = TestBed.inject(LanguageService);
    language.setLanguage('tr'); fixture.detectChanges();
    try {
      const root: HTMLElement = fixture.nativeElement;
      const buttons = root.querySelectorAll<HTMLButtonElement>('.faq-question');
      buttons[0].click(); fixture.detectChanges();
      expect(buttons[0].getAttribute('aria-expanded')).toBe('true');
      buttons[1].click(); fixture.detectChanges();
      expect(buttons[0].getAttribute('aria-expanded')).toBe('false');
      expect(root.querySelector('#faq-0')!.hasAttribute('inert')).toBeTrue();
      expect(root.querySelector('#faq-1')!.getAttribute('aria-hidden')).toBe('false');
      language.setLanguage('en'); fixture.detectChanges();
      expect(buttons[1].textContent).toContain('Why do some symbols have no signal?');
      expect(buttons[1].getAttribute('aria-expanded')).toBe('true');
      expect(root.querySelector('#faq-1')!.textContent).toContain('Sufficient historical data');
      buttons[1].click(); fixture.detectChanges();
      expect(fixture.componentInstance.faqs.every(faq => !faq.open)).toBeTrue();
    } finally { fixture.destroy(); }
  });

});
