using backend_service.Models;
namespace backend_service.Services.Providers;
public interface IAltseasonClient
{
    /// <summary>Fraction of a complete eligible top-50 basket outperforming BTC over 30 days.</summary>
    Task<MetricCard> GetAltseasonAsync(CancellationToken ct);
}
