using backend_service.Controllers;
using backend_service.Services;
using Microsoft.AspNetCore.Hosting.Server;
using Microsoft.AspNetCore.Hosting.Server.Features;
using Microsoft.Extensions.FileProviders;
using MongoDB.Bson;
using MongoDB.Driver;

// Test-only host: no application settings, provider clients, credentials or Atlas fallback.
if (args.Length != 3) throw new InvalidOperationException("Explicit test URI, run ID and built web directory required");
var uri = new MongoUrl(args[0]);
if (!args[0].StartsWith("mongodb://127.0.0.1:", StringComparison.Ordinal) || uri.Servers.Count() != 1 ||
    uri.Server.Host != "127.0.0.1" || uri.Username is not null || uri.DirectConnection != true ||
    uri.ReplicaSetName != "cryptobot-a03" || uri.DatabaseName != "cryptobot_test_a03_" + args[1] ||
    !System.Text.RegularExpressions.Regex.IsMatch(args[1], "^[a-f0-9]{12}$"))
    throw new InvalidOperationException("Only the owned A03 replica set is allowed");
var client = new MongoClient(args[0]);
var db = client.GetDatabase(uri.DatabaseName);
var marker = await db.GetCollection<BsonDocument>("__test_guard").Find(new BsonDocument("_id", "a03")).SingleOrDefaultAsync();
if (marker is null || marker["runId"] != args[1]) throw new InvalidOperationException("Missing ownership marker");
var disabled = new ContractSignalController(new ContractSignalService(db, TimeProvider.System, enabled: false));
var disabledResult = await disabled.Filtered(new backend_service.Models.SignalQuery(), CancellationToken.None);
if (disabledResult.Result is not Microsoft.AspNetCore.Mvc.ObjectResult { StatusCode: 503 })
    throw new InvalidOperationException("Disabled reader must return 503");
var builder = WebApplication.CreateBuilder(new WebApplicationOptions { Args = [] });
builder.Configuration.Sources.Clear();
builder.Configuration.AddInMemoryCollection();
builder.Logging.ClearProviders();
builder.WebHost.UseUrls("http://127.0.0.1:0");
builder.Services.AddSingleton(new ContractSignalService(db, TimeProvider.System, enabled: true));
builder.Services.AddSingleton(new SignalService(db.GetCollection<Signal>("signals"), TimeProvider.System));
builder.Services.AddControllers().AddApplicationPart(typeof(ContractSignalController).Assembly);
var app = builder.Build();
app.Use(async (context, next) => {
    if (context.Request.Path.StartsWithSegments("/api/metrics")) { context.Response.StatusCode = 503; return; }
    await next();
});
var files = new PhysicalFileProvider(Path.GetFullPath(args[2]));
app.UseDefaultFiles(new DefaultFilesOptions { FileProvider = files });
app.UseStaticFiles(new StaticFileOptions { FileProvider = files });
app.MapControllers();
app.MapFallbackToFile("index.html", new StaticFileOptions { FileProvider = files });
await app.StartAsync();
Console.WriteLine("A14_URL=" + app.Services.GetRequiredService<IServer>().Features.Get<IServerAddressesFeature>()!.Addresses.Single());
await app.WaitForShutdownAsync();
