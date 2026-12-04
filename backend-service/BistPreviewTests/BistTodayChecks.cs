using backend_service.Controllers;
using backend_service.Models;
using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Mvc;
using Microsoft.Extensions.Configuration;
using Microsoft.Extensions.Options;
using System.Text.Json;

static class BistTodayChecks
{
    sealed class Clock : TimeProvider { public DateTimeOffset Now = DateTimeOffset.Parse("2026-12-04T20:59:59Z"); public override DateTimeOffset GetUtcNow()=>Now; }
    public static async Task Run(string content, string directory)
    {
        var path=Path.Combine(directory,"bist-today-preview.json");
        var clock=new Clock(); var count=0;
        void Check(bool value) { if (!value) throw new Exception("BIST today check failed"); count++; }
        var config=new ConfigurationBuilder().AddInMemoryCollection(new Dictionary<string,string?> { ["Bist:UseLocalTodayPreview"]="true" }).Build();
        var api=new BistTodayController(Options.Create(new MongoDBSettings {EnableBistAnalysisReads=true,ConnectionString="invalid-never-connect"}),clock,
            new PreviewEnvironment {ContentRootPath=content,EnvironmentName="Development"},config) {ControllerContext=new ControllerContext {HttpContext=new DefaultHttpContext()}};
        object Row(string key="THYAO:BUY")=>new {symbol="THYAO",todayKey=key,candidate=new {direction="BUY"},basisTimeframe="1h",publishable=false,latestStatus="continuing",firstSeenAt="2026-12-04T09:00:00Z"};
        object Data(object[] rows)=>new {schema="bist-equity-today-v1",venue="bist",market="equity",currency="TRY",day="2026-12-04",rows};
        try {
            await File.WriteAllTextAsync(path,JsonSerializer.Serialize(Data([Row()])));
            var result=await api.Get(default) as OkObjectResult;
            Check(result is not null);
            var data=JsonSerializer.SerializeToElement(result!.Value);
            Check(data.GetProperty("rows").GetArrayLength()==1 && data.GetProperty("preview").GetBoolean());
            Check(api.Response.Headers.CacheControl=="no-store");
            Check(!BistTodayController.Valid(JsonSerializer.SerializeToElement(Data([Row(),Row()])),"2026-12-04"));
            Check(!BistTodayController.Valid(JsonSerializer.SerializeToElement(Data([Row("THYAO:SELL")])),"2026-12-04"));
            clock.Now=clock.Now.AddSeconds(1);
            result=await api.Get(default) as OkObjectResult;
            data=JsonSerializer.SerializeToElement(result!.Value);
            Check(data.GetProperty("day").GetString()=="2026-12-05" && data.GetProperty("rows").GetArrayLength()==0);
            Console.WriteLine($"{count} BIST daily API assertions passed; local fixtures only.");
        } finally {if(File.Exists(path)) File.Delete(path);}
    }
}
