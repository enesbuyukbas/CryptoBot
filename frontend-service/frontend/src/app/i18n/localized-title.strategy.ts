import { Injectable, effect, inject, signal } from '@angular/core';
import { Title } from '@angular/platform-browser';
import { RouterStateSnapshot, TitleStrategy } from '@angular/router';
import { LanguageService } from './language.service';

@Injectable()
export class LocalizedTitleStrategy extends TitleStrategy {
  private readonly title = inject(Title);
  private readonly language = inject(LanguageService);
  private readonly source = signal('Kripto Sinyalleri ve Teknik Analiz - TrendiePilot');
  constructor() {
    super();
    effect(() => this.title.setTitle(this.language.translate(this.source())));
  }
  override updateTitle(snapshot: RouterStateSnapshot): void {
    this.source.set(this.buildTitle(snapshot) ?? 'Kripto Sinyalleri ve Teknik Analiz - TrendiePilot');
    this.title.setTitle(this.language.translate(this.source()));
  }
}
