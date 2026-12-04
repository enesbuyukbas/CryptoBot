using System.ComponentModel.DataAnnotations;
using System.Collections.Concurrent;
using System.Diagnostics;
using System.Net;
using System.Net.Http.Json;
using System.Text.Json;
using backend_service.Controllers;
using backend_service.Models;
using backend_service.Services;
using Microsoft.AspNetCore.Builder;
using Microsoft.AspNetCore.Hosting;
using Microsoft.AspNetCore.Hosting.Server;
using Microsoft.AspNetCore.Hosting.Server.Features;
using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.Configuration;
using Microsoft.Extensions.Logging;
using MongoDB.Bson;
using MongoDB.Driver;
using MongoDB.Driver.Core.Events;

// No settings files, environment URI, credentials or production fallback.
if (args.Length != 2) throw new InvalidOperationException("Explicit isolated URI and run ID required.");
var url = new MongoUrl(args[0]);
if (!args[0].StartsWith("mongodb://127.0.0.1:", StringComparison.Ordinal) ||
    url.Servers.Count() != 1 || url.Server.Host != "127.0.0.1" || url.Username is not null ||
    url.DatabaseName != "cryptobot_test_a10_" + args[1] ||
    !System.Text.RegularExpressions.Regex.IsMatch(args[1], "^[a-f0-9]{12}$") || url.DirectConnection != true)
    throw new InvalidOperationException("Only the disposable A10 loopback database is allowed.");
var commands = new ConcurrentQueue<(string CommandName, BsonDocument Command)>();
var failures = new ConcurrentQueue<CommandFailedEvent>();
var settings = MongoClientSettings.FromUrl(url);
settings.ServerSelectionTimeout = TimeSpan.FromSeconds(3);
settings.ClusterConfigurator = c => {
    c.Subscribe<CommandStartedEvent>(e => commands.Enqueue((e.CommandName, e.Command.DeepClone().AsBsonDocument)));
    c.Subscribe<CommandFailedEvent>(failures.Enqueue);
};
var client = new MongoClient(settings);
var db = client.GetDatabase(url.DatabaseName);
var guard = await db.GetCollection<BsonDocument>("__test_guard").Find(new BsonDocument("_id","a10")).SingleOrDefaultAsync();
if (guard is null || guard["runId"] != args[1]) throw new InvalidOperationException("Missing test ownership guard.");
var collection = db.GetCollection<Signal>("signals");
var now = new DateTime(2026,12,2,12,0,0,DateTimeKind.Utc);
var service = new SignalService(collection, new FixedClock(new DateTimeOffset(now)));
var passed = 0;
await Test("v1 queries isolate markets, totals, top and history", async () => {
    var contracts = db.GetCollection<BsonDocument>("signal_v1");
    var fixture = JsonDocument.Parse(await File.ReadAllTextAsync("contracts/fixtures/signals.json"));
    var spot = BsonDocument.Parse(fixture.RootElement.GetProperty("open").GetRawText());
    spot["validUntil"] = "2026-12-03T12:00:00.000Z";
    var future = spot.DeepClone().AsBsonDocument;
    future["market"] = "usdt_perpetual";
    future["entry"]["source"] = "binance_usdt_perpetual_ticker";
    var reader = new ContractSignalService(db, new FixedClock(new DateTimeOffset(now)), true);
    await contracts.InsertManyAsync(new[] {
        new BsonDocument { {"_id", ObjectId.GenerateNewId()}, {"contract", spot} },
        new BsonDocument { {"_id", ObjectId.GenerateNewId()}, {"contract", future} }
    });
    foreach (var top in new[] {false, true}) {
        foreach (var market in new[] {"spot", "usdt_perpetual"}) {
            var query = new SignalQuery {Timeframe=spot["timeframe"].AsString, Status="open"};
            if (market != "spot") query.Market = market;
            var result = await reader.Query(query, top: top);
            Check(result.TotalCount == 1 && result.Items.Count == 1);
            Check(result.Items[0].Contract!.Value.GetProperty("market").GetString() == market);
        }
    }
    await contracts.UpdateManyAsync(new BsonDocument(), new BsonDocument("$set", new BsonDocument {
        {"contract.status", "sl_hit"}, {"contract.endedAt", "2026-12-02T11:00:00.000Z"} }));
    foreach (var market in new[] {"spot", "usdt_perpetual"}) {
        var result = await reader.Query(new() {Market=market, Timeframe=spot["timeframe"].AsString, Status="closed"});
        Check(result.TotalCount == 1 && result.Items[0].Contract!.Value.GetProperty("market").GetString() == market);
    }
    await Reject<ValidationException>(() => reader.Query(new() {Market="unknown"}));
    await Reject<ValidationException>(() => service.GetFilteredSignalsAsync(new() {Market="usdt_perpetual"}));
});
await Test("confirmed expiry is absent from history totals and pages while overdue open signals remain", async () => {
    var contracts=db.GetCollection<BsonDocument>("signal_v1");
    var original=await contracts.Find(new BsonDocument()).ToListAsync();
    await contracts.DeleteManyAsync(new BsonDocument());
    var fixture=JsonDocument.Parse(await File.ReadAllTextAsync("contracts/fixtures/signals.json"));
    var reader=new ContractSignalService(db,new FixedClock(new DateTimeOffset(now)),true);
    foreach(var market in new[]{"spot","usdt_perpetual"}) foreach(var tf in new[]{"15m","1h","4h","1d"}) {
        foreach(var status in new[]{"expired","tp_hit","sl_hit","open"}) {
            var c=BsonDocument.Parse(fixture.RootElement.GetProperty("open").GetRawText());
            c["market"]=market; c["timeframe"]=tf; c["status"]=status;
            c["validUntil"]="2026-12-02T11:00:00.000Z";
            if(status!="open") c["endedAt"]="2026-12-02T11:00:00.000Z";
            await contracts.InsertOneAsync(new BsonDocument{{"_id",ObjectId.GenerateNewId()},{"contract",c}});
        }
        var history=await reader.Query(new(){Market=market,Timeframe=tf,Status="closed",PageSize=1});
        Check(history.TotalCount==2 && history.Items.Count==1);
        Check(history.Items[0].Contract!.Value.GetProperty("status").GetString()!="expired");
        var page2=await reader.Query(new(){Market=market,Timeframe=tf,Status="closed",PageSize=1,Page=2});
        Check(page2.TotalCount==2 && page2.Items.Count==1 && page2.Items[0].Id!=history.Items[0].Id);
        var active=await reader.Query(new(){Market=market,Timeframe=tf,Status="open"});
        Check(active.TotalCount==1 && active.Items[0].Contract!.Value.GetProperty("status").GetString()=="open");
        var unfiltered=await reader.Query(new(){Market=market,Timeframe=tf});
        Check(unfiltered.TotalCount==3);
    }
    await contracts.DeleteManyAsync(new BsonDocument());
    await contracts.InsertManyAsync(original);
});
async Task Test(string name, Func<Task> test) {
    try { await test(); passed++; Console.WriteLine("PASS " + name); }
    catch (Exception ex) { Environment.ExitCode=1; Console.Error.WriteLine("FAIL " + name + ": " + ex); }
}
await Test("retired v1 legacy endpoint returns Gone without reading MongoDB", () => {
    var result = new ContractSignalController(null!).Legacy() as Microsoft.AspNetCore.Mvc.ObjectResult;
    Check(result?.StatusCode == 410);
    return Task.CompletedTask;
});
void Check(bool ok) { if(!ok) throw new Exception("Assertion failed"); }
async Task Reject<T>(Func<Task> run) where T:Exception {
    try { await run(); } catch(T) { return; }
    throw new Exception("Expected " + typeof(T).Name);
}
Signal Record(int id, string? symbol=null, bool? closed=null, DateTime? opened=null) => new() {
    Id=ObjectId.Parse(id.ToString("x24")), Symbol=symbol ?? "COIN"+id.ToString("D5"), Timeframe="15m",
    Direction="BUY", Strength=80, OpenedAt=opened ?? now.AddHours(-1), CreatedAt=now, UpdatedAt=now,
    Price=id, TargetPrice=id+1, StopLoss=Math.Max(0.01,id-1), TpHit=closed
};
async Task Seed(params Signal[] records) {
    await collection.DeleteManyAsync(FilterDefinition<Signal>.Empty);
    if(records.Length>0) await collection.InsertManyAsync(records);
}
foreach(var query in new[] {
    new SignalQuery{Timeframe="1m"},new SignalQuery{Direction="buy"},new SignalQuery{Status="all"},
    new SignalQuery{MinStrength=-1},new SignalQuery{MinStrength=101},new SignalQuery{Page=0},
    new SignalQuery{PageSize=0},new SignalQuery{PageSize=1001},new SignalQuery{Page=int.MaxValue,PageSize=1000},
    new SignalQuery{Symbol=new string('A',65)},new SignalQuery{Symbol="BTC\nUSDT"}
}) {
    await Test("reject invalid query " + JsonSerializer.Serialize(query),async()=> {
        var before=commands.Count;
        await Reject<ValidationException>(async()=>await service.GetFilteredSignalsAsync(query));
        Check(commands.Count==before);
    });
}
await Test("defaults and pageSize=1000 remain accepted",async()=> {
    await Seed(Record(1));
    var result=await service.GetFilteredSignalsAsync(new());
    Check(result.Page==1 && result.PageSize==25 && result.TotalCount==1);
    Check((await service.GetFilteredSignalsAsync(new(){PageSize=1000})).Items.Count==1);
});
await Test("production DI constructor resolves with explicit test settings",async()=> {
    var services=new ServiceCollection();
    services.AddSingleton<TimeProvider>(new FixedClock(new DateTimeOffset(now)));
    services.AddSingleton<Microsoft.Extensions.Options.IOptions<MongoDBSettings>>(
        Microsoft.Extensions.Options.Options.Create(new MongoDBSettings {
            ConnectionString=args[0],DatabaseName=url.DatabaseName,SignalsCollection="signals" }));
    services.AddSingleton<SignalService>();
    using var provider=services.BuildServiceProvider();
    Check((await provider.GetRequiredService<SignalService>().GetFilteredSignalsAsync(new())).TotalCount==1);
});
await Test("all supported timeframes and strength endpoints are accepted",async()=> {
    foreach(var timeframe in new[]{"15m","1h","4h","1d"}) {
        var low=Record(1);low.Timeframe=timeframe;low.Strength=0;
        var high=Record(2);high.Timeframe=timeframe;high.Strength=100;
        await Seed(low,high);
        Check((await service.GetFilteredSignalsAsync(new(){Timeframe=timeframe,MinStrength=0})).TotalCount==2);
        Check((await service.GetFilteredSignalsAsync(new(){Timeframe=timeframe,MinStrength=100})).TotalCount==1);
    }
});
await Test("regex metacharacters are literal, case-insensitive substrings",async()=> {
    await Seed(Record(1,"BTC.USDT"),Record(2,"BTCXUSDT"),Record(3,"BTC[USDT"),Record(4,"BTCUSDT"),Record(5,"(a+)+$"));
    foreach(var pair in new[]{(".",1),("[",3),("(a+)+$",5),("btc.us",1)}) {
        var result=await service.GetFilteredSignalsAsync(new(){Symbol=pair.Item1});
        Check(result.TotalCount==1 && result.Items[0].Price==pair.Item2);
    }
    Check((await service.GetFilteredSignalsAsync(new(){Symbol=".*"})).TotalCount==0);
});
await Test("whitespace search normalizes without disabling other filters",async()=> {
    await Seed(Record(1,"BTCUSDT"),Record(2,"ETHUSDT"));
    Check((await service.GetFilteredSignalsAsync(new(){Symbol=" btc "})).TotalCount==1);
    Check((await service.GetFilteredSignalsAsync(new(){Symbol="   "})).TotalCount==2);
});
await Test("latest per symbol selected on server, deterministic ties by strength then ID",async()=> {
    var a=Record(1,"BTCUSDT"); a.Strength=60;
    var b=Record(2,"BTCUSDT");
    var c=Record(3,"BTCUSDT");
    var old=Record(4,"BTCUSDT",opened:now.AddHours(-2));old.Strength=100;
    await Seed(a,b,c,old,Record(5,"ETHUSDT"));
    var result=await service.GetFilteredSignalsAsync(new(){Status="open",PageSize=1});
    Check(result.TotalCount==2 && result.TotalPages==2 && result.Items.Single().Price==5);
    var next=await service.GetFilteredSignalsAsync(new(){Status="open",PageSize=1,Page=2});
    Check(next.Items.Single().Price==3);
});
await Test("closed history retains every record and legacy false flag semantics",async()=> {
    await Seed(Record(1,"BTCUSDT",true),Record(2,"BTCUSDT",false),Record(3,"BTCUSDT"));
    var closed=await service.GetFilteredSignalsAsync(new(){Status="closed"});
    Check(closed.TotalCount==2 && closed.Items.Count==2);
    Check((await service.GetFilteredSignalsAsync(new(){Status="open"})).TotalCount==1);
});
await Test("null and missing outcome flags remain open",async()=> {
    await Seed(Record(1));
    await collection.UpdateOneAsync(x=>x.Price==1,Builders<Signal>.Update.Unset(x=>x.TpHit).Unset(x=>x.SlHit));
    Check((await service.GetFilteredSignalsAsync(new(){Status="open"})).TotalCount==1);
    Check((await service.GetFilteredSignalsAsync(new(){Status="closed"})).TotalCount==0);
});
await Test("freshness windows retain existing openedAt boundaries",async()=> {
    await Seed(Record(1,opened:now.AddHours(-24)),Record(2,opened:now.AddHours(-24).AddMilliseconds(-1)),
        Record(3,closed:true,opened:now.AddDays(-3)),Record(4,closed:true,opened:now.AddDays(-3).AddMilliseconds(-1)));
    Check((await service.GetFilteredSignalsAsync(new(){Status="open"})).Items.Single().Price==1);
    Check((await service.GetFilteredSignalsAsync(new(){Status="closed"})).Items.Single().Price==3);
});
await Test("direction and strength apply before existing symbol deduplication",async()=> {
    var a=Record(1,"BTC");a.Direction="SELL";a.Strength=90;
    await Seed(a,Record(2,"BTC"));
    Check((await service.GetFilteredSignalsAsync(new(){Direction="SELL",MinStrength=90})).Items.Single().Price==1);
    Check((await service.GetFilteredSignalsAsync(new(){MinStrength=91})).TotalCount==0);
});
await Test("out-of-range page is empty but retains total count",async()=> {
    await Seed(Record(1));
    var result=await service.GetFilteredSignalsAsync(new(){Page=100});
    Check(result.Items.Count==0 && result.TotalCount==1 && result.TotalPages==1 && result.Page==100);
});
await Test("empty dataset returns zero pages",async()=> {
    await Seed();
    var result=await service.GetFilteredSignalsAsync(new());
    Check(result.Items.Count==0 && result.TotalCount==0 && result.TotalPages==0);
});
await Test("5000 matching documents are counted but only requested page leaves Mongo",async()=> {
    await Seed(Enumerable.Range(1,5000).Select(x=>Record(x)).ToArray());
    var result=await service.GetFilteredSignalsAsync(new(){Status="open",Page=2,PageSize=10});
    Check(result.TotalCount==5000 && result.Items.Count==10 && result.Items[0].Price==4990);
    var command=commands.Last(x=>x.CommandName=="aggregate").Command;
    var pipeline=command["pipeline"].AsBsonArray;
    Check(pipeline.Any(x=>x.AsBsonDocument.Contains("$group")));
    Check(pipeline.Last()["$facet"]["items"][0]["$skip"]==10);
    Check(pipeline.Last()["$facet"]["items"][1]["$limit"]==10);
    Check(command["maxTimeMS"].ToInt32()==5000);
});
await Test("legacy list is bounded, sorted and page-addressable",async()=> {
    var first=await service.GetSignalsAsync(new());
    var second=await service.GetSignalsAsync(new(){Page=2});
    Check(first.Count==25 && second.Count==25 && first[0].Price==5000 && second[0].Price==4975);
    Check(!first.Select(x=>x.Id).Intersect(second.Select(x=>x.Id)).Any());
    var command=commands.Last(x=>x.CommandName=="find").Command;
    Check(command["limit"]==25 && command["skip"]==25 && command["sort"]["_id"]==-1);
});
await Test("top is bounded and deterministic",async()=> {
    var result=await service.GetTopSignalsAsync();
    Check(result.Count==3 && result[0].Price==5000 && result[2].Price==4998);
});
await Test("pre-cancelled token reaches all query paths without sending commands",async()=> {
    var token=new CancellationToken(true);var before=commands.Count;
    await Reject<OperationCanceledException>(async()=>await service.GetFilteredSignalsAsync(new(),token));
    await Reject<OperationCanceledException>(async()=>await service.GetSignalsAsync(new(),token));
    await Reject<OperationCanceledException>(async()=>await service.GetTopSignalsAsync(token));
    Check(commands.Count==before);
});
async Task Block(string command) {
    await client.GetDatabase("admin").RunCommandAsync<BsonDocument>(new BsonDocument {
        {"configureFailPoint","failCommand"},{"mode",new BsonDocument("times",1)},
        {"data",new BsonDocument {{"failCommands",new BsonArray {command}},{"blockConnection",true},{"blockTimeMS",3000}}}
    });
}
foreach(var kind in new[]{"filtered","list","top"}) {
    await Test("in-flight cancellation aborts Mongo " + kind,async()=> {
        await Block(kind=="filtered" ? "aggregate" : "find");
        using var cts=new CancellationTokenSource(TimeSpan.FromMilliseconds(150));
        var timer=Stopwatch.StartNew();
        await Reject<OperationCanceledException>(async()=> {
            if(kind=="filtered") await service.GetFilteredSignalsAsync(new(),cts.Token);
            else if(kind=="list") await service.GetSignalsAsync(new(),cts.Token);
            else await service.GetTopSignalsAsync(cts.Token);
        });
        Check(timer.Elapsed<TimeSpan.FromSeconds(2));
    });
}
// A dedicated in-process HTTP host loads no appsettings and never executes production Program.cs.
var builder=WebApplication.CreateBuilder(new WebApplicationOptions {EnvironmentName="A10Tests",ContentRootPath=Path.GetTempPath()});
builder.Configuration.Sources.Clear();
builder.Configuration.AddInMemoryCollection();
builder.Logging.ClearProviders();
builder.WebHost.UseUrls("http://127.0.0.1:0");
builder.Services.AddSingleton(service);
builder.Services.AddSingleton(new ContractSignalService(db, new FixedClock(new DateTimeOffset(now)), true));
builder.Services.AddControllers().AddApplicationPart(typeof(SignalController).Assembly);
await using var app=builder.Build();
app.MapControllers(); await app.StartAsync();
var address=app.Services.GetRequiredService<IServer>().Features.Get<IServerAddressesFeature>()!.Addresses.Single();
using var http=new HttpClient {BaseAddress=new Uri(address)};
await Test("HTTP market validation and explicit Futures selection", async () => {
    foreach (var path in new[] {"/api/v1/signals", "/api/v1/signals/filtered", "/api/v1/signals/top"}) {
        Check((await http.GetAsync(path + "?market=unknown")).StatusCode == HttpStatusCode.BadRequest);
        Check((await http.GetAsync(path + "?market=")).StatusCode == HttpStatusCode.BadRequest);
    }
    Check((await http.GetAsync("/api/signals/filtered?market=usdt_perpetual")).StatusCode == HttpStatusCode.BadRequest);
    var timeframe = (await db.GetCollection<BsonDocument>("signal_v1").Find(new BsonDocument()).FirstAsync())["contract"]["timeframe"].AsString;
    foreach (var market in new[] {"spot", "usdt_perpetual"}) {
        var body = await http.GetFromJsonAsync<JsonElement>($"/api/v1/signals/filtered?timeframe={timeframe}&status=closed&market={market}");
        Check(body.GetProperty("totalCount").GetInt64() == 1);
        Check(body.GetProperty("items")[0].GetProperty("contract").GetProperty("market").GetString() == market);
    }
});
await Test("HTTP model binding rejects invalid/overflowing query fields before Mongo",async()=> {
    foreach(var query in new[]{"timeframe=no","timeframe=","direction=LONG","status=oops","minStrength=101",
        "minStrength=NaN","page=abc","page=2147483648","page=0","pageSize=1001","page=2147483647&pageSize=1000",
        "symbol="+new string('x',65),"symbol=BTC%0AUSDT"}) {
        var before=commands.Count;
        Check((await http.GetAsync("/api/signals/filtered?"+query)).StatusCode==HttpStatusCode.BadRequest);
        Check(commands.Count==before);
    }
    Check((await http.GetAsync("/api/signals?pageSize=-1")).StatusCode==HttpStatusCode.BadRequest);
});
await Test("HTTP response shape and literal search are compatible",async()=> {
    await Seed(Record(1,"BTC.USDT"),Record(2,"BTCXUSDT"));
    using var response=await http.GetAsync("/api/signals/filtered?symbol=.&status=open");
    Check(response.StatusCode==HttpStatusCode.OK);
    var body=await response.Content.ReadFromJsonAsync<JsonElement>();
    Check(body.GetProperty("totalCount").GetInt64()==1 && body.GetProperty("items").GetArrayLength()==1);
    Check(body.GetProperty("items")[0].GetProperty("symbol").GetString()=="BTC.USDT");
    Check((await http.GetFromJsonAsync<JsonElement>("/api/signals")).ValueKind==JsonValueKind.Array);
});
await Test("A11 all signal endpoints expose stable, distinct record IDs",async()=> {
    await Seed(Record(1,"BTCUSDT",true),Record(2,"BTCUSDT",true),Record(3,"BTCUSDT"));
    var history=await http.GetFromJsonAsync<JsonElement>("/api/signals/filtered?status=closed");
    var ids=history.GetProperty("items").EnumerateArray().Select(x=>x.GetProperty("id").GetString()).ToArray();
    Check(ids.Length==2 && ids.Distinct().Count()==2 && ids.Contains(ObjectId.Parse(1.ToString("x24")).ToString()));
    var repeated=await http.GetFromJsonAsync<JsonElement>("/api/signals/filtered?status=closed");
    Check(ids.SequenceEqual(repeated.GetProperty("items").EnumerateArray().Select(x=>x.GetProperty("id").GetString())));
    foreach(var path in new[]{"/api/signals","/api/signals/top"}) {
        var list=await http.GetFromJsonAsync<JsonElement>(path);
        Check(list.GetArrayLength()>0 && list.EnumerateArray().All(x=>ObjectId.TryParse(x.GetProperty("id").GetString(),out _)));
    }
});
await Test("HTTP RequestAborted cancels a running database command",async()=> {
    await Block("aggregate");
    var before=failures.Count;
    using var cts=new CancellationTokenSource(TimeSpan.FromMilliseconds(300));
    await Reject<OperationCanceledException>(async()=>await http.GetAsync("/api/signals/filtered",cts.Token));
    var watch=Stopwatch.StartNew();
    while(failures.Count==before && watch.Elapsed<TimeSpan.FromSeconds(2)) await Task.Delay(20);
    Check(failures.Count>before);
});
await Test("Chinese symbol survives encoded HTTP search and response without mixing markets", async () => {
    var contracts = db.GetCollection<BsonDocument>("signal_v1");
    var original = await contracts.Find(new BsonDocument("contract.market", "spot")).FirstAsync();
    var added = original.DeepClone().AsBsonDocument;
    added["_id"] = ObjectId.GenerateNewId();
    var c = added["contract"].AsBsonDocument;
    c["signalId"] = added["_id"].ToString();
    c["symbol"] = "哈基米USDT";
    c["market"] = "usdt_perpetual";
    c["entry"]["source"] = "binance_usdt_perpetual_ticker";
    c["status"] = "open";
    c["endedAt"] = BsonNull.Value;
    await contracts.InsertOneAsync(added);
    var filter = "?timeframe=" + c["timeframe"].AsString + "&symbol=" + Uri.EscapeDataString("哈基米USDT");
    var result = await http.GetFromJsonAsync<JsonElement>("/api/v1/signals/filtered" + filter + "&market=usdt_perpetual");
    Check(result.GetProperty("totalCount").GetInt64() == 1);
    Check(result.GetProperty("items")[0].GetProperty("symbol").GetString() == "哈基米USDT");
    Check(result.GetProperty("items")[0].GetProperty("contract").GetProperty("symbol").GetString() == "哈基米USDT");
    var spotOnly = await http.GetFromJsonAsync<JsonElement>("/api/v1/signals/filtered" + filter);
    Check(spotOnly.GetProperty("totalCount").GetInt64() == 0);
    var top = await http.GetFromJsonAsync<JsonElement>("/api/v1/signals/top" + filter + "&market=usdt_perpetual");
    Check(top.GetArrayLength() == 1 && top[0].GetProperty("symbol").GetString() == "哈基米USDT");
    Check((await contracts.Find(new BsonDocument("_id", original["_id"])).SingleAsync()).Equals(original));
});
await app.StopAsync();
Console.WriteLine($"Total: {passed} passed. Exit code: {Environment.ExitCode}");

sealed class FixedClock(DateTimeOffset now):TimeProvider {
    public override DateTimeOffset GetUtcNow()=>now;
}
