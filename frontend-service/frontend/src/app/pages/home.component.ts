import { Component } from '@angular/core';
import { HeroComponent } from '../components/hero/hero.component';
import { SignalTableComponent } from '../components/signal-table/signal-table.component';

@Component({
  standalone: true,
  imports: [HeroComponent, SignalTableComponent],
  template: '<app-hero></app-hero><app-signal-table lang="en"></app-signal-table>'
})
export class HomeComponent {}
