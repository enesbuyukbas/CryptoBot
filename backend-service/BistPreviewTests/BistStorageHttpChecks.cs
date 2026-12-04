using backend_service.Controllers;
using backend_service.Models;
using backend_service.Services;
using Microsoft.AspNetCore.Builder;
using Microsoft.Extensions.Configuration;
using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.Logging;
using Microsoft.Extensions.Options;
using MongoDB.Bson;
using MongoDB.Driver;
using System.Text.Json.Nodes;
using System.Text.RegularExpressions;

static class BistStorageHttpChecks
{
    public static async Task Run()
    {
        // Never load appsettings or a live connection string for this harness.
        var uri = Environment.GetEnvironmentVariable("CRYPTOBOT_TEST_MONGODB_URI") ?? "";
        var match = Regex.Match(uri, @"^mongodb://127\.0\.0\.1:\d+/(cryptobot_test_a03_[0-9a-f]{12})\?directConnection=true&replicaSet=cryptobot-a03$");
        if (!match.Success) throw new Exception("An isolated loopback test database is required");
        var name = match.Groups[1].Value;
        var db = new MongoClient(uri).GetDatabase(name);
        var guard = await db.GetCollection<BsonDocument>("__test_guard").Find(new BsonDocument("_id","a03")).SingleAsync();
        if (guard["purpose"] != "cryptobot-a03-tests" || guard["runId"] != name.Split('_').Last())
            throw new Exception("Test database marker mismatch");
        var expectedPath = Environment.GetEnvironmentVariable("BIST_TEST_EXPECTED_PATH")
            ?? throw new Exception("Expected snapshot required");
        var expected = JsonNode.Parse(await File.ReadAllTextAsync(expectedPath));
        var builder = WebApplication.CreateBuilder(new WebApplicationOptions { EnvironmentName="Testing" });
        builder.Configuration.Sources.Clear();
        builder.Logging.ClearProviders();
        builder.Services.AddSingleton<IOptions<MongoDBSettings>>(Options.Create(new MongoDBSettings {
            ConnectionString=uri, DatabaseName=name, EnableBistAnalysisReads=true
        }));
        builder.Services.AddSingleton<IBistAnalysisReader,BistAnalysisReader>();
        builder.Services.AddControllers().AddApplicationPart(typeof(BistAnalysisController).Assembly);
        await using var app = builder.Build();
        app.Urls.Add("http://127.0.0.1:0");
        app.MapControllers();
        await app.StartAsync();
        try {
            using var client = new HttpClient { BaseAddress=new Uri(app.Urls.Single()), Timeout=TimeSpan.FromSeconds(15) };
            using var response = await client.GetAsync("/api/v1/bist/analysis");
            response.EnsureSuccessStatusCode();
            if (response.Headers.CacheControl?.NoStore != true) throw new Exception("Missing no-store");
            var actual = JsonNode.Parse(await response.Content.ReadAsStringAsync());
            if (!JsonNode.DeepEquals(expected,actual)) throw new Exception("Stored snapshot changed across HTTP boundary");
            if (actual!["rows"]!.AsArray().Count != 100) throw new Exception("Expected complete stock list");
            Console.WriteLine("BIST HTTP integration passed: Python snapshot -> MongoDB -> C# reader -> HTTP; all 100 rows unchanged.");
        } finally { await app.StopAsync(); }
    }
}
