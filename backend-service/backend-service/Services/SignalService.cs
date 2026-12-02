using backend_service.Models;
using Microsoft.Extensions.Options;
using MongoDB.Bson;
using MongoDB.Bson.Serialization;
using MongoDB.Driver;
using System.Text.RegularExpressions;

namespace backend_service.Services
{
    public class SignalService
    {
        private readonly IMongoCollection<Signal> _signalsCollection;
        private readonly TimeProvider _clock;
        private static readonly TimeSpan QueryMaxTime = TimeSpan.FromSeconds(5);

        public SignalService(IOptions<MongoDBSettings> settings, TimeProvider clock)
            : this(new MongoClient(settings.Value.ConnectionString)
                .GetDatabase(settings.Value.DatabaseName).GetCollection<Signal>(settings.Value.SignalsCollection), clock) { }

        // Explicit collection injection enables isolated tests without reading application settings.
        public SignalService(IMongoCollection<Signal> collection, TimeProvider clock)
        {
            _signalsCollection = collection;
            _clock = clock;
        }

        private static SortDefinition<Signal> StableSort => Builders<Signal>.Sort
            .Descending(s => s.OpenedAt).Descending(s => s.Strength).Descending(s => s.Id);

        public async Task<List<Signal>> GetSignalsAsync(SignalPageQuery query, CancellationToken ct = default)
        {
            query.EnsureValid();
            ct.ThrowIfCancellationRequested();
            return await _signalsCollection.Find(Builders<Signal>.Filter.Empty, new FindOptions { MaxTime = QueryMaxTime })
                .Sort(StableSort).Skip(checked((query.Page - 1) * query.PageSize)).Limit(query.PageSize).ToListAsync(ct);
        }

        public async Task<List<Signal>> GetTopSignalsAsync(CancellationToken ct = default)
        {
            ct.ThrowIfCancellationRequested();
            var f = Builders<Signal>.Filter;
            return await _signalsCollection.Find(f.Eq(s => s.TpHit, null) & f.Eq(s => s.SlHit, null),
                    new FindOptions { MaxTime = QueryMaxTime })
                .Sort(Builders<Signal>.Sort.Descending(s => s.Strength).Descending(s => s.OpenedAt).Descending(s => s.Id))
                .Limit(3).ToListAsync(ct);
        }

        public async Task<SignalPagedResponseDto> GetFilteredSignalsAsync(SignalQuery query, CancellationToken ct = default)
        {
            query.EnsureValid();
            ct.ThrowIfCancellationRequested();
            var stages = BuildPipeline(query, _clock.GetUtcNow().UtcDateTime);
            // One command computes the count and page from the same matched/grouped stream.
            // Only the bounded page is deserialized into Signal objects in the application.
            using var cursor = await _signalsCollection.AggregateAsync<BsonDocument>(stages,
                new AggregateOptions { AllowDiskUse = true, MaxTime = QueryMaxTime }, ct);
            var result = await cursor.SingleAsync(ct);
            var total = result["total"].AsBsonArray;
            var count = total.Count == 0 ? 0L : total[0]["count"].ToInt64();
            return new SignalPagedResponseDto {
                Items = result["items"].AsBsonArray.Select(x => MapToDto(BsonSerializer.Deserialize<Signal>(x.AsBsonDocument))).ToList(),
                Page = query.Page, PageSize = query.PageSize, TotalCount = count,
                TotalPages = count / query.PageSize + (count % query.PageSize == 0 ? 0 : 1), Timeframe = query.Timeframe
            };
        }

        public static BsonDocument[] BuildPipeline(SignalQuery query, DateTime utcNow)
        {
            query.EnsureValid();
            if (query.Market != "spot")
                throw new System.ComponentModel.DataAnnotations.ValidationException("Legacy records are spot-only");
            var age = query.Status == "closed" ? query.Timeframe switch {
                "15m" => TimeSpan.FromDays(3), "1h" => TimeSpan.FromDays(7),
                "4h" => TimeSpan.FromDays(15), _ => TimeSpan.FromDays(30)
            } : query.Timeframe switch {
                "15m" => TimeSpan.FromHours(24), "1h" => TimeSpan.FromDays(3),
                "4h" => TimeSpan.FromDays(7), _ => TimeSpan.FromDays(30)
            };
            var filter = new BsonDocument { { "timeframe", query.Timeframe },
                { "opened_at", new BsonDocument("$gte", utcNow - age) } };
            if (query.SearchSymbol is { } symbol)
                filter.Add("symbol", new BsonRegularExpression(Regex.Escape(symbol), "i"));
            if (!string.IsNullOrEmpty(query.Direction)) filter.Add("direction", query.Direction);
            if (query.MinStrength.HasValue) filter.Add("strength", new BsonDocument("$gte", query.MinStrength.Value));
            if (query.Status == "open") {
                filter.Add("tp_hit", BsonNull.Value); filter.Add("sl_hit", BsonNull.Value);
            } else if (query.Status == "closed") {
                filter.Add("$or", new BsonArray {
                    new BsonDocument("tp_hit", new BsonDocument("$ne", BsonNull.Value)),
                    new BsonDocument("sl_hit", new BsonDocument("$ne", BsonNull.Value)) });
            }
            var stages = new List<BsonDocument> { new("$match", filter) };
            var sort = new BsonDocument { { "opened_at", -1 }, { "strength", -1 }, { "_id", -1 } };
            stages.Add(new BsonDocument("$sort", sort));
            if (query.Status != "closed") {
                stages.Add(new BsonDocument("$group", new BsonDocument {
                    { "_id", "$symbol" }, { "signal", new BsonDocument("$first", "$$ROOT") } }));
                stages.Add(new BsonDocument("$replaceRoot", new BsonDocument("newRoot", "$signal")));
                stages.Add(new BsonDocument("$sort", sort));
            }
            // Keep legacy/v1 extra fields out of the facet response and its BSON size budget.
            var projection = new BsonDocument();
            foreach (var name in new[] { "_id", "symbol", "timeframe", "direction", "strength", "reason", "price",
                "first_price", "stop_loss", "target_price", "risk_reward", "risk_amount", "reward_amount", "atr",
                "opened_at", "first_opened_at", "created_at", "updated_at", "tp_hit", "sl_hit", "outcome_price" }) projection.Add(name, 1);
            stages.Add(new BsonDocument("$facet", new BsonDocument {
                { "items", new BsonArray {
                    new BsonDocument("$skip", (long)(query.Page - 1) * query.PageSize),
                    new BsonDocument("$limit", query.PageSize), new BsonDocument("$project", projection) } },
                { "total", new BsonArray { new BsonDocument("$count", "count") } }
            }));
            return stages.ToArray();
        }

        public static SignalResponseDto MapToDto(Signal signal)
        {
            return new SignalResponseDto
            {
                Id = signal.Id.ToString(),
                SignalId = signal.Id.ToString(),
                FirstOpenedAt = signal.FirstOpenedAt,
                Symbol = signal.Symbol,
                Timeframe = signal.Timeframe,
                Direction = signal.Direction,
                Strength = signal.Strength,
                Reason = signal.Reason,
                Price = signal.Price,
                FirstPrice = signal.FirstPrice,
                StopLoss = signal.StopLoss,
                TargetPrice = signal.TargetPrice,
                RiskReward = signal.RiskReward,
                RiskAmount = signal.RiskAmount,
                RewardAmount = signal.RewardAmount,
                Atr = signal.Atr,
                OpenedAt = signal.OpenedAt,
                CreatedAt = signal.CreatedAt,
                UpdatedAt = signal.UpdatedAt,
                TpHit = signal.TpHit,
                SlHit = signal.SlHit,
                OutcomePrice = signal.OutcomePrice
            };
        }
    }
}
