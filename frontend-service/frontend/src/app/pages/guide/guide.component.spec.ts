import { TestBed } from '@angular/core/testing';
import { GuideComponent } from './guide.component';
import { LanguageService } from '../../i18n/language.service';

describe('Guide table fields', () => {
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
});
