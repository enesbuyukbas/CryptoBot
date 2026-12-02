import { DOCUMENT } from '@angular/common';
import { Injectable, computed, inject, signal } from '@angular/core';
import { TRANSLATIONS } from './translations';

export type Language = 'tr' | 'en';
export const LANGUAGE_STORAGE_KEY = 'trendiepilot.language';

@Injectable({ providedIn: 'root' })
export class LanguageService {
  private readonly document = inject(DOCUMENT);
  private readonly selected = signal<Language>(this.initialLanguage());
  readonly language = this.selected.asReadonly();
  readonly locale = computed(() => this.language() === 'tr' ? 'tr-TR' : 'en-GB');

  constructor() { this.document.documentElement.lang = this.language(); }

  private initialLanguage(): Language {
    try {
      const saved = this.document.defaultView?.localStorage.getItem(LANGUAGE_STORAGE_KEY);
      if (saved === 'tr' || saved === 'en') return saved;
    } catch { /* Browsers may disable storage; language selection still works. */ }
    return this.document.defaultView?.navigator.language.toLowerCase().startsWith('tr') ? 'tr' : 'en';
  }

  setLanguage(language: Language): void {
    if (language !== 'tr' && language !== 'en') return;
    this.selected.set(language);
    this.document.documentElement.lang = language;
    try { this.document.defaultView?.localStorage.setItem(LANGUAGE_STORAGE_KEY, language); } catch { /* Optional persistence. */ }
  }

  translate(source: string | null | undefined, params: Record<string, string | number> = {}): string {
    if (!source) return '';
    const text = TRANSLATIONS[source]?.[this.language()] ?? source;
    return text.replace(/\{(\w+)\}/g, (match, key: string) => Object.hasOwn(params, key) ? String(params[key]) : match);
  }
}
