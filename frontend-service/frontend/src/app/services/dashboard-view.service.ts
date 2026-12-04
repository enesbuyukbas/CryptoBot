import { Injectable, OnDestroy } from '@angular/core';

/** Tab-scoped view preferences only: no prices, signals or personal data. */
@Injectable({ providedIn: 'root' })
export class DashboardViewService implements OnDestroy {
  private readonly key = 'trendiepilot.dashboard.view.v1';
  private views: Record<string, Record<string, unknown>> = {};
  private readers = new Map<string, () => Record<string, unknown>>();
  private scroll: number | null = null;
  private frame = 0;
  private readonly cancelRestore = () => { this.scroll = null; cancelAnimationFrame(this.frame); };
  private readonly save = () => {
    for (const [key, reader] of this.readers) this.views[key] = reader();
    try { sessionStorage.setItem(this.key, JSON.stringify({ views:this.views, scroll:window.scrollY })); } catch { /* Storage can be disabled. */ }
  };
  constructor() {
    try {
      const saved = JSON.parse(sessionStorage.getItem(this.key) ?? '{}');
      if (saved.views && typeof saved.views === 'object') this.views = saved.views;
      if (Number.isFinite(saved.scroll) && saved.scroll >= 0) this.scroll = saved.scroll;
    } catch { /* Ignore an invalid or unavailable saved view. */ }
    window.addEventListener('pagehide', this.save);
    window.addEventListener('pointerdown', this.cancelRestore, { passive:true });
    window.addEventListener('wheel', this.cancelRestore, { passive:true });
    window.addEventListener('keydown', this.cancelRestore);
  }
  read(key: string): Record<string, unknown> { return this.views[key] ?? {}; }
  register(key: string, reader: () => Record<string, unknown>): () => void {
    this.readers.set(key, reader);
    return () => { this.views[key] = reader(); this.readers.delete(key); };
  }
  restoreViewport(): void {
    if (this.scroll === null || this.frame) return;
    const target = this.scroll, deadline = performance.now() + 10000;
    const restore = () => {
      if (this.scroll === null) return;
      window.scrollTo({ top:target, behavior:'instant' });
      if (document.documentElement.scrollHeight - window.innerHeight >= target || performance.now() >= deadline) {
        this.scroll = null; this.frame = 0;
      } else this.frame = requestAnimationFrame(restore);
    };
    this.frame = requestAnimationFrame(restore);
  }
  ngOnDestroy(): void {
    cancelAnimationFrame(this.frame);
    window.removeEventListener('pagehide', this.save);
    window.removeEventListener('pointerdown', this.cancelRestore);
    window.removeEventListener('wheel', this.cancelRestore);
    window.removeEventListener('keydown', this.cancelRestore);
  }
}
