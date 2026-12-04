using backend_service.Controllers;
using backend_service.Services;
using backend_service.Models;
using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Mvc;
using Microsoft.Extensions.Options;
using System.Text.Json;

static class BistStorageReaderChecks
{
    public static async Task Run()
    {
        var count = 0;
        void Check(bool ok) { if (!ok) throw new Exception("BIST storage reader assertion failed"); count++; }
        var reader = new StubReader();
        var api = new BistAnalysisController(reader) {
            ControllerContext = new ControllerContext { HttpContext = new DefaultHttpContext() }
        };
        Check(await api.Get(default) is ObjectResult { StatusCode: 503 });
        Check(reader.Calls == 0);
        // Invalid credentials must not even be parsed while the feature is disabled.
        Check(new MongoDBSettings().EnableBistAnalysisReads);
        var disabled = new BistAnalysisReader(Options.Create(new MongoDBSettings { ConnectionString = "invalid", EnableBistAnalysisReads = false }));
        Check(!disabled.Enabled);
        try { await disabled.Read(default); throw new Exception("Disabled read should fail"); }
        catch (InvalidOperationException) { count++; }
        reader.Enabled = true;
        var pending = await api.Get(default) as NotFoundObjectResult;
        Check(pending is not null);
        Check(JsonSerializer.SerializeToElement(pending!.Value).GetProperty("code").GetString() == "bist_analysis_pending");
        JsonElement Snapshot(string venue = "bist", bool live = false, int size = 100, bool duplicate = false) =>
            JsonSerializer.SerializeToElement(new {
                schema="bist-equity-snapshot-v1",venue,market="equity",currency="TRY",basisTimeframe="1h",live,
                rows=Enumerable.Range(0,size).Select(i=>new {symbol=duplicate ? "THYAO" : $"T{i:000}",basisTimeframe="1h",publishable=false})
            });
        reader.Snapshot = Snapshot();
        Check(await api.Get(default) is OkObjectResult);
        Check(api.Response.Headers.CacheControl == "no-store");
        foreach (var invalid in new[] {Snapshot(venue:"binance"),Snapshot(live:true),Snapshot(size:99),Snapshot(duplicate:true),JsonSerializer.SerializeToElement(new {})}) {
            reader.Snapshot = invalid;
            Check(await api.Get(default) is UnprocessableEntityObjectResult);
        }
        reader.Fail = true;
        Check(await api.Get(default) is ObjectResult { StatusCode: 503 });
        Console.WriteLine($"{count} BIST storage API assertions passed; injected reader, no live database used.");
    }

    sealed class StubReader : IBistAnalysisReader
    {
        public bool Enabled { get; set; }
        public JsonElement? Snapshot { get; set; }
        public int Calls { get; private set; }
        public bool Fail { get; set; }
        public Task<JsonElement?> Read(CancellationToken ct) {
            Calls++;
            if (Fail) throw new MongoDB.Driver.MongoException("Test storage failure");
            return Task.FromResult(Snapshot);
        }
    }
}
