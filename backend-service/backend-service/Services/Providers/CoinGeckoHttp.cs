namespace backend_service.Services.Providers;

public static class CoinGeckoHttp
{
    public static void Configure(HttpClient client)
    {
        client.BaseAddress = new Uri("https://api.coingecko.com/api/v3/");
        client.Timeout = TimeSpan.FromSeconds(15);
        client.DefaultRequestHeaders.UserAgent.ParseAdd("TrendiePilot/1.0");
    }
}
