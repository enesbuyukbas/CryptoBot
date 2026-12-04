using backend_service.Services;
using Microsoft.AspNetCore.Mvc;
using MongoDB.Driver;
using System.Text.Json;

namespace backend_service.Controllers;

[ApiController]
[Route("api/v1/bist/analysis")]
public sealed class BistAnalysisController(IBistAnalysisReader reader) : ControllerBase
{
    [HttpGet]
    public async Task<IActionResult> Get(CancellationToken ct)
    {
        Response.Headers.CacheControl = "no-store";
        if (!reader.Enabled) return StatusCode(503, new { error = "BIST analysis reader is not activated." });
        try
        {
            var result = await reader.Read(ct);
            if (result is not {} data) return NotFound(new { code = "bist_analysis_pending", error = "No completed BIST analysis available." });
            if (data.GetProperty("schema").GetString() != "bist-equity-snapshot-v1" ||
                data.GetProperty("venue").GetString() != "bist" ||
                data.GetProperty("market").GetString() != "equity" ||
                data.GetProperty("currency").GetString() != "TRY" ||
                data.GetProperty("basisTimeframe").GetString() != "1h" ||
                data.GetProperty("live").GetBoolean())
                return UnprocessableEntity(new { error = "Invalid BIST analysis identity." });
            var rows = data.GetProperty("rows").EnumerateArray().ToArray();
            if (rows.Length != 100 || rows.Select(r => r.GetProperty("symbol").GetString()).Distinct().Count() != 100 ||
                rows.Any(r => r.GetProperty("basisTimeframe").GetString() != "1h" || r.GetProperty("publishable").GetBoolean()))
                return UnprocessableEntity(new { error = "Incomplete or mixed BIST analysis." });
            return Ok(data);
        }
        catch (MongoException) { return StatusCode(503, new { error = "BIST analysis storage unavailable." }); }
        catch (Exception ex) when (ex is JsonException or KeyNotFoundException or InvalidOperationException or FormatException)
        { return UnprocessableEntity(new { error = "Invalid BIST analysis snapshot." }); }
    }
}
