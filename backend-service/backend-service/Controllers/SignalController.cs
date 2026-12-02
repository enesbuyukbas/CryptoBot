using backend_service.Models;
using backend_service.Services;
using Microsoft.AspNetCore.Mvc;
using System.ComponentModel.DataAnnotations;

namespace backend_service.Controllers;

[ApiController]
[Route("api/signals")]
public class SignalController(SignalService signalService) : ControllerBase
{
    // Preserve the legacy array response while bounding database reads.
    [HttpGet]
    public async Task<ActionResult<List<SignalResponseDto>>> GetSignals(
        [FromQuery] SignalPageQuery query, CancellationToken ct)
    {
        try { query.EnsureValid(); }
        catch (ValidationException ex) { return BadRequest(new { error = ex.Message }); }
        return Ok((await signalService.GetSignalsAsync(query, ct)).Select(SignalService.MapToDto).ToList());
    }

    [HttpGet("top")]
    public async Task<ActionResult<List<SignalResponseDto>>> GetTopSignals(CancellationToken ct) =>
        Ok((await signalService.GetTopSignalsAsync(ct)).Select(SignalService.MapToDto).ToList());

    [HttpGet("filtered")]
    public async Task<ActionResult<SignalPagedResponseDto>> GetFilteredSignals(
        [FromQuery] SignalQuery query, CancellationToken ct)
    {
        try {
            query.EnsureValid();
            return Ok(await signalService.GetFilteredSignalsAsync(query, ct));
        }
        catch (ValidationException ex) { return BadRequest(new { error = ex.Message }); }
    }
}
