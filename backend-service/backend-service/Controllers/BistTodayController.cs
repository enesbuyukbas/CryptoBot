using backend_service.Models;
using Microsoft.AspNetCore.Mvc;
using Microsoft.Extensions.Options;
using MongoDB.Bson;
using MongoDB.Bson.IO;
using MongoDB.Driver;
using System.Text.Json;

namespace backend_service.Controllers;

[ApiController]
[Route("api/v1/bist/today")]
public sealed class BistTodayController(IOptions<MongoDBSettings> settings, TimeProvider clock,
    IWebHostEnvironment environment, IConfiguration configuration) : ControllerBase
{
    private static readonly TimeZoneInfo Istanbul = TimeZoneInfo.FindSystemTimeZoneById("Europe/Istanbul");

    [HttpGet]
    public async Task<IActionResult> Get(CancellationToken ct)
    {
        Response.Headers.CacheControl = "no-store";
        var now = clock.GetUtcNow();
        var day = TimeZoneInfo.ConvertTime(now, Istanbul).ToString("yyyy-MM-dd");
        if (!settings.Value.EnableBistAnalysisReads) return StatusCode(503);
        try
        {
            string? raw = null;
            var preview = environment.IsDevelopment() && configuration.GetValue<bool>("Bist:UseLocalTodayPreview");
            if (preview)
            {
                var path = Path.GetFullPath(Path.Combine(environment.ContentRootPath, "..", "..", "docs", "agent", "bist-today-preview.json"));
                if (System.IO.File.Exists(path)) raw = await System.IO.File.ReadAllTextAsync(path, ct);
            }
            else
            {
                var records = new MongoClient(settings.Value.ConnectionString).GetDatabase(settings.Value.DatabaseName)
                    .GetCollection<BsonDocument>("bist_equity_today_v1");
                using var cursor = await records.FindAsync(new BsonDocument {
                    { "_id", day }, { "expiresAt", new BsonDocument("$gt", now.UtcDateTime) }
                }, new FindOptions<BsonDocument> { Limit = 1, MaxTime = TimeSpan.FromSeconds(5) }, ct);
                var document = await cursor.FirstOrDefaultAsync(ct);
                if (document is not null) raw = document["payload"].ToJson(new JsonWriterSettings { OutputMode = JsonOutputMode.RelaxedExtendedJson });
            }
            if (raw is null) return Ok(new { schema="bist-equity-today-v1", venue="bist", market="equity", currency="TRY", day, preview, rows=Array.Empty<object>() });
            using var json = JsonDocument.Parse(raw);
            var data = json.RootElement;
            if (data.GetProperty("day").GetString() != day)
                return Ok(new { schema="bist-equity-today-v1", venue="bist", market="equity", currency="TRY", day, preview, rows=Array.Empty<object>() });
            if (!Valid(data, day)) return UnprocessableEntity(new { error="Invalid daily BIST analysis." });
            return Ok(new { schema="bist-equity-today-v1", venue="bist", market="equity", currency="TRY", day, preview, rows=data.GetProperty("rows").Clone() });
        }
        catch (MongoException) { return StatusCode(503, new { error="Daily BIST analysis unavailable." }); }
        catch (Exception ex) when (ex is JsonException or KeyNotFoundException or InvalidOperationException or FormatException or IOException)
        { return UnprocessableEntity(new { error="Invalid daily BIST analysis." }); }
    }

    public static bool Valid(JsonElement data, string day)
    {
        if (data.GetProperty("schema").GetString() != "bist-equity-today-v1" ||
            data.GetProperty("venue").GetString() != "bist" || data.GetProperty("market").GetString() != "equity" ||
            data.GetProperty("currency").GetString() != "TRY" || data.GetProperty("day").GetString() != day) return false;
        var keys = new HashSet<string>();
        foreach (var row in data.GetProperty("rows").EnumerateArray())
        {
            var direction = row.GetProperty("candidate").GetProperty("direction").GetString();
            var key = row.GetProperty("symbol").GetString() + ":" + direction;
            if (direction is not ("BUY" or "SELL") || row.GetProperty("todayKey").GetString() != key || !keys.Add(key) ||
                row.GetProperty("publishable").GetBoolean() || row.GetProperty("basisTimeframe").GetString() != "1h" ||
                row.GetProperty("latestStatus").GetString() is not ("continuing" or "not_present" or "unavailable") ||
                TimeZoneInfo.ConvertTime(row.GetProperty("firstSeenAt").GetDateTimeOffset(), Istanbul).ToString("yyyy-MM-dd") != day) return false;
        }
        return keys.Count <= 200;
    }
}
