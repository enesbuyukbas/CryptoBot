using backend_service.Models;
using backend_service.Services;
using Microsoft.AspNetCore.Mvc;
using System.ComponentModel.DataAnnotations;

namespace backend_service.Controllers;

[ApiController]
[Route("api/v1/signals")]
public sealed class ContractSignalController(ContractSignalService service) : ControllerBase
{
    [HttpGet("filtered")]
    public Task<ActionResult<SignalPagedResponseDto>> Filtered([FromQuery] SignalQuery query, CancellationToken ct)
        => Read(query, false, ct);
    [HttpGet("legacy")]
    public Task<ActionResult<SignalPagedResponseDto>> Legacy([FromQuery] SignalQuery query, CancellationToken ct)
        => Read(query, true, ct);
    private async Task<ActionResult<SignalPagedResponseDto>> Read(SignalQuery query, bool legacy, CancellationToken ct)
    {
        if (!service.Enabled) return StatusCode(503, new { error = "Contract reader is not activated." });
        try { query.EnsureValid(); }
        catch (ValidationException ex) { return BadRequest(new { error = ex.Message }); }
        return Ok(await service.Query(query, legacy, ct: ct));
    }
    [HttpGet]
    public async Task<ActionResult<List<SignalResponseDto>>> All([FromQuery] SignalQuery query, CancellationToken ct)
    {
        if (!service.Enabled) return StatusCode(503);
        try { query.EnsureValid(); } catch (ValidationException ex) { return BadRequest(new { error = ex.Message }); }
        return Ok((await service.Query(query, ct: ct)).Items);
    }
    [HttpGet("top")]
    public async Task<ActionResult<List<SignalResponseDto>>> Top([FromQuery] SignalQuery query, CancellationToken ct)
    {
        if (!service.Enabled) return StatusCode(503);
        try { query.EnsureValid(); } catch (ValidationException ex) { return BadRequest(new { error = ex.Message }); }
        return Ok((await service.Query(query, top: true, ct: ct)).Items);
    }
}
