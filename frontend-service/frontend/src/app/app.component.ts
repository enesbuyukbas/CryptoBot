import { TranslatePipe } from './i18n/translate.pipe';
import { Component, OnDestroy, ChangeDetectionStrategy, inject } from '@angular/core';
import { LanguageService } from './i18n/language.service';
import { NavigationEnd, Router, RouterOutlet, RouterLink, RouterLinkActive } from '@angular/router';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { filter } from 'rxjs';
import { FooterComponent } from './components/footer/footer.component';


@Component({
  selector: 'app-root', standalone: true,
  templateUrl: './app.component.html', styleUrls: ['./app.component.css'],
  changeDetection: ChangeDetectionStrategy.Eager,
  imports: [TranslatePipe, RouterOutlet, RouterLink, RouterLinkActive, FooterComponent]
})
export class AppComponent implements OnDestroy {
  readonly language = inject(LanguageService);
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
