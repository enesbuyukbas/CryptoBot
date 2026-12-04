import { ApplicationConfig, provideZoneChangeDetection } from '@angular/core';
import { provideRouter, withInMemoryScrolling, TitleStrategy } from '@angular/router';
import { LocalizedTitleStrategy } from './i18n/localized-title.strategy';
import { provideHttpClient, withXhr } from '@angular/common/http';  // ✅ API çağrıları için eklendi

import { routes } from './app.routes';

export const appConfig: ApplicationConfig = {
  providers: [
    { provide: TitleStrategy, useClass: LocalizedTitleStrategy },
    provideZoneChangeDetection({ eventCoalescing: true }),
    provideRouter(routes, withInMemoryScrolling({ scrollPositionRestoration: 'enabled' })),
    provideHttpClient(withXhr())  // ✅ API çağrıları yapabilmek için eklendi
  ]
};
