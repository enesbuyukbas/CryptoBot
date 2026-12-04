import { DashboardViewService } from './dashboard-view.service';

describe('Dashboard view persistence', () => {
  const key = 'trendiepilot.dashboard.view.v1';
  afterEach(() => sessionStorage.removeItem(key));
  it('restores market, filters and BIST view after a page reload without storing data', () => {
    const first = new DashboardViewService();
    first.register('crypto', () => ({selectedMarket:'usdt_perpetual',activeTab:'closed',selectedTimeframe:'4h',historyCurrentPage:3}));
    first.register('bist', () => ({todayView:true,search:'THYAO',favoritesOnly:true}));
    window.dispatchEvent(new Event('pagehide')); first.ngOnDestroy();
    const next = new DashboardViewService();
    expect(next.read('crypto')['selectedMarket']).toBe('usdt_perpetual');
    expect(next.read('crypto')['historyCurrentPage']).toBe(3);
    expect(next.read('bist')['todayView']).toBeTrue();
    expect(next.read('bist')['search']).toBe('THYAO');
    next.ngOnDestroy();
  });
  it('ignores corrupt storage', () => {
    sessionStorage.setItem(key,'invalid');
    const view = new DashboardViewService(); expect(view.read('crypto')).toEqual({}); view.ngOnDestroy();
  });
});
