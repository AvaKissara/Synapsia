using System.Text.Json;
using Microsoft.EntityFrameworkCore;
using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.Hosting;
using RabbitMQ.Client;
using Synapsia.Api;
using Synapsia.Application.Admission;
using Synapsia.Infrastructure.Admission;
using Testcontainers.PostgreSql;
using Testcontainers.RabbitMq;

static void Check(bool condition, string message)
{
    if (!condition) throw new InvalidOperationException(message);
    Console.WriteLine("OK " + message);
}

try
{
    using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(120));
    await using var postgres = new PostgreSqlBuilder().WithImage("postgres:18.4").Build();
    await using var rabbit = new RabbitMqBuilder().WithImage("rabbitmq:4.4.1").Build();
    await postgres.StartAsync(timeout.Token);
    await rabbit.StartAsync(timeout.Token);
    var dbOptions = new DbContextOptionsBuilder<AdmissionContext>().UseNpgsql(postgres.GetConnectionString()).Options;
    AdmissionContext Db() => new(dbOptions);
    await using (var setup = Db())
    {
        Check(await setup.Database.EnsureCreatedAsync(timeout.Token), "Schéma expérimental initialisé");
        setup.Slots.Add(new GlobalSlot { Id = 1 });
        setup.Approvals.Add(new Approval { OrganizationId = "org", Id = "approval", RevisionId = "revision" });
        await setup.SaveChangesAsync(timeout.Token);
    }
    AdmissionResult admission;
    await using (var context = Db())
        admission = await new PostgresAdmissionService(context).AdmitAsync(new("org", "request", "revision", "approval"), timeout.Token);
    Check(admission.Outcome == AdmissionOutcome.Accepted, "Admission et outbox persistées");
    OutboxEvent entry;
    await using (var context = Db()) entry = await context.Outbox.AsNoTracking().SingleAsync(timeout.Token);
    var factory = new ConnectionFactory { Uri = new Uri(rabbit.GetConnectionString()), AutomaticRecoveryEnabled = false };
    await using var connection = await factory.CreateConnectionAsync(timeout.Token);
    await using var channel = await connection.CreateChannelAsync(cancellationToken: timeout.Token);
    var queue = "synapsia.hosted." + Guid.NewGuid().ToString("N");
    await channel.QueueDeclareAsync(queue, durable: true, exclusive: false, autoDelete: false, cancellationToken: timeout.Token);

    using var host = Host.CreateDefaultBuilder().ConfigureServices((_, services) =>
    {
        services.AddDbContext<AdmissionContext>(options => options.UseNpgsql(postgres.GetConnectionString()));
        services.AddSingleton(new ExperimentalRelaySettings(rabbit.GetConnectionString(), queue));
        services.AddHostedService<ExperimentalOutboxRelay>();
    }).Build();
    await host.StartAsync(timeout.Token);
    try
    {
        while (true)
        {
            timeout.Token.ThrowIfCancellationRequested();
            await using var observer = Db();
            var status = await observer.Outbox.AsNoTracking().SingleAsync(x => x.Id == entry.Id, timeout.Token);
            if (status.Status == "confirmed")
            {
                Check(status.RelayGeneration == 1 && !string.IsNullOrEmpty(status.RelayOwner), "Réservation et confirmation persistées par le service hébergé");
                break;
            }
            await Task.Delay(100, timeout.Token);
        }
        var delivery = await channel.BasicGetAsync(queue, autoAck: false, cancellationToken: timeout.Token);
        Check(delivery is not null && delivery.BasicProperties.MessageId == entry.Id.ToString(), "File attendue : identifiant de l'événement d'admission");
        using (var body = JsonDocument.Parse(delivery!.Body))
            Check(body.RootElement.GetProperty("eventId").GetGuid() == entry.Id && body.RootElement.GetProperty("executionId").GetGuid() == admission.ExecutionId,
                "Message conforme aux identités persistées");
        await channel.BasicAckAsync(delivery!.DeliveryTag, multiple: false, cancellationToken: timeout.Token);
    }
    finally
    {
        using var stopTimeout = new CancellationTokenSource(TimeSpan.FromSeconds(10));
        await host.StopAsync(stopTimeout.Token);
    }
    Check(await channel.BasicGetAsync(queue, autoAck: false, cancellationToken: timeout.Token) is null, "Service arrêté sans livraison supplémentaire");
    Console.WriteLine("CAS — Message non routé et reprise explicite");
    await FailureProbe.Run(postgres.GetConnectionString(), rabbit.GetConnectionString(), queue, channel, false, timeout.Token);
    Console.WriteLine("CAS — Confirmation perdue et reprise explicite");
    await FailureProbe.Run(postgres.GetConnectionString(), rabbit.GetConnectionString(), queue, channel, true, timeout.Token);
    Console.WriteLine("Relais hébergé expérimental ; déduplication, récupération automatique et sécurité produit non qualifiées.");
    return 0;
}
catch (Exception error)
{
    Console.Error.WriteLine($"ÉCHEC / NON CONCLUANT : {error.GetType().Name} : {error.Message}");
    return 1;
}
