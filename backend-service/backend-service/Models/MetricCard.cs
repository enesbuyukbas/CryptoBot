namespace backend_service.Models;

public sealed record MetricCard
{
    public required string Key { get; init; }
    public required string Label { get; init; }
    public required decimal Value { get; init; }
    public string? Unit { get; init; }
    public decimal? Change24h { get; init; }
    public required string Source { get; init; }
    public required string MethodologyVersion { get; init; }
    public required string Period { get; init; }
    public DateTimeOffset? AsOf { get; init; }
    // Compatibility alias: unknown observation time must remain unknown.
    public DateTimeOffset? UpdatedAt => AsOf;
    public DateTimeOffset FetchedAt { get; init; }
    public DateTimeOffset FreshUntil { get; init; }
    public DateTimeOffset ExpiresAt { get; init; }
    public bool Stale { get; init; }
    public int SampleCount { get; init; }
    public int ExpectedCount { get; init; }
    public string? Classification { get; init; }
}
