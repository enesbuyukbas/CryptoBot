import { InjectionToken } from '@angular/core';
import { environment } from '../environments/environment';

// Empty means same-origin /api (development uses proxy.conf.json).
export const API_BASE_URL = new InjectionToken<string>('API_BASE_URL', {
  providedIn: 'root', factory: () => environment.apiBaseUrl.replace(/\/+$/, '')
});
