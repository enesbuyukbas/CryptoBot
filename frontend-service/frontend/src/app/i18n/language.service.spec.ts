import { Component } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter, Router, TitleStrategy } from '@angular/router';
import { Title } from '@angular/platform-browser';
import { LanguageService, LANGUAGE_STORAGE_KEY } from './language.service';
import { TranslatePipe } from './translate.pipe';
import { LocalizedTitleStrategy } from './localized-title.strategy';
import { AppComponent } from '../app.component';
import { GuideComponent } from '../pages/guide/guide.component';

@Component({ standalone: true, imports: [TranslatePipe], template: `{{ 'Active Signals' | translate }}` })
class LanguageFixture {}

describe('Language selection', () => {
  let get: jasmine.Spy;
  let set: jasmine.Spy;
  const originalLang = document.documentElement.lang;
  beforeEach(() => {
    get = spyOn(Storage.prototype, 'getItem').and.returnValue(null);
    set = spyOn(Storage.prototype, 'setItem');
    spyOnProperty(navigator, 'language', 'get').and.returnValue('tr-TR');
  });
  afterEach(() => { document.documentElement.lang = originalLang; });

  it('uses Turkish browser language and English for other languages', () => {
    expect(TestBed.inject(LanguageService).language()).toBe('tr');
    TestBed.resetTestingModule();
    (Object.getOwnPropertyDescriptor(navigator, 'language')!.get as jasmine.Spy).and.returnValue('de-DE');
    expect(TestBed.inject(LanguageService).language()).toBe('en');
  });

  it('prefers a saved supported language and persists explicit switches', () => {
    get.and.returnValue('en');
    const service = TestBed.inject(LanguageService);
    expect(service.language()).toBe('en');
    service.setLanguage('tr');
    expect(set).toHaveBeenCalledWith(LANGUAGE_STORAGE_KEY, 'tr');
    expect(document.documentElement.lang).toBe('tr');
    expect(service.locale()).toBe('tr-TR');
  });

  it('ignores unsupported saved values and works when storage is blocked', () => {
    get.and.returnValue('xx');
    expect(TestBed.inject(LanguageService).language()).toBe('tr');
    TestBed.resetTestingModule();
    get.and.throwError('storage blocked'); set.and.throwError('storage blocked');
    const service = TestBed.inject(LanguageService);
    expect(() => service.setLanguage('en')).not.toThrow();
    expect(service.language()).toBe('en');
  });

  it('updates existing template text without recreating its component', () => {
    const fixture = TestBed.createComponent(LanguageFixture);
    const instance = fixture.componentInstance;
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('Aktif Sinyaller');
    TestBed.inject(LanguageService).setLanguage('en'); fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('Active Signals');
    expect(fixture.componentInstance).toBe(instance);
    fixture.destroy();
  });

  it('interpolates complete messages and preserves unknown technical codes', () => {
    const service = TestBed.inject(LanguageService);
    expect(service.translate('Showing {start}–{end} of {total} signals', {start: 1, end: 10, total: 42})).toBe('42 sinyalden 1–10 arası gösteriliyor');
    expect(service.translate('RSI_NEW_CODE')).toBe('RSI_NEW_CODE');
    expect(service.translate('LONG')).toBe('LONG');
    expect(service.translate('Perfect Trend')).toBe('Kusursuz Trend');
  });

  it('switches navigation, guide content and browser title while preserving disclosures and route', async () => {
    TestBed.configureTestingModule({imports: [AppComponent], providers: [
      provideRouter([{path: 'guide', title: 'Kullanım Rehberi - TrendiePilot', component: GuideComponent}]),
      {provide: TitleStrategy, useClass: LocalizedTitleStrategy}
    ]});
    const fixture = TestBed.createComponent(AppComponent);
    const router = TestBed.inject(Router);
    await router.navigateByUrl('/guide'); fixture.detectChanges();
    const root: HTMLElement = fixture.nativeElement;
    (root.querySelector('.faq-question') as HTMLButtonElement).click(); fixture.detectChanges();
    (root.querySelector('button[lang="en"]') as HTMLButtonElement).click(); fixture.detectChanges();
    expect(root.querySelector('.faq-question')?.getAttribute('aria-expanded')).toBe('true');
    expect(root.querySelector('.guide-hero h1')?.textContent).toContain('Understand Markets and Signals');
    expect(root.querySelector('button[lang="en"]')?.getAttribute('aria-pressed')).toBe('true');
    expect(TestBed.inject(Title).getTitle()).toBe('User Guide - TrendiePilot');
    expect(router.url).toBe('/guide');
    (root.querySelector('button[lang="tr"]') as HTMLButtonElement).click(); fixture.detectChanges();
    expect(TestBed.inject(Title).getTitle()).toBe('Kullanım Rehberi - TrendiePilot');
    expect(root.querySelector('.guide-hero h1')?.textContent).toContain('Piyasaları ve Sinyalleri Tanıyın');
    fixture.destroy();
  });
});
