import { fakeAsync, tick } from '@angular/core/testing';
import { visiblePolling } from './visible-polling';

describe('visible polling', () => {
  it('pauses hidden tabs, resumes overdue work once and removes listeners on destroy', fakeAsync(() => {
    let hidden = true;
    spyOnProperty(document, 'hidden', 'get').and.callFake(() => hidden);
    const refresh = jasmine.createSpy('refresh');
    const subscription = visiblePolling(30000, refresh);
    tick(120000); expect(refresh).not.toHaveBeenCalled();
    hidden = false; document.dispatchEvent(new Event('visibilitychange'));
    expect(refresh).toHaveBeenCalledTimes(1);
    tick(1000); hidden = true; document.dispatchEvent(new Event('visibilitychange'));
    hidden = false; document.dispatchEvent(new Event('visibilitychange'));
    expect(refresh).toHaveBeenCalledTimes(1);
    hidden = true; document.dispatchEvent(new Event('visibilitychange'));
    tick(300000); expect(refresh).toHaveBeenCalledTimes(1);
    hidden = false; document.dispatchEvent(new Event('visibilitychange'));
    expect(refresh).toHaveBeenCalledTimes(2);
    tick(30000); expect(refresh).toHaveBeenCalledTimes(3);
    subscription.unsubscribe();
    document.dispatchEvent(new Event('visibilitychange')); tick(90000);
    expect(refresh).toHaveBeenCalledTimes(3);
  }));
});
