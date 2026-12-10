using System.Text.Json;
using Microsoft.EntityFrameworkCore;
using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.Hosting;
using Microsoft.Extensions.Logging;
using RabbitMQ.Client;
using Synapsia.Api;
using Synapsia.Infrastructure.Admission;

static class FailureProbe
{
    private static void Check(bool condition, string message)
    {
        if (!condition) throw new InvalidOperationException(message);
        Console.WriteLine("OK " + message);
    }

    public static async Task Run(string postgres, string broker, string queue, IChannel observerChannel, bool lostConfirm, CancellationToken token)
    {
        var dbOptions = new DbContextOptionsBuilder<AdmissionContext>().UseNpgsql(postgres).Options;
        AdmissionContext Db() => new(dbOptions);
        var eventId = Guid.NewGuid();
        var executionId = Guid.NewGuid();
        await using (var setup = Db())
        {
            setup.Outbox.Add(new OutboxEvent { Id = eventId, ExecutionId = executionId, EventType = "admission.accepted", Status = "pending" });
            await setup.SaveChangesAsync(token);
        }

        var endpoint = new Uri(broker);
        await using var proxy = lostConfirm ? new ConfirmProxy(endpoint.Host, endpoint.Port) : null;
        var relayBroker = lostConfirm ? new UriBuilder(endpoint) { Host = "127.0.0.1", Port = proxy!.Port }.Uri.ToString() : broker;
        var relayQueue = lostConfirm ? queue : queue + ".missing";
        var logs = new FailureLogProvider();
        using var host = Host.CreateDefaultBuilder().ConfigureLogging(logging =>
        {
            logging.ClearProviders();
            logging.AddProvider(logs);
        }).ConfigureServices((_, services) =>
        {
            services.AddDbContext<AdmissionContext>(options => options.UseNpgsql(postgres));
            services.AddSingleton(new ExperimentalRelaySettings(relayBroker, relayQueue));
            services.AddHostedService<ExperimentalOutboxRelay>();
        }).Build();
        await host.StartAsync(token);
        try
        {
            if (lostConfirm)
            {
                await proxy!.Intercepted.WaitAsync(token);
                Check(true, "Confirmation AMQP interceptée avant réception par le service hébergé");
            }
            var failure = await logs.Failure.Task.WaitAsync(token);
            if (!lostConfirm) Check(failure.Contains("Publish", StringComparison.Ordinal), "Le relais observe le retour du message non routé");
            else Check(true, "Le relais constate l'échec de publication");
        }
        finally
        {
            using var stopTimeout = new CancellationTokenSource(TimeSpan.FromSeconds(10));
            await host.StopAsync(stopTimeout.Token);
        }
        Check(true, "Arrêt du service hébergé confirmé avant reprise");

        OutboxReservation previous;
        await using (var observer = Db())
        {
            var row = await observer.Outbox.AsNoTracking().SingleAsync(x => x.Id == eventId, token);
            Check(row.Status == "in_flight" && row.RelayOwner is not null && row.RelayGeneration == 1,
                "Réservation non confirmée conservée après l'échec");
            previous = new(row.Id, row.ExecutionId, row.RelayOwner!, row.RelayGeneration);
        }
        await using (var recovery = Db())
            Check(await new OutboxReservations(recovery).RequeueAfterConfirmedOwnerExitAsync(previous, token),
                "Remise en attente explicite après arrêt confirmé");
        OutboxReservation? next;
        await using (var recovery = Db()) next = await new OutboxReservations(recovery).TryReserveAsync(eventId, "recovery", token);
        Check(next is not null && next.Generation == 2, "Réservation de reprise en génération 2");
        await using (var stale = Db())
            Check(!await new OutboxReservations(stale).MarkConfirmedAsync(previous, token), "Ancienne génération refusée");

        // The probe explicitly republishes only after confirming the old host has stopped.
        var factory = new ConnectionFactory { Uri = endpoint, AutomaticRecoveryEnabled = false };
        await using (var connection = await factory.CreateConnectionAsync(token))
        await using (var channel = await connection.CreateChannelAsync(new CreateChannelOptions(true, true), token))
        {
            var payload = JsonSerializer.SerializeToUtf8Bytes(new { eventId, executionId });
            await channel.BasicPublishAsync("", queue, true,
                new BasicProperties { MessageId = eventId.ToString(), Persistent = true }, payload, token);
        }
        await using (var recovery = Db())
            Check(await new OutboxReservations(recovery).MarkConfirmedAsync(next!, token), "Reprise confirmée enregistrée");

        var expected = lostConfirm ? 2 : 1;
        for (var i = 0; i < expected; i++)
        {
            var delivery = await observerChannel.BasicGetAsync(queue, autoAck: false, cancellationToken: token);
            Check(delivery is not null && delivery.BasicProperties.MessageId == eventId.ToString(), "Livraison avec identifiant stable");
            using (var body = JsonDocument.Parse(delivery!.Body))
                Check(body.RootElement.GetProperty("eventId").GetGuid() == eventId && body.RootElement.GetProperty("executionId").GetGuid() == executionId,
                    "Contenu de la livraison conforme");
            await observerChannel.BasicAckAsync(delivery!.DeliveryTag, multiple: false, cancellationToken: token);
        }
        Check(await observerChannel.BasicGetAsync(queue, autoAck: false, cancellationToken: token) is null, "Aucune autre livraison dans la file");
    }
}

sealed class FailureLogProvider : ILoggerProvider
{
    public TaskCompletionSource<string> Failure { get; } = new(TaskCreationOptions.RunContinuationsAsynchronously);
    public ILogger CreateLogger(string categoryName) => new FailureLogger(Failure);
    public void Dispose() { }

    private sealed class FailureLogger(TaskCompletionSource<string> failure) : ILogger
    {
        public IDisposable? BeginScope<TState>(TState state) where TState : notnull => null;
        public bool IsEnabled(LogLevel logLevel) => logLevel >= LogLevel.Warning;
        public void Log<TState>(LogLevel level, EventId eventId, TState state, Exception? exception, Func<TState, Exception?, string> formatter)
        {
            var message = formatter(state, exception);
            if (level >= LogLevel.Warning && message.StartsWith("Experimental relay iteration failed:", StringComparison.Ordinal))
                failure.TrySetResult(message);
        }
    }
}
