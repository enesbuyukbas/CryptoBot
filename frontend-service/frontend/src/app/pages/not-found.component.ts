import { Component, ChangeDetectionStrategy } from '@angular/core';
import { RouterLink } from '@angular/router';
import { TranslatePipe } from '../i18n/translate.pipe';

@Component({
  standalone: true, imports: [RouterLink, TranslatePipe],
  changeDetection: ChangeDetectionStrategy.Eager,
  template: `<section class="container py-5"><h1>{{ 'Sayfa bulunamadı' | translate }}</h1><p>{{ 'Bu adres mevcut değil.' | translate }}</p><a routerLink="/">{{ 'Ana sayfaya dön' | translate }}</a></section>`
})
export class NotFoundComponent {}
