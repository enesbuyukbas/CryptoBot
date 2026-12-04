using backend_service.Models;
using Microsoft.Extensions.Options;
using MongoDB.Bson;
using MongoDB.Bson.IO;
using MongoDB.Bson.Serialization;
using MongoDB.Driver;
using System.Globalization;
using System.Text.Json;
using System.Text.RegularExpressions;

namespace backend_service.Services;

public sealed class ContractSignalService
{
    private readonly IMongoDatabase db;
    private readonly TimeProvider clock;
    public bool Enabled { get; }
    public ContractSignalService(IOptions<MongoDBSettings> settings, TimeProvider clock)
        : this(new MongoClient(settings.Value.ConnectionString).GetDatabase(settings.Value.DatabaseName),
               clock, settings.Value.EnableContractReads) { }
    public ContractSignalService(IMongoDatabase database, TimeProvider clock, bool enabled)
        => (db, this.clock, Enabled) = (database, clock, enabled);

    public async Task<SignalPagedResponseDto> Query(SignalQuery query, bool legacy = false,
        bool top = false, CancellationToken ct = default)
    {
        query.EnsureValid();
        if (legacy && query.Market != "spot")
            throw new System.ComponentModel.DataAnnotations.ValidationException("Legacy records are spot-only");
        if (!Enabled) throw new InvalidOperationException("Contract reader is disabled");
        var now = clock.GetUtcNow().UtcDateTime;
        var prefix = legacy ? "" : "contract.";
        var observation = legacy ? "" : "contract.latestObservation.";
        var filter = new BsonDocument(prefix + "timeframe", query.Timeframe);
        if (query.SearchSymbol is {} symbol)
            filter.Add(prefix + "symbol", new BsonRegularExpression(Regex.Escape(symbol), "i"));
        if (!string.IsNullOrEmpty(query.Direction)) filter.Add(prefix + "direction", query.Direction);
        if (query.MinStrength.HasValue) filter.Add(observation + "strength", new BsonDocument("$gte", query.MinStrength.Value));
        if (!legacy) {
            filter.Add("contract.venue", "binance");
            filter.Add("contract.market", query.Market);
            filter.Add("contract.schemaVersion", 1);
            if (query.Status == "open" || top) filter.Add("contract.status", "open");
            else if (query.Status == "closed") {
                // Expired outcomes are not retained. Hide them immediately,
                // including old records and the asynchronous TTL cleanup window.
                filter.Add("contract.status", new BsonDocument("$in", new BsonArray { "tp_hit", "sl_hit", "superseded", "ambiguous" }));
                filter.Add("contract.endedAt", new BsonDocument("$gte", Stamp(now.AddDays(-(query.Timeframe switch { "15m" => 3, "1h" => 7, "4h" => 15, _ => 30 })))));
            }
            else filter.Add("contract.status", new BsonDocument("$ne", "expired"));
            if (top) filter.Add("contract.validUntil", new BsonDocument("$gt", Stamp(now)));
        }
        var sort = new BsonDocument();
        if (top) sort.Add(observation + "strength", -1);
        sort.Add(legacy ? "opened_at" : query.Status == "closed" ? "contract.endedAt" : "contract.entry.observedAt", -1);
        sort.Add("_id", -1);
        var pipeline = new[] {
            new BsonDocument("$match", filter), new BsonDocument("$sort", sort),
            new BsonDocument("$facet", new BsonDocument {
                { "items", new BsonArray { new BsonDocument("$skip", (long)(query.Page - 1) * query.PageSize),
                    new BsonDocument("$limit", top ? 3 : query.PageSize) } },
                { "total", new BsonArray { new BsonDocument("$count", "count") } }
            })
        };
        using var cursor = await db.GetCollection<BsonDocument>(legacy ? "signals" : "signal_v1")
            .AggregateAsync<BsonDocument>(pipeline, new AggregateOptions { MaxTime = TimeSpan.FromSeconds(5), AllowDiskUse = true }, ct);
        var result = await cursor.SingleAsync(ct);
        var total = result["total"].AsBsonArray;
        var count = total.Count == 0 ? 0 : total[0]["count"].ToInt64();
        return new() { Items = result["items"].AsBsonArray.Select(d => legacy
            ? SignalService.MapToDto(BsonSerializer.Deserialize<Signal>(d.AsBsonDocument))
            : Map(d.AsBsonDocument, now)).ToList(), Page = query.Page, PageSize = query.PageSize,
            TotalCount = count, TotalPages = count / query.PageSize + (count % query.PageSize == 0 ? 0 : 1), Timeframe = query.Timeframe };
    }

    private static string Stamp(DateTime date) => date.ToString("yyyy-MM-dd'T'HH:mm:ss.fff'Z'", CultureInfo.InvariantCulture);
    private static DateTime Date(BsonValue value) => DateTime.Parse(value.AsString, CultureInfo.InvariantCulture, DateTimeStyles.AdjustToUniversal | DateTimeStyles.AssumeUniversal);
    public static SignalResponseDto Map(BsonDocument document, DateTime now)
    {
        var c = document["contract"].AsBsonDocument;
        var entry = c["entry"].AsBsonDocument;
        var analysis = entry["analysis"].AsBsonDocument;
        var latest = c["latestObservation"].AsBsonDocument;
        var levels = entry["levels"].AsBsonDocument;
        var status = c["status"].AsString;
        return new() {
            Id = document["_id"].ToString()!, SignalId = c["signalId"].AsString, RecordClass = "contract_v1",
            Contract = JsonSerializer.Deserialize<JsonElement>(c.ToJson(new JsonWriterSettings { OutputMode = JsonOutputMode.RelaxedExtendedJson })),
            Symbol = c["symbol"].AsString, Timeframe = c["timeframe"].AsString, Direction = c["direction"].AsString,
            Strength = latest["strength"].ToInt32(), Reason = latest["reasons"].AsBsonArray.Select(x => x.AsString).ToList(),
            Price = latest["candleClosePrice"].ToDouble(), FirstPrice = entry["price"].ToDouble(),
            StopLoss = levels["stopLoss"].ToDouble(), TargetPrice = levels["targetPrice"].ToDouble(),
            RiskReward = levels["riskReward"].ToDouble(), RiskAmount = levels["riskAmount"].ToDouble(), RewardAmount = levels["rewardAmount"].ToDouble(),
            Atr = analysis["indicators"]["atr"].ToDouble(), OpenedAt = Date(latest["candleClosedAt"]),
            FirstOpenedAt = Date(analysis["candleClosedAt"]), CreatedAt = Date(c["publishedAt"]), UpdatedAt = Date(latest["analyzedAt"]),
            EndedAt = c["endedAt"].IsBsonNull ? null : Date(c["endedAt"]),
            IsActionable = status == "open" && Date(c["validUntil"]) > now,
            TpHit = status == "tp_hit" ? true : status == "sl_hit" ? false : null,
            SlHit = status == "sl_hit" ? true : status == "tp_hit" ? false : null,
            OutcomePrice = c["outcome"].IsBsonNull || c["outcome"]["touchPrice"].IsBsonNull ? null : c["outcome"]["touchPrice"].ToDouble()
        };
    }
}
