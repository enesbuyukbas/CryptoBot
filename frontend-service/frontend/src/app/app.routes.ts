import { Routes } from '@angular/router';

export const routes: Routes = [
  { path: 'home', redirectTo: '', pathMatch: 'full' },
  { path: '', pathMatch: 'full', title: 'Kripto Sinyalleri ve Teknik Analiz - TrendiePilot',
    loadComponent: () => import('./pages/home.component').then(m => m.HomeComponent) },
  { path: 'guide', title: 'Kullanım Rehberi - TrendiePilot',
    loadComponent: () => import('./pages/guide/guide.component').then(m => m.GuideComponent) },
  { path: 'contact', title: 'İletişim - TrendiePilot',
    loadComponent: () => import('./pages/contact/contact.component').then(m => m.ContactComponent) },
  { path: '**', title: 'Sayfa Bulunamadı - TrendiePilot',
    loadComponent: () => import('./pages/not-found.component').then(m => m.NotFoundComponent) }
];
