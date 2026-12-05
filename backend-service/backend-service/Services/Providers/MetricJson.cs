using System.Globalization;
using System.Net;
using System.Text.Json;

namespace backend_service.Services.Providers;

public static class MetricJson
{
    public static decimal Number(JsonElement element) =>
        element.ValueKind == JsonValueKind.Number && element.TryGetDecimal(out var n) ? n :
        element.ValueKind == JsonValueKind.String && decimal.TryParse(element.GetString(), NumberStyles.Float,
            CultureInfo.InvariantCulture, out n) ? n : throw new InvalidDataException("Invalid numeric metric value.");

    public static DateTimeOffset? Timestamp(JsonElement obj, string key)
    {
        if (!obj.TryGetProperty(key, out var value) || value.ValueKind == JsonValueKind.Null) return null;
        if (value.ValueKind == JsonValueKind.Number && value.TryGetInt64(out var seconds))
            return DateTimeOffset.FromUnixTimeSeconds(seconds);
        if (value.ValueKind == JsonValueKind.String && long.TryParse(value.GetString(), out seconds))
            return DateTimeOffset.FromUnixTimeSeconds(seconds);
        if (value.ValueKind == JsonValueKind.String && DateTimeOffset.TryParse(value.GetString(),
            CultureInfo.InvariantCulture, DateTimeStyles.AssumeUniversal, out var date)) return date;
        throw new InvalidDataException("Invalid observation timestamp.");
    }

    // The cache owns a total deadline including all requests and retry delays.
    public static async Task<JsonDocument> GetAsync(HttpClient http, string url, TimeProvider clock, CancellationToken ct)
    {
        for (var attempt = 0; ; attempt++)
        {
            using var response = await http.GetAsync(url, ct);
            if (response.StatusCode == HttpStatusCode.TooManyRequests)
            {
                var retry = response.Headers.RetryAfter?.Delta ??
                    (response.Headers.RetryAfter?.Date - clock.GetUtcNow()) ?? TimeSpan.Zero;
                // Shared hosting may exhaust anonymous provider quotas. Do not burst retries.
                throw new MetricRetryAfterException(clock.GetUtcNow() +
                    (retry > TimeSpan.FromMinutes(5) ? retry : TimeSpan.FromMinutes(5)));
            }
            if (attempt < 2 && (response.StatusCode == HttpStatusCode.TooManyRequests || (int)response.StatusCode >= 500))
            {
                var delay = response.Headers.RetryAfter?.Delta ??
                    (response.Headers.RetryAfter?.Date - clock.GetUtcNow()) ?? TimeSpan.FromSeconds(attempt + 1);
                // Do not retry earlier than the provider permits.
                if (delay > TimeSpan.FromSeconds(5)) throw new MetricRetryAfterException(clock.GetUtcNow() + delay);
                if (delay > TimeSpan.Zero) await Task.Delay(delay, clock, ct);
                continue;
            }
            response.EnsureSuccessStatusCode();
            await using var stream = await response.Content.ReadAsStreamAsync(ct);
            return await JsonDocument.ParseAsync(stream, cancellationToken: ct);
        }
    }
}

public sealed class MetricRetryAfterException(DateTimeOffset retryAt) : HttpRequestException("Provider requested a later retry.")
{
    public DateTimeOffset RetryAt { get; } = retryAt;
}
