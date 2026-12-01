using backend_service.Models;
using backend_service.Services;
using backend_service.Services.Providers;
using Microsoft.AspNetCore.Mvc;

namespace backend_service.Controllers;

[ApiController]
[Route("api/metrics")]
public sealed class MetricsController(IFngClient fng, IGlobalMarketClient global,
    IAltseasonClient altseason, IAverageRsiClient avgRsi, MetricCache cache) : ControllerBase
{
    [HttpGet("fng")]
    public Task<ActionResult<MetricCard>> GetFng(CancellationToken ct) => Get("fng", fng.GetAsync, ct);
    [HttpGet("market-cap")]
    public Task<ActionResult<MetricCard>> GetMarketCap(CancellationToken ct) => Get("marketCap", global.GetGlobalMarketCapAsync, ct);
    [HttpGet("altseason")]
    public Task<ActionResult<MetricCard>> GetAltseason(CancellationToken ct) => Get("altseason", altseason.GetAltseasonAsync, ct);
    [HttpGet("avg-rsi")]
    public Task<ActionResult<MetricCard>> GetAverageRsi(CancellationToken ct) => Get("avgRsi", avgRsi.GetAverageRsiAsync, ct);

    private async Task<ActionResult<MetricCard>> Get(string key, Func<CancellationToken, Task<MetricCard>> fetch, CancellationToken ct)
    {
        try { return Ok(await cache.GetAsync(key, fetch, ct)); }
        catch (MetricUnavailableException) { return StatusCode(503, new { error = "Metric data is unavailable" }); }
    }
}
