using System.Net;
using System.Text.Json;
using backend_service.Services;
using Microsoft.Extensions.Logging.Abstractions;

static class BistIndexChecks
{
    static readonly DateTimeOffset Now = DateTimeOffset.Parse("2026-12-04T12:00:00Z");
    static object Payload(string symbol, decimal price = 121) => new { chart = new { result = new[] { new {
        meta = new { symbol, currency = "TRY", regularMarketPrice = price,
            regularMarketTime = Now.AddMinutes(-15).ToUnixTimeSeconds(), chartPreviousClose = 100 },
        timestamp = new[] { Now.AddDays(-2).ToUnixTimeSeconds(), Now.AddDays(-1).ToUnixTimeSeconds(), Now.ToUnixTimeSeconds() },
        indicators = new { quote = new[] { new { close = new decimal?[] {100,110,121} } } }
    } } } };
    static void Check(bool ok) { if (!ok) throw new Exception("BIST index assertion failed"); }
    public static async Task Run()
    {
        using var json = JsonDocument.Parse(JsonSerializer.Serialize(Payload("XU100.IS")));
        var quote = BistMarketOverview.Parse("XU100.IS",json.RootElement,Now);
        Check(quote.ChangePercent == 10 && quote.Series.SequenceEqual(new decimal[]{100,110,121}));
        // A weekend retains Friday's session change, not a comparison against Friday itself.
        Check(BistMarketOverview.Parse("XU100.IS",json.RootElement,Now.AddDays(2)).ChangePercent == 10);
        foreach (var symbol in new[]{"USDTRY=X","BTCUSDT"}) {
            try { BistMarketOverview.Parse(symbol,json.RootElement,Now); throw new Exception("Accepted wrong identity"); }
            catch(InvalidDataException) { }
        }
        using var invalid = JsonDocument.Parse(JsonSerializer.Serialize(Payload("XU100.IS",-1)));
        try { BistMarketOverview.Parse("XU100.IS",invalid.RootElement,Now); throw new Exception("Accepted negative quote"); }
        catch(InvalidDataException) { }
        using var gold = JsonDocument.Parse(JsonSerializer.Serialize(new {symbol="XAU", currency="USD", price=3600, updatedAt=Now}));
        var spot = BistMarketOverview.ParseGold(gold.RootElement,Now);
        Check(spot.Value == 3600 && spot.ChangePercent is null && spot.Series.Length == 0);
        var calls = 0;
        var failed = false;
        var clock = new Clock(Now);
        using var http = new HttpClient(new Handler((request,ct) => {
            Interlocked.Increment(ref calls);
            var symbol = request.RequestUri!.AbsolutePath.Split('/').Last();
            Check(request.RequestUri.Host == "query1.finance.yahoo.com");
            Check(symbol == "XAU" || request.RequestUri.Query == "?interval=1d&range=5d");
            return Task.FromResult(failed || symbol=="XAU" ? new HttpResponseMessage(HttpStatusCode.ServiceUnavailable) :
                new HttpResponseMessage(HttpStatusCode.OK) {Content = new StringContent(JsonSerializer.Serialize(Payload(symbol)))});
        })) {BaseAddress = new Uri("https://query1.finance.yahoo.com/")};
        var service = new BistMarketOverview(new Factory(http),clock,NullLogger<BistMarketOverview>.Instance);
        var both = await Task.WhenAll(service.GetAsync(default),service.GetAsync(default));
        Check(calls == 3 && both[0][0].Value == 121 && both[0][1].Value is null);
        await service.GetAsync(default); Check(calls == 3);
        failed = true; clock.Advance(TimeSpan.FromMinutes(5));
        var fallback = await service.GetAsync(default);
        Check(calls == 6 && fallback[0].AsOf == quote.AsOf && fallback[0].Value == 121);
        clock.Advance(TimeSpan.FromHours(25));
        Check((await service.GetAsync(default)).All(x=>x.Value is null));
    }
    sealed class Factory(HttpClient http) : IHttpClientFactory { public HttpClient CreateClient(string name) => http; }
}
