import { InjectionToken } from '@angular/core';

// Both development and production read stored analysis. Tests and explicit
// offline tools can still opt into the preview provider.
export const BIST_ANALYSIS_SOURCE = new InjectionToken<'preview' | 'database'>('BIST_ANALYSIS_SOURCE', {
  providedIn: 'root', factory: () => 'database'
});
