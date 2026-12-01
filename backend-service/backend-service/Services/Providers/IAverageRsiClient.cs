using backend_service.Models;
namespace backend_service.Services.Providers;
public interface IAverageRsiClient
{
    /// <summary>Equal-weight BTCUSDT + ETHUSDT Wilder RSI(14), 250 closed UTC daily candles each.</summary>
    Task<MetricCard> GetAverageRsiAsync(CancellationToken ct);
}
