using backend_service.Controllers;
using Microsoft.AspNetCore.Hosting;
using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Mvc;
using Microsoft.Extensions.FileProviders;
using System.Text.Json;

if (args.Contains("--storage-http")) {
    await BistStorageHttpChecks.Run();
    return;
}

// Local files only; no settings, Mongo clients, environment credentials or network.
var root = Path.Combine(Path.GetTempPath(), "bist-preview-test-" + Guid.NewGuid().ToString("N"));
var content = Path.Combine(root, "backend-service", "backend-service");
var snapshots = Path.Combine(root, "docs", "agent");
Directory.CreateDirectory(content);
Directory.CreateDirectory(snapshots);
var path = Path.Combine(snapshots, "bist-equity-dashboard.json");
var environment = new PreviewEnvironment {ContentRootPath=content, EnvironmentName="Development"};
var controller = new BistPreviewController(environment) {
    ControllerContext = new ControllerContext { HttpContext = new DefaultHttpContext() }
};
var passed = 0;
void Check(bool value) { if (!value) throw new Exception("BIST preview assertion failed"); passed++; }
try {
    Check(await controller.Get(default) is NotFoundObjectResult);
    var snapshot = new {schema="bist-equity-snapshot-v1", venue="bist", market="equity", currency="TRY", basisTimeframe="1h", live=false, rows=Array.Empty<object>()};
    await File.WriteAllTextAsync(path, JsonSerializer.Serialize(snapshot));
    Check(await controller.Get(default) is OkObjectResult);
    Check(controller.Response.Headers.CacheControl == "no-store");
    environment.EnvironmentName = "Production";
    Check(await controller.Get(default) is NotFoundResult);
    environment.EnvironmentName = "Development";
    await File.WriteAllTextAsync(path, JsonSerializer.Serialize(new {schema=snapshot.schema, venue="bist", market="equity", currency="TRY", basisTimeframe="15m", live=false}));
    Check(await controller.Get(default) is UnprocessableEntityObjectResult);
    await File.WriteAllTextAsync(path, JsonSerializer.Serialize(new {schema=snapshot.schema, venue="binance", market="spot", currency="USDT", live=true}));
    Check(await controller.Get(default) is UnprocessableEntityObjectResult);
    await File.WriteAllTextAsync(path, "{}");
    Check(await controller.Get(default) is UnprocessableEntityObjectResult);
    await File.WriteAllTextAsync(path, "broken json");
    Check(await controller.Get(default) is UnprocessableEntityObjectResult);
    Console.WriteLine($"{passed} BIST preview assertions passed; no live services used.");
    await BistStorageReaderChecks.Run();
    await BistTodayChecks.Run(content, snapshots);
} finally {
    if (File.Exists(path)) File.Delete(path);
    Directory.Delete(snapshots); Directory.Delete(Path.GetDirectoryName(snapshots)!);
    Directory.Delete(content); Directory.Delete(Path.GetDirectoryName(content)!); Directory.Delete(root);
}

sealed class PreviewEnvironment : IWebHostEnvironment {
    public string EnvironmentName {get;set;} = "Development";
    public string ApplicationName {get;set;} = "BistPreviewTests";
    public string ContentRootPath {get;set;} = "";
    public IFileProvider ContentRootFileProvider {get;set;} = new NullFileProvider();
    public string WebRootPath {get;set;} = "";
    public IFileProvider WebRootFileProvider {get;set;} = new NullFileProvider();
}
