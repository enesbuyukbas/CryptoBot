using backend_service.Models;
using Microsoft.Extensions.Options;
using MongoDB.Bson;
using MongoDB.Bson.IO;
using MongoDB.Driver;
using System.Text.Json;

namespace backend_service.Services;

public interface IBistAnalysisReader
{
    bool Enabled { get; }
    Task<JsonElement?> Read(CancellationToken ct);
}

// No writes, index creation, signal collection access or fallback to crypto.
public sealed class BistAnalysisReader(IOptions<MongoDBSettings> settings) : IBistAnalysisReader
{
    public bool Enabled => settings.Value.EnableBistAnalysisReads;
    private readonly Lazy<IMongoCollection<BsonDocument>> records = new(() =>
        new MongoClient(settings.Value.ConnectionString).GetDatabase(settings.Value.DatabaseName)
            .GetCollection<BsonDocument>("bist_equity_current_v1"));

    public async Task<JsonElement?> Read(CancellationToken ct)
    {
        if (!Enabled) throw new InvalidOperationException("BIST reader is disabled");
        using var cursor = await records.Value.FindAsync(
            new BsonDocument("_id", "XU100:1h"),
            new FindOptions<BsonDocument> { MaxTime = TimeSpan.FromSeconds(5), Limit = 1 }, ct);
        var document = await cursor.FirstOrDefaultAsync(ct);
        if (document is null) return null;
        using var json = JsonDocument.Parse(document["snapshot"].ToJson(
            new JsonWriterSettings { OutputMode = JsonOutputMode.RelaxedExtendedJson }));
        return json.RootElement.Clone();
    }
}
