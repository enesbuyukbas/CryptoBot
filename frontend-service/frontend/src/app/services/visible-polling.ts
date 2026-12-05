import { Subscription } from 'rxjs';

// Resume once when overdue, never replay the intervals missed in a hidden tab.
export function visiblePolling(period: number, refresh: () => void): Subscription {
  let lastRun: number | undefined;
  let timer: ReturnType<typeof setInterval> | undefined;
  const poll = () => {
    if (document.hidden || (lastRun !== undefined && Date.now() - lastRun < period)) return;
    lastRun = Date.now();
    refresh();
  };
  const visibility = () => {
    if (timer !== undefined) clearInterval(timer);
    timer = undefined;
    if (!document.hidden) {
      poll();
      timer = setInterval(poll, period);
    }
  };
  document.addEventListener('visibilitychange', visibility);
  visibility();
  return new Subscription(() => {
    if (timer !== undefined) clearInterval(timer);
    document.removeEventListener('visibilitychange', visibility);
  });
}
