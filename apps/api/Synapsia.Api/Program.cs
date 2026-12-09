using Microsoft.EntityFrameworkCore;

var builder = WebApplication.CreateBuilder(args);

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
var app = builder.Build();

app.MapGet("/health/live", () => Results.Ok(new { status = "alive" }));

app.Run();
