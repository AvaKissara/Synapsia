using Microsoft.EntityFrameworkCore;
using Microsoft.AspNetCore.Http.Features;

var builder = WebApplication.CreateBuilder(args);
builder.WebHost.ConfigureKestrel(options => options.Limits.MaxRequestBodySize = 53_477_376);
builder.Services.Configure<FormOptions>(options => options.MultipartBodyLengthLimit = 53_477_376);
var workerEnabled = builder.Configuration.GetValue<bool>("ExperimentalWorker:Enabled");
var workerSecret = builder.Configuration["ExperimentalWorker:Secret"];

// Explicit opt-in; disabled until the experimental relay is qualified.
if (builder.Configuration.GetValue<bool>("ExperimentalRelay:Enabled"))
{
    var postgres = builder.Configuration["ExperimentalRelay:Postgres"]
        ?? throw new InvalidOperationException("ExperimentalRelay:Postgres is required.");
    var broker = builder.Configuration["ExperimentalRelay:Broker"]
        ?? throw new InvalidOperationException("ExperimentalRelay:Broker is required.");
    var queue = builder.Configuration["ExperimentalRelay:Queue"]
        ?? throw new InvalidOperationException("ExperimentalRelay:Queue is required.");
    if (string.IsNullOrWhiteSpace(postgres) || string.IsNullOrWhiteSpace(broker) || string.IsNullOrWhiteSpace(queue))
        throw new InvalidOperationException("Experimental relay configuration cannot be empty.");
    builder.Services.AddDbContext<Synapsia.Infrastructure.Admission.AdmissionContext>(options => options.UseNpgsql(postgres));
    builder.Services.AddSingleton(new Synapsia.Api.ExperimentalRelaySettings(broker, queue));
    builder.Services.AddHostedService<Synapsia.Api.ExperimentalOutboxRelay>();
}
if (workerEnabled)
{
    var postgres = builder.Configuration["ExperimentalWorker:Postgres"];
    if (string.IsNullOrWhiteSpace(postgres) || string.IsNullOrEmpty(workerSecret) || System.Text.Encoding.UTF8.GetByteCount(workerSecret) < 32)
        throw new InvalidOperationException("Experimental worker configuration requires PostgreSQL and a secret of at least 32 UTF-8 bytes.");
    if (builder.Configuration.GetValue<bool>("ExperimentalRelay:Enabled"))
    {
        if (!string.Equals(postgres, builder.Configuration["ExperimentalRelay:Postgres"], StringComparison.Ordinal))
            throw new InvalidOperationException("Experimental worker and relay require the same internal database configuration.");
    }
    else builder.Services.AddDbContext<Synapsia.Infrastructure.Admission.AdmissionContext>(options => options.UseNpgsql(postgres));
}
var app = builder.Build();

app.MapGet("/health/live", () => Results.Ok(new { status = "alive" }));
Synapsia.Api.LocalCsvImport.Map(app);
Synapsia.Api.LocalTargetDiscovery.Map(app);
if (workerEnabled)
    Synapsia.Api.ExperimentalWorkerEndpoint.Map(app, workerSecret!);

app.Run();
