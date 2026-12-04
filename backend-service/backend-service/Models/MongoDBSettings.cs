namespace backend_service.Models
{
    public class MongoDBSettings
    {
        public bool EnableContractReads { get; set; } = false;
        public bool EnableBistAnalysisReads { get; set; } = false;
        public string ConnectionString { get; set; } = null!;
        public string DatabaseName { get; set; } = null!;
        public string SignalsCollection { get; set; } = null!;
    }
}
