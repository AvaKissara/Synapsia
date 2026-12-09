using System.Text.Json;
using Microsoft.EntityFrameworkCore;
using RabbitMQ.Client;
using RabbitMQ.Client.Exceptions;
using Synapsia.Infrastructure.Admission;
using Testcontainers.PostgreSql;
using Testcontainers.RabbitMq;

static void Check(bool condition, string message)
{
    if (!condition) throw new InvalidOperationException(message);
    Console.WriteLine($"OK {message}");
}

try
{
    using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(120));
    await using var postgres = new PostgreSqlBuilder().WithImage("postgres:18.4").Build();
    await using var rabbit = new RabbitMqBuilder().WithImage("rabbitmq:4.4.1").Build();
    await postgres.StartAsync(timeout.Token);
    await rabbit.StartAsync(timeout.Token);
    var options = new DbContextOptionsBuilder<AdmissionContext>().UseNpgsql(postgres.GetConnectionString()).Options;
    AdmissionContext Db() => new(options);
    var routed = Guid.NewGuid();
    var unrouted = Guid.NewGuid();
    await using (var setup = Db())
    {
        Check(await setup.Database.EnsureCreatedAsync(timeout.Token), "Schéma synthétique créé");
        setup.Outbox.AddRange(
            new OutboxEvent { Id = routed, ExecutionId = Guid.NewGuid(), EventType = "admission.accepted", Status = "pending" },
            new OutboxEvent { Id = unrouted, ExecutionId = Guid.NewGuid(), EventType = "admission.accepted", Status = "pending" });
        await setup.SaveChangesAsync(timeout.Token);
    }

    var factory = new ConnectionFactory { Uri = new Uri(rabbit.GetConnectionString()), AutomaticRecoveryEnabled = false };
    await using var connection = await factory.CreateConnectionAsync(timeout.Token);
    var channelOptions = new CreateChannelOptions(publisherConfirmationsEnabled: true, publisherConfirmationTrackingEnabled: true);
    await using var channel = await connection.CreateChannelAsync(channelOptions, timeout.Token);
    var queueName = "synapsia.probe." + Guid.NewGuid().ToString("N");
    await channel.QueueDeclareAsync(queueName, durable: true, exclusive: false, autoDelete: false, cancellationToken: timeout.Token);

    // This serial probe deliberately does not implement reservation or concurrent relays.
    async Task Publish(Guid id, string route)
    {
        OutboxEvent entry;
        await using (var read = Db())
            entry = await read.Outbox.AsNoTracking().SingleAsync(x => x.Id == id && x.Status == "pending", timeout.Token);
        var body = JsonSerializer.SerializeToUtf8Bytes(new { eventId = entry.Id, executionId = entry.ExecutionId });
        var properties = new BasicProperties { MessageId = entry.Id.ToString(), ContentType = "application/json", Persistent = true };
        await channel.BasicPublishAsync(exchange: "", routingKey: route, mandatory: true,
            basicProperties: properties, body: body, cancellationToken: timeout.Token);
        await using var update = Db();
        var count = await update.Outbox.Where(x => x.Id == id && x.Status == "pending")
            .ExecuteUpdateAsync(setters => setters.SetProperty(x => x.Status, "confirmed"), timeout.Token);
        Check(count == 1, "Confirmation enregistrée dans l'outbox");
    }

    Console.WriteLine("CAS — Publication routée et confirmée");
    await Publish(routed, queueName);
    var message = await channel.BasicGetAsync(queueName, autoAck: false, cancellationToken: timeout.Token);
    Check(message is not null && message.BasicProperties.MessageId == routed.ToString(), "La file attendue reçoit l'identifiant stable");
    using (var payload = JsonDocument.Parse(message!.Body))
        Check(payload.RootElement.GetProperty("eventId").GetGuid() == routed, "Le contenu contient l'identifiant attendu");
    await channel.BasicAckAsync(message!.DeliveryTag, multiple: false, cancellationToken: timeout.Token);

    Console.WriteLine("CAS — Message obligatoire sans route");
    var returned = false;
    try { await Publish(unrouted, queueName + ".missing"); }
    catch (PublishException error) when (error.IsReturn) { returned = true; }
    Check(returned, "Le client signale le retour du message non routé");
    await using (var observer = Db())
    {
        Check((await observer.Outbox.AsNoTracking().SingleAsync(x => x.Id == routed, timeout.Token)).Status == "confirmed"
              && (await observer.Outbox.AsNoTracking().SingleAsync(x => x.Id == unrouted, timeout.Token)).Status == "pending",
              "Le message non routé reste en attente");
    }
    Check(await channel.BasicGetAsync(queueName, autoAck: false, cancellationToken: timeout.Token) is null,
        "Aucun message supplémentaire dans la file attendue");
    Console.WriteLine("Publication expérimentale séquentielle ; reprise, concurrence et topologie produit non qualifiées.");
    return 0;
}
catch (Exception error)
{
    Console.Error.WriteLine($"ÉCHEC / NON CONCLUANT : {error.GetType().Name} : {error.Message}");
    return 1;
}
