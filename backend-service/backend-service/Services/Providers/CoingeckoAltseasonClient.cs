using backend_service.Models;
using System.Text.Json;

namespace backend_service.Services.Providers;

public sealed class CoingeckoAltseasonClient(HttpClient http, TimeProvider clock) : IAltseasonClient
{
    // Explicit provider IDs, reviewed with methodology v1. Update the version when changing this universe.
    private static readonly HashSet<string> Excludes = new(StringComparer.OrdinalIgnoreCase) {
        "bitcoin", "wrapped-bitcoin", "coinbase-wrapped-btc", "tbtc", "bitcoin-avalanche-bridged-btc-b",
        "tether", "usd-coin", "binance-usd", "true-usd", "dai", "frax", "usdd", "liquity-usd",
        "ethena-usde", "ethena-staked-usde", "susd", "paypal-usd", "first-digital-usd", "gemini-dollar",
        "stasis-eurs", "tether-eurt", "usual-usd", "usd0-liquid-bond", "usds", "savings-usds",
        "usdtb", "global-dollar", "usd1-wlfi", "ripple-usd", "usdai", "falcon-usd", "usx",
        "staked-ether", "wrapped-steth", "rocket-pool-eth", "coinbase-wrapped-staked-eth",
        "weth", "wrapped-ether", "ether-fi-staked-eth", "wrapped-eeth", "renzo-restaked-eth",
        "kelp-dao-restaked-eth", "binance-staked-sol", "jito-staked-sol", "msol", "staked-frax-ether",
        "frax-ether", "lombard-staked-btc", "solv-btc", "solv-protocol-solvbtc-bbn"
    };

    public async Task<MetricCard> GetAltseasonAsync(CancellationToken ct)
    {
        using var doc = await MetricJson.GetAsync(http,
            "coins/markets?vs_currency=btc&order=market_cap_desc&per_page=250&page=1&sparkline=false&price_change_percentage=30d", clock, ct);
        var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        var eligible = new List<(int Rank, JsonElement Data)>();
        foreach (var coin in doc.RootElement.EnumerateArray())
        {
            var id = coin.GetProperty("id").GetString();
            if (string.IsNullOrWhiteSpace(id) || !seen.Add(id)) throw new InvalidDataException("Missing or duplicate coin ID.");
            if (Excludes.Contains(id)) continue;
            if (!coin.GetProperty("market_cap_rank").TryGetInt32(out var rank) || rank <= 0 ||
                MetricJson.Number(coin.GetProperty("market_cap")) <= 0)
                throw new InvalidDataException("Invalid market-cap ranking.");
            eligible.Add((rank, coin));
        }
        var basket = eligible.OrderBy(x => x.Rank).Take(50).ToArray();
        if (basket.Length != 50 || basket.Select(x => x.Rank).Distinct().Count() != 50)
            throw new InvalidDataException("A complete top-50 basket is required.");
        // Select before reading returns: a missing return never substitutes a lower-ranked coin.
        var returns = basket.Select(x => MetricJson.Number(x.Data.GetProperty("price_change_percentage_30d_in_currency"))).ToArray();
        if (returns.Any(x => x < -100)) throw new InvalidDataException("Invalid relative return.");
        var dates = basket.Select(x => MetricJson.Timestamp(x.Data, "last_updated")).ToArray();
        if (dates.Any(x => x.HasValue && (x.Value > clock.GetUtcNow() || clock.GetUtcNow() - x.Value >= TimeSpan.FromHours(6))))
            throw new InvalidDataException("Expired or future basket observation.");
        return new MetricCard {
            Key = "altseason", Label = "Altcoin BTC Outperformance (30 days)",
            Value = returns.Count(x => x > 0) * 100m / 50, Unit = "%",
            Source = "CoinGecko", Period = "30d", MethodologyVersion = "top50-btc-relative-30d-exclusions-v1",
            AsOf = dates.All(x => x.HasValue) ? dates.Min() : null, SampleCount = 50, ExpectedCount = 50
        };
    }
}
