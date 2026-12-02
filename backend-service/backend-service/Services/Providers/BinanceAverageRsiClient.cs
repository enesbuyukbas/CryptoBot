using backend_service.Models;

namespace backend_service.Services.Providers;

public sealed class BinanceAverageRsiClient(HttpClient http, TimeProvider clock) : IAverageRsiClient
{
    public async Task<MetricCard> GetAverageRsiAsync(CancellationToken ct)
    {
        var midnight = new DateTimeOffset(clock.GetUtcNow().UtcDateTime.Date, TimeSpan.Zero);
        var end = midnight.ToUnixTimeMilliseconds() - 1;
        var results = new List<decimal>();
        foreach (var symbol in new[] { "BTCUSDT", "ETHUSDT" })
        {
            using var doc = await MetricJson.GetAsync(http,
                $"api/v3/klines?symbol={symbol}&interval=1d&timeZone=0&limit=250&endTime={end}", clock, ct);
            var closes = new List<decimal>();
            long? previous = null;
            foreach (var candle in doc.RootElement.EnumerateArray())
            {
                var openTime = candle[0].GetInt64();
                var closeTime = candle[6].GetInt64();
                if (closeTime > end) continue; // Only closed UTC days can contribute.
                if (openTime % 86_400_000 != 0 || closeTime != openTime + 86_400_000 - 1 ||
                    previous.HasValue && openTime != previous.Value + 86_400_000)
                    throw new InvalidDataException("Daily candles must be ordered, unique and contiguous.");
                var close = MetricJson.Number(candle[4]);
                var open = MetricJson.Number(candle[1]);
                var high = MetricJson.Number(candle[2]);
                var low = MetricJson.Number(candle[3]);
                if (low <= 0 || high < low || open < low || open > high || close < low || close > high)
                    throw new InvalidDataException("Invalid OHLC prices.");
                closes.Add(close);
                previous = openTime;
            }
            if (closes.Count != 250 || previous + 86_400_000 - 1 != end)
                throw new InvalidDataException("250 complete daily candles through the last UTC day are required.");
            results.Add(ComputeRsi(closes));
        }
        return new MetricCard {
            Key = "avgRsi", Label = "BTC+ETH Daily RSI(14) Average", Value = Math.Round(results.Average(), 2),
            Source = "Binance Spot (USDT)", Period = "1d / RSI(14)",
            MethodologyVersion = "btc-eth-wilder14-250-utc-v1",
            AsOf = DateTimeOffset.FromUnixTimeMilliseconds(end), SampleCount = 2, ExpectedCount = 2
        };
    }

    public static decimal ComputeRsi(IReadOnlyList<decimal> closes)
    {
        const int period = 14;
        if (closes.Count <= period || closes.Any(x => x <= 0)) throw new InvalidDataException("Insufficient RSI prices.");
        decimal gain = 0, loss = 0;
        for (var i = 1; i <= period; i++)
        {
            var diff = closes[i] - closes[i - 1];
            gain += Math.Max(diff, 0); loss += Math.Max(-diff, 0);
        }
        gain /= period; loss /= period;
        for (var i = period + 1; i < closes.Count; i++)
        {
            var diff = closes[i] - closes[i - 1];
            gain = (gain * (period - 1) + Math.Max(diff, 0)) / period;
            loss = (loss * (period - 1) + Math.Max(-diff, 0)) / period;
        }
        if (gain == 0 && loss == 0) return 50;
        if (loss == 0) return 100;
        return 100 - 100 / (1 + gain / loss); // Round only the final two-asset average.
    }
}
