using System.Text.Json;

namespace backend_service.Services;

public sealed record BistMarketQuote(string Symbol, decimal? Value, decimal? ChangePercent,
    DateTimeOffset? AsOf, decimal[] Series);

/// <summary>Three fixed public market feeds; process-local cache, no Mongo writes.</summary>
public sealed class BistMarketOverview(IHttpClientFactory clients, TimeProvider clock,
    ILogger<BistMarketOverview> logger)
{
    public static readonly string[] Symbols = ["XU100.IS", "XAUUSD", "USDTRY=X"];
    private readonly object gate = new();
    private Task<BistMarketQuote[]>? inflight;
    private BistMarketQuote[]? cached;
    private DateTimeOffset nextFetch;
    private readonly Dictionary<string, (BistMarketQuote Quote, DateTimeOffset Fetched)> lastGood = [];
    private static readonly TimeZoneInfo Istanbul = TimeZoneInfo.FindSystemTimeZoneById("Europe/Istanbul");

    public Task<BistMarketQuote[]> GetAsync(CancellationToken ct)
    {
        Task<BistMarketQuote[]> task;
        lock (gate)
        {
            if (cached is not null && clock.GetUtcNow() < nextFetch) return Task.FromResult(cached);
            task = inflight is { IsCompleted: false } ? inflight : inflight = RefreshAsync();
        }
        return task.WaitAsync(ct);
    }

    private async Task<BistMarketQuote[]> RefreshAsync()
    {
        await Task.Yield();
        using var deadline = new CancellationTokenSource(TimeSpan.FromSeconds(15));
        var results = await Task.WhenAll(Symbols.Select(async symbol =>
        {
            try
            {
                var quote = symbol == "XAUUSD"
                    ? await FetchGoldAsync(deadline.Token)
                    : await FetchAsync("BistIndices", $"v8/finance/chart/{symbol}?interval=1d&range=5d",
                        root => Parse(symbol, root, clock.GetUtcNow()), deadline.Token);
                lock (gate) lastGood[symbol] = (quote, clock.GetUtcNow());
                return quote;
            }
            catch (Exception ex)
            {
                logger.LogWarning("BIST index unavailable: {Symbol}, {ErrorType}", symbol, ex.GetType().Name);
                lock (gate)
                    if (lastGood.TryGetValue(symbol, out var old) &&
                        clock.GetUtcNow() - old.Fetched < TimeSpan.FromHours(24)) return old.Quote;
                return new BistMarketQuote(symbol, null, null, null, []);
            }
        }));
        lock (gate)
        {
            cached = results;
            nextFetch = clock.GetUtcNow() + TimeSpan.FromMinutes(5);
        }
        return results;
    }

    private async Task<BistMarketQuote> FetchAsync(string client, string path,
        Func<JsonElement, BistMarketQuote> parse, CancellationToken ct)
    {
        using var response = await clients.CreateClient(client).GetAsync(path, ct);
        response.EnsureSuccessStatusCode();
        using var json = JsonDocument.Parse(await response.Content.ReadAsStringAsync(ct));
        return parse(json.RootElement);
    }

    private async Task<BistMarketQuote> FetchGoldAsync(CancellationToken ct)
    {
        try
        {
            return await FetchAsync("GoldSpot", "price/XAU", root => ParseGold(root, clock.GetUtcNow()), ct);
        }
        catch (Exception ex) when (!ct.IsCancellationRequested &&
            ex is HttpRequestException or OperationCanceledException or JsonException or InvalidDataException or KeyNotFoundException or InvalidOperationException)
        {
            logger.LogWarning("Gold primary unavailable: {ErrorType}; trying spot fallback", ex.GetType().Name);
            return await FetchAsync("GoldSpotFallback", "api/v1/spot?currency=USD&unit=oz",
                root => ParseGoldFallback(root, clock.GetUtcNow()), ct);
        }
    }

    public static BistMarketQuote ParseGoldFallback(JsonElement root, DateTimeOffset now)
    {
        var xau = root.GetProperty("xau");
        var state = root.GetProperty("data_state");
        if (xau.GetProperty("currency").GetString() != "USD" ||
            xau.GetProperty("unit").GetString() != "troy_oz" ||
            state.GetProperty("status").GetString() is not ("fresh" or "stale"))
            throw new InvalidDataException("Gold spot identity or availability mismatch");
        // Use the observation time, never the response generation time or tokenized-gold price.
        var asOf = state.GetProperty("as_of").GetDateTimeOffset();
        var price = root.GetProperty("spot_usd_oz").GetDecimal();
        if (price <= 0 || asOf > now.AddMinutes(1) || now - asOf > TimeSpan.FromDays(4))
            throw new InvalidDataException("Invalid gold spot fallback");
        return new("XAUUSD", price, null, asOf, []);
    }

    public static BistMarketQuote ParseGold(JsonElement root, DateTimeOffset now)
    {
        if (root.GetProperty("symbol").GetString() != "XAU" || root.GetProperty("currency").GetString() != "USD")
            throw new InvalidDataException("Gold spot identity mismatch");
        var price = root.GetProperty("price").GetDecimal();
        var asOf = root.GetProperty("updatedAt").GetDateTimeOffset();
        if (price <= 0 || asOf > now.AddMinutes(1) || now - asOf > TimeSpan.FromDays(4))
            throw new InvalidDataException("Invalid gold spot price");
        // The free current-price endpoint has no previous close. Never substitute futures or invent a return.
        return new("XAUUSD", price, null, asOf, []);
    }

    public static BistMarketQuote Parse(string symbol, JsonElement root, DateTimeOffset now)
    {
        if (symbol is not ("XU100.IS" or "USDTRY=X")) throw new InvalidDataException("Unknown index");
        var result = root.GetProperty("chart").GetProperty("result")[0];
        var meta = result.GetProperty("meta");
        if (meta.GetProperty("symbol").GetString() != symbol || meta.GetProperty("currency").GetString() != "TRY")
            throw new InvalidDataException("Index identity mismatch");
        var price = meta.GetProperty("regularMarketPrice").GetDecimal();
        var asOf = DateTimeOffset.FromUnixTimeSeconds(meta.GetProperty("regularMarketTime").GetInt64());
        if (price <= 0 || asOf > now.AddMinutes(1) || now - asOf > TimeSpan.FromDays(10))
            throw new InvalidDataException("Invalid index quote");
        var dates = result.GetProperty("timestamp").EnumerateArray().ToArray();
        var closes = result.GetProperty("indicators").GetProperty("quote")[0].GetProperty("close").EnumerateArray().ToArray();
        if (dates.Length != closes.Length) throw new InvalidDataException("Misaligned index history");
        var zone = symbol == "XU100.IS" ? Istanbul : TimeZoneInfo.Utc;
        var session = TimeZoneInfo.ConvertTime(asOf, zone).Date;
        var history = new SortedDictionary<DateTime, decimal>();
        for (var i = 0; i < dates.Length; i++)
        {
            var date = TimeZoneInfo.ConvertTime(DateTimeOffset.FromUnixTimeSeconds(dates[i].GetInt64()), zone).Date;
            if (date <= session && closes[i].ValueKind == JsonValueKind.Number && closes[i].TryGetDecimal(out var close) && close > 0)
                history[date] = close;
        }
        // chartPreviousClose is the start of the requested range, not yesterday's close.
        var previous = history.LastOrDefault(x => x.Key < session).Value;
        history[session] = price;
        return new(symbol, price, previous > 0 ? (price / previous - 1) * 100 : null,
            asOf, history.Values.TakeLast(5).ToArray());
    }
}
