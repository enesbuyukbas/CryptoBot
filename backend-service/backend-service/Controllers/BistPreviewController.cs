using System.Text.Json;
using Microsoft.AspNetCore.Mvc;

namespace backend_service.Controllers;

// A local research snapshot, never the production signal or price endpoint.
[ApiController]
[Route("api/dev/bist-preview")]
public class BistPreviewController(IWebHostEnvironment environment) : ControllerBase
{
    [HttpGet]
    public async Task<IActionResult> Get(CancellationToken cancellationToken)
    {
        if (!environment.IsDevelopment()) return NotFound();
        var path = Path.GetFullPath(Path.Combine(environment.ContentRootPath,
            "..", "..", "docs", "agent", "bist-equity-dashboard.json"));
        if (!System.IO.File.Exists(path)) return NotFound(new { message = "Local BIST snapshot not generated." });
        try
        {
            using var document = JsonDocument.Parse(await System.IO.File.ReadAllTextAsync(path, cancellationToken));
            var data = document.RootElement;
            if (data.GetProperty("schema").GetString() != "bist-equity-snapshot-v1" ||
                data.GetProperty("venue").GetString() != "bist" ||
                data.GetProperty("market").GetString() != "equity" ||
                data.GetProperty("currency").GetString() != "TRY" ||
                data.GetProperty("basisTimeframe").GetString() != "1h" ||
                data.GetProperty("live").GetBoolean())
                return UnprocessableEntity(new { message = "Invalid BIST preview snapshot." });
            Response.Headers.CacheControl = "no-store";
            return Ok(data.Clone());
        }
        catch (Exception exception) when (exception is JsonException or KeyNotFoundException or InvalidOperationException or IOException)
        {
            return UnprocessableEntity(new { message = "Local BIST snapshot could not be read." });
        }
    }
}
