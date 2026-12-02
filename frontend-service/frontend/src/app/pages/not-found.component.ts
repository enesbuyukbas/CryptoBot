import { Component, ChangeDetectionStrategy } from '@angular/core';
import { RouterLink } from '@angular/router';

@Component({
  standalone: true, imports: [RouterLink],
  changeDetection: ChangeDetectionStrategy.Eager,
  template: '<section class="container py-5"><h1>Sayfa bulunamadı</h1><p>Bu adres mevcut değil.</p><a routerLink="/">Ana sayfaya dön</a></section>'
})
export class NotFoundComponent {}
