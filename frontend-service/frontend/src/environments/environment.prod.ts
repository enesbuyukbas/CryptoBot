export const environment = {
  production: true,
  bistAnalysisEnabled: true,
  apiBaseUrl: (window as Window & {
    __TRENDIEPILOT_CONFIG__?: { apiBaseUrl: string };
  }).__TRENDIEPILOT_CONFIG__?.apiBaseUrl ?? ''
};
