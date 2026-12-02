import { Routes } from '@angular/router';

export const routes: Routes = [
  { path: 'home', redirectTo: '', pathMatch: 'full' },
  { path: '', pathMatch: 'full', title: 'TrendiePilot — Sinyaller',
    loadComponent: () => import('./pages/home.component').then(m => m.HomeComponent) },
  { path: 'guide', title: 'Rehber — TrendiePilot',
    loadComponent: () => import('./pages/guide/guide.component').then(m => m.GuideComponent) },
  { path: 'contact', title: 'İletişim — TrendiePilot',
    loadComponent: () => import('./pages/contact/contact.component').then(m => m.ContactComponent) },
  { path: '**', title: 'Sayfa bulunamadı — TrendiePilot',
    loadComponent: () => import('./pages/not-found.component').then(m => m.NotFoundComponent) }
];
