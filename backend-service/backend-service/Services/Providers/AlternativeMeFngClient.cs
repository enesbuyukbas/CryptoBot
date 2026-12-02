using backend_service.Models;

namespace backend_service.Services.Providers;

public sealed class AlternativeMeFngClient(HttpClient http, TimeProvider clock) : IFngClient
{
    public async Task<MetricCard> GetAsync(CancellationToken ct)
    {
        using var doc = await MetricJson.GetAsync(http, "fng/", clock, ct);
        var data = doc.RootElement.GetProperty("data")[0];
        var value = MetricJson.Number(data.GetProperty("value"));
        var classification = data.GetProperty("value_classification").GetString();
        if (value < 0 || value > 100 || value != decimal.Truncate(value) ||
            classification is not ("Extreme Fear" or "Fear" or "Neutral" or "Greed" or "Extreme Greed"))
            throw new InvalidDataException("Invalid sentiment data.");
        return new MetricCard {
            Key = "fng", Label = "Bitcoin Fear & Greed", Value = value,
            Classification = classification, Source = "Alternative.me", Period = "daily",
            MethodologyVersion = "alternative-me-published-v1",
            AsOf = MetricJson.Timestamp(data, "timestamp") ?? throw new InvalidDataException("Missing observation time."),
            SampleCount = 1, ExpectedCount = 1
        };
    }
}
