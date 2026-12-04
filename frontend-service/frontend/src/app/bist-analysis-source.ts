import { InjectionToken } from '@angular/core';
import { environment } from '../environments/environment';

// Development retains its explicit file preview. This does not enable BIST UI
// or database reads in production; those have their own activation gates.
export const BIST_ANALYSIS_SOURCE = new InjectionToken<'preview' | 'database'>('BIST_ANALYSIS_SOURCE', {
  providedIn: 'root', factory: () => environment.production ? 'database' : 'preview'
});
