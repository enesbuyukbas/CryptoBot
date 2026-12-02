using backend_service.Models;
using backend_service.Services.Providers;

namespace backend_service.Services;

/// <summary>Process-local single-flight cache. One cancelled caller cannot cancel other waiters.</summary>
public sealed class MetricCache(TimeProvider clock, ILogger<MetricCache> logger)
{
    private sealed class Entry
    {
        public readonly object Gate = new();
        public MetricCard? Value;
        public DateTimeOffset RetryAt;
        public Task<MetricCard>? Inflight;
    }
    private readonly Dictionary<string, Entry> entries = new() {
        ["fng"] = new(), ["marketCap"] = new(), ["altseason"] = new(), ["avgRsi"] = new()
    };

    public static TimeSpan Ttl(string key) => key == "marketCap" ? TimeSpan.FromMinutes(5) : TimeSpan.FromHours(1);
    public static TimeSpan MaxAge(string key) => TimeSpan.FromHours(key switch {
        "marketCap" => 1, "altseason" => 6, "fng" or "avgRsi" => 48,
        _ => throw new ArgumentException("Unknown metric.")
    });

    public async Task<MetricCard> GetAsync(string key, Func<CancellationToken, Task<MetricCard>> fetch, CancellationToken ct)
    {
        ct.ThrowIfCancellationRequested();
        var entry = entries[key];
        Task<MetricCard> task;
        lock (entry.Gate)
        {
            var now = clock.GetUtcNow();
            if (entry.Value is { } value && now < value.FreshUntil && now < value.ExpiresAt) return value;
            if (entry.Inflight is { IsCompleted: false }) task = entry.Inflight;
            else if (now < entry.RetryAt) return StaleOrThrow(entry, now);
            else task = entry.Inflight = RefreshAsync(entry, key, fetch);
        }
        return await task.WaitAsync(ct);
    }

    private async Task<MetricCard> RefreshAsync(Entry entry, string key, Func<CancellationToken, Task<MetricCard>> fetch)
    {
        await Task.Yield();
        try
        {
            using var deadline = new CancellationTokenSource(TimeSpan.FromSeconds(20), clock);
            var result = await fetch(deadline.Token).WaitAsync(deadline.Token);
            var now = clock.GetUtcNow();
            Validate(result, key, now);
            var expires = now + MaxAge(key);
            var fresh = now + Ttl(key);
            if (result.AsOf is { } observed)
            {
                expires = Min(expires, observed + MaxAge(key));
                // Daily observations remain current through the next publication window.
                var sourceFreshness = key is "fng" or "avgRsi" ? TimeSpan.FromHours(26) : Ttl(key);
                fresh = Min(fresh, observed + sourceFreshness);
            }
            result = result with {
                FetchedAt = now, FreshUntil = Min(fresh, expires), ExpiresAt = expires,
                Stale = now >= fresh
            };
            lock (entry.Gate)
            {
                entry.Value = result;
                entry.RetryAt = result.Stale ? now + TimeSpan.FromMinutes(1) : fresh;
            }
            return result;
        }
        catch (Exception ex)
        {
            logger.LogWarning(ex, "Metric refresh failed: {Metric}", key);
            lock (entry.Gate)
            {
                entry.RetryAt = clock.GetUtcNow() + TimeSpan.FromMinutes(1);
                if (ex is MetricRetryAfterException limited && limited.RetryAt > entry.RetryAt)
                    entry.RetryAt = limited.RetryAt;
                return StaleOrThrow(entry, clock.GetUtcNow());
            }
        }
    }

    private static MetricCard StaleOrThrow(Entry entry, DateTimeOffset now)
    {
        if (entry.Value is { } value && now < value.ExpiresAt) return value with { Stale = true };
        throw new MetricUnavailableException();
    }

    private static DateTimeOffset Min(DateTimeOffset a, DateTimeOffset b) => a < b ? a : b;

    private static void Validate(MetricCard value, string key, DateTimeOffset now)
    {
        var expected = key == "altseason" ? 50 : key == "avgRsi" ? 2 : 1;
        if (value.Key != key || value.SampleCount != expected || value.ExpectedCount != expected ||
            string.IsNullOrWhiteSpace(value.Source) || string.IsNullOrWhiteSpace(value.MethodologyVersion) ||
            string.IsNullOrWhiteSpace(value.Period) ||
            (key == "marketCap" ? value.Value <= 0 : value.Value < 0 || value.Value > 100) ||
            value.Change24h < -100 || value.AsOf > now ||
            (key is "fng" or "avgRsi") && value.AsOf is null ||
            value.AsOf is { } date && now - date >= MaxAge(key))
            throw new InvalidDataException("Invalid or expired metric.");
    }
}

public sealed class MetricUnavailableException : Exception
{
    public MetricUnavailableException() : base("Metric data is unavailable.") { }
}
