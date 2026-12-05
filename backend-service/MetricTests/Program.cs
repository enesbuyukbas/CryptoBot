using System.Globalization;
using System.Net;
using System.Text.Json;
using backend_service.Models;
using backend_service.Services;
using backend_service.Services.Providers;
using backend_service.Controllers;
using Microsoft.AspNetCore.Mvc;
using Microsoft.Extensions.Logging.Abstractions;

var passed = 0;
async Task Test(string name, Func<Task> run) {
    try { await run(); Console.WriteLine("PASS " + name); passed++; }
    catch (Exception e) { Console.Error.WriteLine("FAIL " + name + ": " + e); Environment.ExitCode = 1; }
}
void Check(bool condition) { if (!condition) throw new Exception("Assertion failed"); }
async Task Reject(Func<Task> action) {
    try { await action(); } catch { return; }
    throw new Exception("Expected rejection");
}
var now = new DateTimeOffset(2026,12,2,12,0,0,TimeSpan.Zero);
Clock Clock() => new(now);
HttpClient Http(Func<HttpRequestMessage, CancellationToken, Task<HttpResponseMessage>> responder) =>
    new(new Handler(responder)) { BaseAddress = new Uri("https://offline.invalid/") };
HttpClient Json(object body) => Http((_, _) => Task.FromResult(new HttpResponseMessage(HttpStatusCode.OK) {
    Content = new StringContent(JsonSerializer.Serialize(body))
}));
MetricCard Card(string key = "marketCap", DateTimeOffset? asOf = null) => new() {
    Key = key, Label = key, Value = 50, Source = "fixture", MethodologyVersion = "test-v1", Period = "test",
    AsOf = asOf ?? now, SampleCount = key == "altseason" ? 50 : key == "avgRsi" ? 2 : 1,
    ExpectedCount = key == "altseason" ? 50 : key == "avgRsi" ? 2 : 1
};
MetricCache Cache(Clock clock) => new(clock, NullLogger<MetricCache>.Instance);
List<Dictionary<string,object?>> Coins() => Enumerable.Range(1,51).Select(i => new Dictionary<string,object?> {
    ["id"] = "coin-" + i, ["symbol"] = "usd", ["market_cap_rank"] = i, ["market_cap"] = 1000-i,
    ["price_change_percentage_30d_in_currency"] = i <= 25 ? 1 : 0, ["last_updated"] = now.ToString("O")
}).ToList();
List<object[]> Candles(Func<int,decimal>? price = null) {
    var midnight = new DateTimeOffset(now.UtcDateTime.Date,TimeSpan.Zero).ToUnixTimeMilliseconds();
    return Enumerable.Range(0,250).Select(i => {
        var open = midnight - (250-i)*86400000L;
        var close = price?.Invoke(i) ?? 100+i;
        return new object[] {open, close.ToString(CultureInfo.InvariantCulture), (close+1).ToString(CultureInfo.InvariantCulture),
            (close-1).ToString(CultureInfo.InvariantCulture), close.ToString(CultureInfo.InvariantCulture), "1", open+86400000-1};
    }).ToList();
}
await Test("30-day BTC basket, equal weights and tie not a win", async () => {
    using var http = Http((r,_) => {
        Check(r.RequestUri!.Query.Contains("price_change_percentage=30d") && r.RequestUri.Query.Contains("vs_currency=btc"));
        return Task.FromResult(new HttpResponseMessage(HttpStatusCode.OK) { Content=new StringContent(JsonSerializer.Serialize(Coins())) });
    });
    var result = await new CoingeckoAltseasonClient(http,Clock()).GetAltseasonAsync(default);
    Check(result.Value == 50 && result.SampleCount == 50 && result.AsOf == now);
});
foreach (var invalid in new object?[] { null, "NaN", -101 }) {
    await Test("basket rejects invalid return " + (invalid ?? "null"), async () => {
        var coins=Coins(); coins[0]["price_change_percentage_30d_in_currency"]=invalid;
        using var http=Json(coins); await Reject(async () => await new CoingeckoAltseasonClient(http,Clock()).GetAltseasonAsync(default));
    });
}
await Test("missing selected return cannot be replaced with 51st coin", async () => {
    var coins=Coins(); coins[0].Remove("price_change_percentage_30d_in_currency");
    using var http=Json(coins); await Reject(async () => await new CoingeckoAltseasonClient(http,Clock()).GetAltseasonAsync(default));
});
await Test("ID exclusions and insufficient coverage", async () => {
    var coins=Coins().Take(50).ToList(); coins[0]["id"]="tether";
    using var http=Json(coins); await Reject(async () => await new CoingeckoAltseasonClient(http,Clock()).GetAltseasonAsync(default));
});
await Test("duplicate IDs rejected", async () => {
    var coins=Coins(); coins[1]["id"]=coins[0]["id"];
    using var http=Json(coins); await Reject(async () => await new CoingeckoAltseasonClient(http,Clock()).GetAltseasonAsync(default));
});
await Test("unknown timestamp remains unknown", async () => {
    var coins=Coins(); coins[0].Remove("last_updated");
    using var http=Json(coins); Check((await new CoingeckoAltseasonClient(http,Clock()).GetAltseasonAsync(default)).AsOf == null);
});
await Test("unknown basket date cannot hide a stale constituent", async () => {
    var coins=Coins(); coins[0].Remove("last_updated"); coins[1]["last_updated"]=now.AddHours(-7).ToString("O");
    using var http=Json(coins); await Reject(async()=>await new CoingeckoAltseasonClient(http,Clock()).GetAltseasonAsync(default));
});
await Test("basket ranking is deterministic even when response order changes", async () => {
    var coins=Coins(); coins.Reverse();
    using var http=Json(coins); Check((await new CoingeckoAltseasonClient(http,Clock()).GetAltseasonAsync(default)).Value==50);
});
await Test("Wilder reference series (unrounded result)", () => {
    decimal[] prices=[44.34m,44.09m,44.15m,43.61m,44.33m,44.83m,45.10m,45.42m,45.84m,46.08m,45.89m,46.03m,45.61m,46.28m,46.28m,46m,46.03m,46.41m,46.22m,45.64m,46.21m];
    Check(Math.Abs(BinanceAverageRsiClient.ComputeRsi(prices)-62.8807183099624m)<0.0000001m);
    return Task.CompletedTask;
});
await Test("RSI flat, rising and falling series", () => {
    Check(BinanceAverageRsiClient.ComputeRsi(Enumerable.Repeat(100m,250).ToArray())==50);
    Check(BinanceAverageRsiClient.ComputeRsi(Enumerable.Range(1,250).Select(x=>(decimal)x).ToArray())==100);
    Check(BinanceAverageRsiClient.ComputeRsi(Enumerable.Range(1,250).Reverse().Select(x=>(decimal)x).ToArray())==0);
    return Task.CompletedTask;
});
await Test("two assets, UTC daily, exact 250 closes and equal weight", async () => {
    int count=0;
    using var http=Http((r,_) => {
        Check(r.RequestUri!.Query.Contains("interval=1d") && r.RequestUri.Query.Contains("limit=250") && r.RequestUri.Query.Contains("timeZone=0"));
        var candles=++count==1 ? Candles() : Candles(i=>500-i);
        return Task.FromResult(new HttpResponseMessage(HttpStatusCode.OK) {Content=new StringContent(JsonSerializer.Serialize(candles))});
    });
    var result=await new BinanceAverageRsiClient(http,Clock()).GetAverageRsiAsync(default);
    Check(count==2 && result.Value==50 && result.AsOf==new DateTimeOffset(2026,12,1,23,59,59,999,TimeSpan.Zero));
});
foreach(var defect in new[]{"gap","duplicate","order","short","bad-price","wrong-interval","old-end"}) {
    await Test("RSI rejects " + defect, async () => {
        var rows=Candles();
        switch(defect) {
            case "gap": rows.RemoveAt(100); break;
            case "duplicate": rows[100]=rows[99]; break;
            case "order": rows.Reverse(); break;
            case "short": rows.RemoveAt(0); break;
            case "bad-price": rows[0][4]="NaN"; break;
            case "wrong-interval": rows[0][6]=(long)rows[0][6]-1; break;
            case "old-end": rows.RemoveAt(249); break;
        }
        using var http=Json(rows); await Reject(async()=>await new BinanceAverageRsiClient(http,Clock()).GetAverageRsiAsync(default));
    });
}
await Test("incomplete current daily candle is ignored", async () => {
    var rows=Candles(); var open=new DateTimeOffset(now.UtcDateTime.Date,TimeSpan.Zero).ToUnixTimeMilliseconds();
    rows.Add(new object[]{open,"999","1000","998","999","1",open+86400000-1});
    using var http=Json(rows); Check((await new BinanceAverageRsiClient(http,Clock()).GetAverageRsiAsync(default)).Value==100);
});
await Test("RSI does not fall back to one asset", async () => {
    var calls=0;
    using var http=Http((_,_)=>Task.FromResult(new HttpResponseMessage(HttpStatusCode.OK) {
        Content=new StringContent(JsonSerializer.Serialize(++calls==1 ? Candles() : new List<object[]>()))}));
    await Reject(async()=>await new BinanceAverageRsiClient(http,Clock()).GetAverageRsiAsync(default));
});
await Test("FNG preserves source classification and timestamp under Turkish culture", async () => {
    var old=CultureInfo.CurrentCulture;
    try {
        CultureInfo.CurrentCulture=new CultureInfo("tr-TR");
        using var http=Json(new {data=new[]{new {value="45",value_classification="Neutral",timestamp=now.ToUnixTimeSeconds().ToString()}}});
        var result=await new AlternativeMeFngClient(http,Clock()).GetAsync(default);
        Check(result.Value==45 && result.Classification=="Neutral" && result.AsOf==now);
    } finally { CultureInfo.CurrentCulture=old; }
});
await Test("FNG rejects out of range", async () => {
    using var http=Json(new {data=new[]{new {value="101",value_classification="Greed",timestamp=now.ToUnixTimeSeconds().ToString()}}});
    await Reject(async()=>await new AlternativeMeFngClient(http,Clock()).GetAsync(default));
});
await Test("market cap nullable change and unknown observation time", async () => {
    using var http=Json(new {data=new {total_market_cap=new {usd=1000}}});
    var result=await new CoinGeckoGlobalClient(http,Clock()).GetGlobalMarketCapAsync(default);
    Check(result.Change24h==null && result.AsOf==null);
});
await Test("market cap rejects negative value", async () => {
    using var http=Json(new {data=new {total_market_cap=new {usd=-1}}});
    await Reject(async()=>await new CoinGeckoGlobalClient(http,Clock()).GetGlobalMarketCapAsync(default));
});
await Test("429 defers immediately even with zero Retry-After", async () => {
    var calls=0;
    using var http=Http((_,_)=> {
        calls++; var response=new HttpResponseMessage(HttpStatusCode.TooManyRequests);
        response.Headers.RetryAfter=new(TimeSpan.Zero); return Task.FromResult(response);
    });
    await Reject(async()=> {using var doc=await MetricJson.GetAsync(http,"fixture",Clock(),default);});
    Check(calls==1);
});
await Test("long Retry-After is not shortened", async () => {
    var calls=0;
    using var http=Http((_,_)=> {
        calls++; var response=new HttpResponseMessage(HttpStatusCode.TooManyRequests);
        response.Headers.RetryAfter=new(TimeSpan.FromSeconds(60)); return Task.FromResult(response);
    });
    await Reject(async()=> {using var doc=await MetricJson.GetAsync(http,"fixture",Clock(),default);}); Check(calls==1);
});
await Test("provider Retry-After survives subsequent callers",async()=> {
    var clock=Clock(); var cache=Cache(clock); int calls=0;
    Task<MetricCard> Fetch(CancellationToken _) {calls++;throw new MetricRetryAfterException(now.AddHours(1));}
    await Reject(async()=>await cache.GetAsync("marketCap",Fetch,default));
    clock.Advance(TimeSpan.FromMinutes(2));
    await Reject(async()=>await cache.GetAsync("marketCap",Fetch,default)); Check(calls==1);
    clock.Advance(TimeSpan.FromHours(1));
    await Reject(async()=>await cache.GetAsync("marketCap",Fetch,default)); Check(calls==2);
});
await Test("cache single-flight for 20 simultaneous callers", async () => {
    var cache=Cache(Clock()); var completion=new TaskCompletionSource<MetricCard>(); int calls=0;
    Task<MetricCard> Fetch(CancellationToken _) {Interlocked.Increment(ref calls); return completion.Task;}
    var requests=Enumerable.Range(0,20).Select(_=>cache.GetAsync("marketCap",Fetch,default)).ToArray();
    completion.SetResult(Card()); await Task.WhenAll(requests); Check(calls==1);
});
await Test("caller cancellation does not cancel shared refresh", async () => {
    var cache=Cache(Clock()); var completion=new TaskCompletionSource<MetricCard>(); using var cts=new CancellationTokenSource();
    var first=cache.GetAsync("marketCap",_=>completion.Task,cts.Token);
    var second=cache.GetAsync("marketCap",_=>throw new Exception("Duplicate request"),default);
    cts.Cancel(); await Reject(async()=>await first); completion.SetResult(Card());
    Check((await second).Value==50);
});
foreach(var key in new[]{"marketCap","altseason","fng","avgRsi"}) {
    await Test(key + " TTL, stale fallback, cooldown and hard expiry",async()=> {
        var clock=Clock(); var cache=Cache(clock); var calls=0;
        Task<MetricCard> Fetch(CancellationToken _) {calls++; return calls==1 ? Task.FromResult(Card(key)) : Task.FromException<MetricCard>(new HttpRequestException());}
        var initial=await cache.GetAsync(key,Fetch,default);
        clock.Advance(MetricCache.Ttl(key)-TimeSpan.FromSeconds(1));
        Check(!(await cache.GetAsync(key,Fetch,default)).Stale && calls==1);
        clock.Advance(TimeSpan.FromSeconds(1));
        var stale=await cache.GetAsync(key,Fetch,default); Check(stale.Stale && stale.FetchedAt==initial.FetchedAt && calls==2);
        await cache.GetAsync(key,Fetch,default); Check(calls==2);
        clock.Advance(MetricCache.MaxAge(key));
        await Reject(async()=>await cache.GetAsync(key,Fetch,default));
    });
}
await Test("source age cannot be reset by repeated fetch", async () => {
    var clock=Clock(); var cache=Cache(clock);
    var observed=now-TimeSpan.FromMinutes(59);
    var value=await cache.GetAsync("marketCap",_=>Task.FromResult(Card(asOf:observed)),default);
    Check(value.Stale && value.ExpiresAt==observed+TimeSpan.FromHours(1));
    clock.Advance(TimeSpan.FromMinutes(1));
    await Reject(async()=>await cache.GetAsync("marketCap",_=>Task.FromResult(Card(asOf:observed)),default));
});
await Test("invalid refresh never replaces last valid cached value", async () => {
    var clock=Clock(); var cache=Cache(clock); await cache.GetAsync("marketCap",_=>Task.FromResult(Card()),default);
    clock.Advance(TimeSpan.FromMinutes(5));
    var result=await cache.GetAsync("marketCap",_=>Task.FromResult(Card() with {Value=-1}),default);
    Check(result.Value==50 && result.Stale);
});
await Test("future source timestamp is rejected",async()=> {
    await Reject(async()=>await Cache(Clock()).GetAsync("marketCap",_=>Task.FromResult(Card(asOf:now.AddMinutes(1))),default));
});
await Test("provider deadline returns unavailable without waiting for hung provider",async()=> {
    var clock=Clock(); var cache=Cache(clock); var started=new TaskCompletionSource();
    var request=cache.GetAsync("marketCap",_=> {started.SetResult(); return new TaskCompletionSource<MetricCard>().Task;},default);
    await started.Task; clock.Advance(TimeSpan.FromSeconds(21));
    await Reject(async()=>await request.WaitAsync(TimeSpan.FromSeconds(2)));
    Check(request.IsCompleted);
});
await Test("all controller failures use 503 without internal details",async()=> {
    var providers=new FailedProviders();
    var controller=new MetricsController(providers,providers,providers,providers,Cache(Clock()));
    foreach(var result in new[]{await controller.GetFng(default),await controller.GetMarketCap(default),
        await controller.GetAltseason(default),await controller.GetAverageRsi(default)}) {
        Check(result.Result is ObjectResult {StatusCode:503});
        Check(!JsonSerializer.Serialize(((ObjectResult)result.Result!).Value).Contains("sensitive"));
    }
});
await Test("429 without retry header is cached for five minutes", async () => {
    var clock = Clock(); var cache = Cache(clock); int calls = 0;
    using var http = Http((_,_)=> { calls++; return Task.FromResult(new HttpResponseMessage(HttpStatusCode.TooManyRequests)); });
    async Task<MetricCard> Fetch(CancellationToken ct) { using var doc = await MetricJson.GetAsync(http,"global",clock,ct); return Card(); }
    await Reject(async()=>await cache.GetAsync("marketCap",Fetch,default));
    clock.Advance(TimeSpan.FromMinutes(4));
    await Reject(async()=>await cache.GetAsync("marketCap",Fetch,default)); Check(calls==1);
    clock.Advance(TimeSpan.FromMinutes(1));
    await Reject(async()=>await cache.GetAsync("marketCap",Fetch,default)); Check(calls==2);
});
foreach (var useDate in new[] { false, true }) {
    await Test("418 honors ban duration and retains valid cached data; date=" + useDate, async () => {
        var clock=Clock(); var cache=Cache(clock); var calls=0;
        var original=await cache.GetAsync("avgRsi",_=>Task.FromResult(Card("avgRsi")),default);
        clock.Advance(TimeSpan.FromHours(1));
        var retryAt=clock.GetUtcNow().AddHours(2);
        using var http=Http((_,_)=> {
            calls++; var response=new HttpResponseMessage((HttpStatusCode)418);
            response.Headers.RetryAfter=useDate ? new(retryAt) : new(TimeSpan.FromHours(2));
            return Task.FromResult(response);
        });
        async Task<MetricCard> Fetch(CancellationToken ct) {
            using var doc=await MetricJson.GetAsync(http,"klines",clock,ct); return Card("avgRsi");
        }
        var stale=await cache.GetAsync("avgRsi",Fetch,default);
        Check(stale.Stale && stale.Value==original.Value && stale.ExpiresAt==original.ExpiresAt && calls==1);
        clock.Advance(TimeSpan.FromMinutes(119));
        await cache.GetAsync("avgRsi",Fetch,default); Check(calls==1);
        clock.Advance(TimeSpan.FromMinutes(1));
        await cache.GetAsync("avgRsi",Fetch,default); Check(calls==2);
    });
}
await Test("418 without Retry-After backs off instead of retrying", async () => {
    var clock=Clock(); int calls=0;
    using var http=Http((_,_)=> {calls++;return Task.FromResult(new HttpResponseMessage((HttpStatusCode)418));});
    try { using var doc=await MetricJson.GetAsync(http,"klines",clock,default); throw new Exception("Expected ban"); }
    catch(MetricRetryAfterException ex) {Check(ex.RetryAt==now.AddMinutes(5));}
    Check(calls==1);
});
if(args.Contains("--live-rsi")) await Test("official public market-data RSI without account or database",async()=> {
    using var http=new HttpClient { BaseAddress=new Uri("https://data-api.binance.vision/"), Timeout=TimeSpan.FromSeconds(15) };
    var value=await new BinanceAverageRsiClient(http,TimeProvider.System).GetAverageRsiAsync(default);
    Check(value.Value>=0 && value.Value<=100 && value.SampleCount==2);
    Console.WriteLine($"Public RSI: {value.Value}; closed UTC candle: {value.AsOf:O}");
});
await Test("BIST index identity, session change, cache and partial failures", BistIndexChecks.Run);
if (args.Contains("--live-gold")) await Test("real public spot-gold providers parse without database access", async () => {
    using var http=new HttpClient { Timeout=TimeSpan.FromSeconds(15) };
    foreach(var url in new[]{"https://api.gold-api.com/price/XAU","https://xaus.com/api/v1/spot?currency=USD&unit=oz"}) {
        using var doc=JsonDocument.Parse(await http.GetStringAsync(url));
        var quote=url.Contains("gold-api") ? BistMarketOverview.ParseGold(doc.RootElement,DateTimeOffset.UtcNow)
            : BistMarketOverview.ParseGoldFallback(doc.RootElement,DateTimeOffset.UtcNow);
        Check(quote.Value > 0 && quote.AsOf is not null && quote.Symbol=="XAUUSD");
        Console.WriteLine($"Spot source {new Uri(url).Host}: value={quote.Value}, asOf={quote.AsOf:O}");
    }
});
Console.WriteLine($"Total: {passed} passed. Exit code: {Environment.ExitCode}");

sealed class Handler(Func<HttpRequestMessage,CancellationToken,Task<HttpResponseMessage>> respond) : HttpMessageHandler {
    protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage request,CancellationToken ct)=>respond(request,ct);
}
sealed class FailedProviders : IFngClient,IGlobalMarketClient,IAltseasonClient,IAverageRsiClient {
    public Task<MetricCard> GetAsync(CancellationToken ct)=>Task.FromException<MetricCard>(new Exception("sensitive provider failure"));
    public Task<MetricCard> GetGlobalMarketCapAsync(CancellationToken ct)=>GetAsync(ct);
    public Task<MetricCard> GetAltseasonAsync(CancellationToken ct)=>GetAsync(ct);
    public Task<MetricCard> GetAverageRsiAsync(CancellationToken ct)=>GetAsync(ct);
}
sealed class Clock(DateTimeOffset initial) : TimeProvider {
    private DateTimeOffset now=initial;
    private readonly List<Timer> timers=[];
    public override DateTimeOffset GetUtcNow()=>now;
    public override ITimer CreateTimer(TimerCallback callback,object? state,TimeSpan dueTime,TimeSpan period) {
        var timer=new Timer(this,callback,state,dueTime,period); timers.Add(timer); return timer;
    }
    public void Advance(TimeSpan delta) {
        now+=delta;
        foreach(var timer in timers.ToArray()) timer.Fire(now);
    }
    private sealed class Timer(Clock clock,TimerCallback callback,object? state,TimeSpan due,TimeSpan period) : ITimer {
        private DateTimeOffset at=clock.GetUtcNow()+due;
        private bool disposed;
        public bool Change(TimeSpan dueTime,TimeSpan interval) {at=clock.GetUtcNow()+dueTime; period=interval;return true;}
        public void Fire(DateTimeOffset now) {if(!disposed && now>=at) {disposed=period==Timeout.InfiniteTimeSpan; at=now+period;callback(state);}}
        public void Dispose()=>disposed=true;
        public ValueTask DisposeAsync(){Dispose();return ValueTask.CompletedTask;}
    }
}
