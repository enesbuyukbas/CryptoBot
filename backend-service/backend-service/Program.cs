using backend_service.Models;
using backend_service.Services;
using backend_service.Services.Providers;   // Provider DI
using Microsoft.Extensions.Caching.Memory;  // MemoryCache DI

var builder = WebApplication.CreateBuilder(args);

// CORS
var allowedOrigins = builder.Configuration
    .GetSection("Cors:AllowedOrigins")
    .Get<string[]>() ?? Array.Empty<string>();

if (builder.Configuration.GetValue<bool>("Hosting:RequireConfiguration"))
{
    if (string.IsNullOrWhiteSpace(builder.Configuration["MongoDB:ConnectionString"]))
        throw new InvalidOperationException("MongoDB connection must be supplied through hosting secrets.");
    if (allowedOrigins.Length == 0 || allowedOrigins.Any(origin =>
        !Uri.TryCreate(origin, UriKind.Absolute, out var uri) || uri.Scheme != "https" ||
        !string.IsNullOrEmpty(uri.UserInfo) || origin != uri.GetLeftPart(UriPartial.Authority)))
        throw new InvalidOperationException("Configure exact HTTPS frontend origins for hosting CORS.");
}

builder.Services.AddCors(options =>
{
    options.AddPolicy("AllowAngularApp",
        policy => policy
            .WithOrigins(allowedOrigins)
            .AllowAnyHeader()
            .AllowAnyMethod());
            // Add .AllowCredentials() only if the frontend sends cookies or
            // Authorization headers in cross-origin requests (e.g. cookie-based auth).
});

// MongoDB Ayarlar�n� Konfig�rasyon Dosyas�ndan Y�kle
builder.Services.Configure<MongoDBSettings>(
    builder.Configuration.GetSection("MongoDB"));

builder.Services.AddSingleton<ContractSignalService>();
builder.Services.AddSingleton<IBistAnalysisReader, BistAnalysisReader>();
builder.Services.AddSingleton<SignalService>(); // SignalService'i servislere ekle



//Fear & Greed provider'ı için HttpClient DI
builder.Services.AddHttpClient<IFngClient, AlternativeMeFngClient>(c =>
{
    c.BaseAddress = new Uri("https://api.alternative.me/");
    c.Timeout = TimeSpan.FromSeconds(10);
});

//Market Cap için CoinGecko client DI
builder.Services.AddHttpClient<IGlobalMarketClient, CoinGeckoGlobalClient>(c =>
{
    c.BaseAddress = new Uri("https://api.coingecko.com/api/v3/");
    c.Timeout = TimeSpan.FromSeconds(10);
    c.DefaultRequestHeaders.UserAgent.ParseAdd("CryptoBot/1.0 (+https://localhost)");
});

//Altseason provider'ı için HttpClient DI
builder.Services.AddHttpClient<IAltseasonClient, CoingeckoAltseasonClient>(c =>
{
    c.BaseAddress = new Uri("https://api.coingecko.com/api/v3/");
    c.Timeout = TimeSpan.FromSeconds(30);
    c.DefaultRequestHeaders.UserAgent.ParseAdd("CryptoBot/1.0 (+https://localhost)");
});

builder.Services.AddSingleton<TimeProvider>(TimeProvider.System);
builder.Services.AddSingleton<MetricCache>();
builder.Services.AddSingleton<BistMarketOverview>();
builder.Services.AddHttpClient("GoldSpot", c =>
{
    c.BaseAddress = new Uri("https://api.gold-api.com/");
    c.Timeout = TimeSpan.FromSeconds(12);
});
builder.Services.AddHttpClient("BistIndices", c =>
{
    c.BaseAddress = new Uri("https://query1.finance.yahoo.com/");
    c.Timeout = TimeSpan.FromSeconds(12);
    c.DefaultRequestHeaders.UserAgent.ParseAdd("Mozilla/5.0 (compatible; TrendiePilot/1.0)");
});
builder.Services.AddHttpClient<IAverageRsiClient, BinanceAverageRsiClient>(c =>
{
    c.BaseAddress = new Uri("https://api.binance.com/");
    c.Timeout = TimeSpan.FromSeconds(30);
    c.DefaultRequestVersion = new Version(2,0);
    c.DefaultVersionPolicy = HttpVersionPolicy.RequestVersionOrHigher;
    c.DefaultRequestHeaders.UserAgent.ParseAdd("CryptoBot/1.0 (+https://localhost)");
    c.DefaultRequestHeaders.AcceptEncoding.ParseAdd("gzip");
})
.ConfigurePrimaryHttpMessageHandler(() => new SocketsHttpHandler
{
    AutomaticDecompression = System.Net.DecompressionMethods.GZip | System.Net.DecompressionMethods.Deflate,
    PooledConnectionLifetime = TimeSpan.FromMinutes(10),
    MaxConnectionsPerServer = 10
});


builder.Services.AddMemoryCache(); // MemoryCache servisi DI

builder.Services.AddSingleton<MongoHealthCheck>();
builder.Services.AddHealthChecks()
    .AddCheck<MongoHealthCheck>("mongodb");

// Add services to the container.

builder.Services.AddControllers();
// Learn more about configuring Swagger/OpenAPI at https://aka.ms/aspnetcore/swashbuckle
builder.Services.AddEndpointsApiExplorer();
builder.Services.AddSwaggerGen();

var app = builder.Build();

app.UseCors("AllowAngularApp"); // CORS Politikas�n� Etkinle�tir

// Configure the HTTP request pipeline.
if (app.Environment.IsDevelopment())
{
    app.UseSwagger();
    app.UseSwaggerUI();
}

// Managed hosting terminates TLS at its edge; containers receive HTTP.
// Keep redirection enabled elsewhere, without trusting arbitrary proxy headers.
if (builder.Configuration.GetValue("Hosting:HttpsRedirect", true))
    app.UseHttpsRedirection();

app.UseAuthorization();

app.MapControllers();

// Liveness must not restart the process during a temporary database outage.
app.MapGet("/health/live", () => Results.Ok(new { status = "Healthy" }));

app.MapHealthChecks("/health", new Microsoft.AspNetCore.Diagnostics.HealthChecks.HealthCheckOptions
{
    ResponseWriter = async (ctx, report) =>
    {
        ctx.Response.ContentType = "application/json";
        await ctx.Response.WriteAsync(
            System.Text.Json.JsonSerializer.Serialize(new
            {
                status = report.Status.ToString(),
                checks = report.Entries.Select(e => new
                {
                    name = e.Key,
                    status = e.Value.Status.ToString(),
                    description = e.Value.Description
                })
            }));
    }
});

app.Run();
