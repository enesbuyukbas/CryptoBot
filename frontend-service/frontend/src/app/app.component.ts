import { Component, OnDestroy, ChangeDetectionStrategy } from '@angular/core';
import { NavigationEnd, Router, RouterOutlet, RouterLink, RouterLinkActive } from '@angular/router';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { filter } from 'rxjs';
import { FooterComponent } from './components/footer/footer.component';


@Component({
  selector: 'app-root', standalone: true,
  templateUrl: './app.component.html', styleUrls: ['./app.component.css'],
  changeDetection: ChangeDetectionStrategy.Eager,
  imports: [RouterOutlet, RouterLink, RouterLinkActive, FooterComponent]
})
export class AppComponent implements OnDestroy {
  title = 'Crypto Signal Dashboard';
  isNavOpen = false;
  private focusFrame?: number;

  constructor(public router: Router) {
    router.events.pipe(filter(e => e instanceof NavigationEnd), takeUntilDestroyed()).subscribe(() => {
      this.isNavOpen = false;
      if (this.focusFrame !== undefined) cancelAnimationFrame(this.focusFrame);
      this.focusFrame = requestAnimationFrame(() => document.getElementById('main-content')?.focus({ preventScroll: true }));
    });
  }

  ngOnDestroy() {
    if (this.focusFrame !== undefined) cancelAnimationFrame(this.focusFrame);
  }
}
