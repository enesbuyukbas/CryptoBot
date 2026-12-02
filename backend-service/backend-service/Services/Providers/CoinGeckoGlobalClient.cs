using backend_service.Models;
using System.Text.Json;

namespace backend_service.Services.Providers;

public sealed class CoinGeckoGlobalClient(HttpClient http, TimeProvider clock) : IGlobalMarketClient
{
    public async Task<MetricCard> GetGlobalMarketCapAsync(CancellationToken ct)
    {
        using var doc = await MetricJson.GetAsync(http, "global", clock, ct);
        var data = doc.RootElement.GetProperty("data");
        var value = MetricJson.Number(data.GetProperty("total_market_cap").GetProperty("usd"));
        decimal? change = data.TryGetProperty("market_cap_change_percentage_24h_usd", out var p) &&
            p.ValueKind != JsonValueKind.Null ? MetricJson.Number(p) : null;
        if (value <= 0 || change < -100) throw new InvalidDataException("Invalid market cap.");
        return new MetricCard {
            Key = "marketCap", Label = "Global Market Cap", Value = value, Unit = "USD", Change24h = change,
            Source = "CoinGecko", Period = "24h", MethodologyVersion = "coingecko-global-usd-v1",
            AsOf = MetricJson.Timestamp(data, "updated_at"), SampleCount = 1, ExpectedCount = 1
        };
    }
}
