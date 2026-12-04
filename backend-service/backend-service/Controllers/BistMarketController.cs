using backend_service.Services;
using Microsoft.AspNetCore.Mvc;

namespace backend_service.Controllers;

[ApiController]
[Route("api/metrics/bist")]
public sealed class BistMarketController(BistMarketOverview overview) : ControllerBase
{
    [HttpGet]
    public Task<BistMarketQuote[]> Get(CancellationToken ct) => overview.GetAsync(ct);
}
