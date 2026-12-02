using System.ComponentModel.DataAnnotations;

namespace backend_service.Models;

public class SignalPageQuery : IValidatableObject
{
    [Range(1, int.MaxValue)]
    public int Page { get; set; } = 1;
    [Range(1, 1000)]
    public int PageSize { get; set; } = 25;
    public virtual IEnumerable<ValidationResult> Validate(ValidationContext validationContext)
    {
        if (Page > 0 && PageSize > 0 && (long)(Page - 1) * PageSize > int.MaxValue)
            yield return new ValidationResult("Page offset exceeds the supported range.", [nameof(Page)]);
    }
    public void EnsureValid()
    {
        Validator.ValidateObject(this, new ValidationContext(this), validateAllProperties: true);
    }
}

public sealed class SignalQuery : SignalPageQuery
{
    [Required, RegularExpression("^(spot|usdt_perpetual)$")]
    public string Market { get; set; } = "spot";
    [Required, RegularExpression("^(15m|1h|4h|1d)$")]
    public string Timeframe { get; set; } = "15m";
    [StringLength(64)]
    public string? Symbol { get; set; }
    [RegularExpression("^(BUY|SELL)$")]
    public string? Direction { get; set; }
    [Range(0, 100)]
    public int? MinStrength { get; set; }
    [RegularExpression("^(open|closed)$")]
    public string? Status { get; set; }
    public string? SearchSymbol => string.IsNullOrWhiteSpace(Symbol) ? null : Symbol.Trim();

    // Control characters have no meaningful role in a symbol search; punctuation stays literal.
    public override IEnumerable<ValidationResult> Validate(ValidationContext validationContext)
    {
        foreach (var result in base.Validate(validationContext)) yield return result;
        if (Symbol?.Any(char.IsControl) == true)
            yield return new ValidationResult("Symbol must not contain control characters.", [nameof(Symbol)]);
    }
}
