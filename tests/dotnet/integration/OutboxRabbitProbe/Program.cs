using System.Text.Json;
using System.Diagnostics;
using System.Reflection;
using Microsoft.EntityFrameworkCore;
using Npgsql;
using RabbitMQ.Client;
using RabbitMQ.Client.Exceptions;
using Synapsia.Infrastructure.Admission;
using Testcontainers.PostgreSql;
using Testcontainers.RabbitMq;

if (args.Length == 3 && args[0] == "--recovery-worker" && Guid.TryParse(args[2], out var workerEvent))
    return await RecoveryWorker.Run(args[1], workerEvent);
if (args.Length == 3 && args[0] == "--relay-worker" && Guid.TryParse(args[2], out var relayEvent))
    return await RelayWorker.Run(args[1], relayEvent);
if (args.Length != 0)
{
    Console.Error.WriteLine("Arguments incorrects.");
    return 2;
}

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
    var uncertain = Guid.NewGuid();
    var uncertainExecution = Guid.NewGuid();
    await using (var setup = Db())
    {
        Check(await setup.Database.EnsureCreatedAsync(timeout.Token), "Schéma synthétique créé");
        setup.Outbox.AddRange(
            new OutboxEvent { Id = routed, ExecutionId = Guid.NewGuid(), EventType = "admission.accepted", Status = "pending" },
            new OutboxEvent { Id = unrouted, ExecutionId = Guid.NewGuid(), EventType = "admission.accepted", Status = "pending" },
            new OutboxEvent { Id = uncertain, ExecutionId = uncertainExecution, EventType = "admission.accepted", Status = "pending" });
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

    Console.WriteLine("CAS — Confirmation perdue et republication");
    var broker = new Uri(rabbit.GetConnectionString());
    await using (var proxy = new ConfirmProxy(broker.Host, broker.Port))
    {
        var proxiedUri = new UriBuilder(broker) { Host = "127.0.0.1", Port = proxy.Port }.Uri;
        var proxiedFactory = new ConnectionFactory { Uri = proxiedUri, AutomaticRecoveryEnabled = false };
        await using var lostConnection = await proxiedFactory.CreateConnectionAsync(timeout.Token);
        await using var lostChannel = await lostConnection.CreateChannelAsync(channelOptions, timeout.Token);
        var body = JsonSerializer.SerializeToUtf8Bytes(new { eventId = uncertain, executionId = uncertainExecution });
        var props = new BasicProperties { MessageId = uncertain.ToString(), ContentType = "application/json", Persistent = true };
        var failed = false;
        try { await lostChannel.BasicPublishAsync("", queueName, true, props, body, timeout.Token); }
        catch (Exception error) when (!timeout.IsCancellationRequested && error is RabbitMQClientException or IOException or OperationCanceledException) { failed = true; }
        Check(failed, "Le premier relais ne reçoit aucune confirmation");
        await proxy.Intercepted.WaitAsync(timeout.Token);
        Check(true, "La confirmation du broker a été interceptée");
    }
    await using (var observer = Db())
        Check((await observer.Outbox.AsNoTracking().SingleAsync(x => x.Id == uncertain, timeout.Token)).Status == "pending", "L'événement reste en attente");
    await Publish(uncertain, queueName);
    await using (var setup = Db())
        await setup.Database.ExecuteSqlRawAsync("""
            CREATE TABLE synapsia_admission_experiment.probe_inbox (event_id uuid PRIMARY KEY);
            CREATE TABLE synapsia_admission_experiment.probe_work (event_id uuid PRIMARY KEY REFERENCES synapsia_admission_experiment.probe_inbox(event_id));
            """, timeout.Token);
    for (var i = 0; i < 2; i++)
    {
        var delivery = await channel.BasicGetAsync(queueName, autoAck: false, cancellationToken: timeout.Token);
        Check(delivery is not null && delivery.BasicProperties.MessageId == uncertain.ToString(), "La livraison conserve l'identifiant stable");
        using (var payload = JsonDocument.Parse(delivery!.Body))
            Check(payload.RootElement.GetProperty("eventId").GetGuid() == uncertain && payload.RootElement.GetProperty("executionId").GetGuid() == uncertainExecution,
                "Le contenu de la livraison est conforme");
        await using var consumer = Db();
        await using var transaction = await consumer.Database.BeginTransactionAsync(timeout.Token);
        var inserted = await consumer.Database.ExecuteSqlInterpolatedAsync($"INSERT INTO synapsia_admission_experiment.probe_inbox (event_id) VALUES ({uncertain}) ON CONFLICT DO NOTHING", timeout.Token);
        if (inserted == 1)
            await consumer.Database.ExecuteSqlInterpolatedAsync($"INSERT INTO synapsia_admission_experiment.probe_work (event_id) VALUES ({uncertain})", timeout.Token);
        await transaction.CommitAsync(timeout.Token);
        Check(inserted == (i == 0 ? 1 : 0), i == 0 ? "Première prise en charge persistée" : "Seconde livraison dédupliquée");
        await channel.BasicAckAsync(delivery!.DeliveryTag, multiple: false, cancellationToken: timeout.Token);
    }
    await using (var observer = Db())
    {
        var inbox = await observer.Database.SqlQueryRaw<int>("SELECT count(*)::int AS \"Value\" FROM synapsia_admission_experiment.probe_inbox").SingleAsync(timeout.Token);
        var work = await observer.Database.SqlQueryRaw<int>("SELECT count(*)::int AS \"Value\" FROM synapsia_admission_experiment.probe_work").SingleAsync(timeout.Token);
        Check(inbox == 1 && work == 1, "Une seule entrée inbox et une seule prise en charge sont persistées");
    }
    Check(await channel.BasicGetAsync(queueName, autoAck: false, cancellationToken: timeout.Token) is null, "Aucune livraison supplémentaire");
    Console.WriteLine("CAS — Récupération après acquittement et interruption");
    var recoveryId = Guid.NewGuid();
    await using (var setup = Db())
        await setup.Database.ExecuteSqlRawAsync("""
            CREATE TABLE synapsia_admission_experiment.recovery_inbox (event_id uuid PRIMARY KEY);
            CREATE TABLE synapsia_admission_experiment.recovery_work
                (event_id uuid PRIMARY KEY REFERENCES synapsia_admission_experiment.recovery_inbox(event_id),
                 state text NOT NULL, generation integer NOT NULL, owner text NOT NULL);
            """, timeout.Token);
    var recoveryBody = JsonSerializer.SerializeToUtf8Bytes(new { eventId = recoveryId });
    await channel.BasicPublishAsync("", queueName, true,
        new BasicProperties { MessageId = recoveryId.ToString(), Persistent = true }, recoveryBody, timeout.Token);
    using (var worker = new Process { StartInfo = new ProcessStartInfo("dotnet")
    {
        UseShellExecute = false, RedirectStandardOutput = true, RedirectStandardError = true
    } })
    {
        worker.StartInfo.ArgumentList.Add(Assembly.GetExecutingAssembly().Location);
        worker.StartInfo.ArgumentList.Add("--recovery-worker");
        worker.StartInfo.ArgumentList.Add(queueName);
        worker.StartInfo.ArgumentList.Add(recoveryId.ToString());
        worker.StartInfo.Environment["SYNAPSIA_PROBE_DATABASE"] = postgres.GetConnectionString();
        worker.StartInfo.Environment["SYNAPSIA_PROBE_BROKER"] = rabbit.GetConnectionString();
        if (!worker.Start()) throw new InvalidOperationException("Démarrage du worker impossible");
        var stderr = worker.StandardError.ReadToEndAsync(timeout.Token);
        try
        {
            var marker = await worker.StandardOutput.ReadLineAsync(timeout.Token);
            Check(marker == "CLAIM_COMMITTED_ACK_PROCESSED", "Prise en charge durable et acquittement traité par le broker");
            worker.Kill(entireProcessTree: true);
            await worker.WaitForExitAsync(timeout.Token);
            Check(worker.HasExited, "Fin du processus worker confirmée");
        }
        finally
        {
            if (!worker.HasExited) { worker.Kill(entireProcessTree: true); await worker.WaitForExitAsync(); }
            var error = await stderr;
            if (!string.IsNullOrWhiteSpace(error)) Console.Error.WriteLine("Worker : " + error);
        }
    }
    Check(await channel.BasicGetAsync(queueName, autoAck: false, cancellationToken: timeout.Token) is null,
        "Aucune nouvelle livraison après l'acquittement");
    await using (var recovery = Db())
    {
        var before = await recovery.Database.SqlQueryRaw<int>("SELECT count(*)::int AS \"Value\" FROM synapsia_admission_experiment.recovery_work WHERE state = 'claimed' AND generation = 1 AND owner = 'worker'").SingleAsync(timeout.Token);
        Check(before == 1, "Le travail pris en charge reste enregistré après la fin du worker");
    }
    Console.WriteLine("CAS — Deux récupérations concurrentes après fin confirmée du worker");
    await using (var first = Db())
    await using (var second = Db())
    await using (var control = new NpgsqlConnection(postgres.GetConnectionString()))
    {
        await first.Database.OpenConnectionAsync(timeout.Token);
        await second.Database.OpenConnectionAsync(timeout.Token);
        await control.OpenAsync(timeout.Token);
        var firstPid = ((NpgsqlConnection)first.Database.GetDbConnection()).ProcessID;
        var secondPid = ((NpgsqlConnection)second.Database.GetDbConnection()).ProcessID;
        await using var firstTransaction = await first.Database.BeginTransactionAsync(timeout.Token);
        var taken = await first.Database.ExecuteSqlInterpolatedAsync($"UPDATE synapsia_admission_experiment.recovery_work SET state = 'recovering', generation = 2, owner = 'recovery' WHERE event_id = {recoveryId} AND state = 'claimed' AND generation = 1 AND owner = 'worker'", timeout.Token);
        Check(taken == 1, "Le premier récupérateur prépare la reprise sans commit");
        var concurrent = second.Database.ExecuteSqlInterpolatedAsync($"UPDATE synapsia_admission_experiment.recovery_work SET state = 'recovering', generation = 2, owner = 'recovery' WHERE event_id = {recoveryId} AND state = 'claimed' AND generation = 1 AND owner = 'worker'", timeout.Token);
        while (true)
        {
            timeout.Token.ThrowIfCancellationRequested();
            if (concurrent.IsCompleted) throw new InvalidOperationException("La récupération concurrente n'a pas attendu le verrou");
            await using var query = new NpgsqlCommand("SELECT @blocker = ANY(pg_blocking_pids(@blocked))", control);
            query.Parameters.AddWithValue("blocker", firstPid);
            query.Parameters.AddWithValue("blocked", secondPid);
            if ((bool)(await query.ExecuteScalarAsync(timeout.Token))!) break;
            await Task.Delay(50, timeout.Token);
        }
        Check(true, "La seconde récupération attend le verrou de la première");
        await using (var observer = Db())
        {
            var visible = await observer.Database.SqlQueryRaw<int>("SELECT count(*)::int AS \"Value\" FROM synapsia_admission_experiment.recovery_work WHERE state = 'claimed' AND generation = 1 AND owner = 'worker'").SingleAsync(timeout.Token);
            Check(visible == 1, "La reprise non validée reste invisible");
        }
        await firstTransaction.CommitAsync(timeout.Token);
        var repeated = await concurrent.WaitAsync(timeout.Token);
        Check(repeated == 0, "La seconde récupération ne reprend pas le même travail");
    }
    await using (var observer = Db())
    {
        var inbox = await observer.Database.SqlQueryRaw<int>("SELECT count(*)::int AS \"Value\" FROM synapsia_admission_experiment.recovery_inbox").SingleAsync(timeout.Token);
        var work = await observer.Database.SqlQueryRaw<int>("SELECT count(*)::int AS \"Value\" FROM synapsia_admission_experiment.recovery_work WHERE state = 'recovering' AND generation = 2 AND owner = 'recovery'").SingleAsync(timeout.Token);
        Check(inbox == 1 && work == 1, "Une seule entrée inbox et une seule reprise sont persistées");
    }
    Console.WriteLine("CAS — Réservation concurrente et reprise du relais");
    var relayId = Guid.NewGuid();
    await using (var setup = Db())
    {
        await setup.Database.ExecuteSqlRawAsync("""
            CREATE TABLE synapsia_admission_experiment.relay_reservation
                (event_id uuid PRIMARY KEY, state text NOT NULL, owner text, generation integer NOT NULL);
            CREATE TABLE synapsia_admission_experiment.relay_inbox (event_id uuid PRIMARY KEY);
            CREATE TABLE synapsia_admission_experiment.relay_work
                (event_id uuid PRIMARY KEY REFERENCES synapsia_admission_experiment.relay_inbox(event_id));
            """, timeout.Token);
        await setup.Database.ExecuteSqlInterpolatedAsync($"INSERT INTO synapsia_admission_experiment.relay_reservation VALUES ({relayId}, 'pending', NULL, 0)", timeout.Token);
    }
    await using (var first = Db())
    await using (var second = Db())
    {
        await using var transaction = await first.Database.BeginTransactionAsync(timeout.Token);
        var claim = await first.Database.ExecuteSqlInterpolatedAsync($"UPDATE synapsia_admission_experiment.relay_reservation SET state = 'in_flight', owner = 'relay_a', generation = generation + 1 WHERE event_id = (SELECT event_id FROM synapsia_admission_experiment.relay_reservation WHERE event_id = {relayId} AND state = 'pending' FOR UPDATE SKIP LOCKED)", timeout.Token);
        Check(claim == 1, "Le premier relais prépare sa réservation");
        var skipped = await second.Database.ExecuteSqlInterpolatedAsync($"UPDATE synapsia_admission_experiment.relay_reservation SET state = 'in_flight', owner = 'relay_b', generation = generation + 1 WHERE event_id = (SELECT event_id FROM synapsia_admission_experiment.relay_reservation WHERE event_id = {relayId} AND state = 'pending' FOR UPDATE SKIP LOCKED)", timeout.Token);
        Check(skipped == 0, "Le second relais ignore la ligne verrouillée");
        await transaction.CommitAsync(timeout.Token);
        var busy = await second.Database.ExecuteSqlInterpolatedAsync($"UPDATE synapsia_admission_experiment.relay_reservation SET state = 'in_flight', owner = 'relay_b', generation = generation + 1 WHERE event_id = (SELECT event_id FROM synapsia_admission_experiment.relay_reservation WHERE event_id = {relayId} AND state = 'pending' FOR UPDATE SKIP LOCKED)", timeout.Token);
        Check(busy == 0, "Le second relais ne reprend pas une réservation active");
    }
    await using (var observer = Db())
    {
        var count = await observer.Database.SqlQueryRaw<int>("SELECT count(*)::int AS \"Value\" FROM synapsia_admission_experiment.relay_reservation WHERE state = 'in_flight' AND owner = 'relay_a' AND generation = 1").SingleAsync(timeout.Token);
        Check(count == 1, "La réservation initiale est persistée");
    }
    using (var relay = new Process { StartInfo = new ProcessStartInfo("dotnet")
    {
        UseShellExecute = false, RedirectStandardOutput = true, RedirectStandardError = true
    } })
    {
        relay.StartInfo.ArgumentList.Add(Assembly.GetExecutingAssembly().Location);
        relay.StartInfo.ArgumentList.Add("--relay-worker");
        relay.StartInfo.ArgumentList.Add(queueName);
        relay.StartInfo.ArgumentList.Add(relayId.ToString());
        relay.StartInfo.Environment["SYNAPSIA_PROBE_BROKER"] = rabbit.GetConnectionString();
        if (!relay.Start()) throw new InvalidOperationException("Démarrage du relais impossible");
        var stderr = relay.StandardError.ReadToEndAsync(timeout.Token);
        try
        {
            var marker = await relay.StandardOutput.ReadLineAsync(timeout.Token);
            Check(marker == "RELAY_CONFIRM_INTERCEPTED", "La confirmation a été interceptée avant réception");
            relay.Kill(entireProcessTree: true);
            await relay.WaitForExitAsync(timeout.Token);
            Check(relay.HasExited, "Fin du relais initial confirmée");
        }
        finally
        {
            if (!relay.HasExited) { relay.Kill(entireProcessTree: true); await relay.WaitForExitAsync(); }
            var error = await stderr;
            if (!string.IsNullOrWhiteSpace(error)) Console.Error.WriteLine("Relais : " + error);
        }
    }
    await using (var recovery = Db())
    {
        // A confirmed process exit is the experimental precondition, not a timeout.
        var reset = await recovery.Database.ExecuteSqlInterpolatedAsync($"UPDATE synapsia_admission_experiment.relay_reservation SET state = 'pending', owner = NULL WHERE event_id = {relayId} AND state = 'in_flight' AND owner = 'relay_a' AND generation = 1", timeout.Token);
        Check(reset == 1, "La réservation abandonnée est rendue récupérable après fin confirmée");
        var claim = await recovery.Database.ExecuteSqlInterpolatedAsync($"UPDATE synapsia_admission_experiment.relay_reservation SET state = 'in_flight', owner = 'relay_b', generation = generation + 1 WHERE event_id = (SELECT event_id FROM synapsia_admission_experiment.relay_reservation WHERE event_id = {relayId} AND state = 'pending' FOR UPDATE SKIP LOCKED)", timeout.Token);
        Check(claim == 1, "Le relais de reprise réserve une nouvelle génération");
        var stale = await recovery.Database.ExecuteSqlInterpolatedAsync($"UPDATE synapsia_admission_experiment.relay_reservation SET state = 'published' WHERE event_id = {relayId} AND state = 'in_flight' AND owner = 'relay_a' AND generation = 1", timeout.Token);
        Check(stale == 0, "L'ancienne génération ne peut pas finaliser la publication");
    }
    var relayBody = JsonSerializer.SerializeToUtf8Bytes(new { eventId = relayId });
    await channel.BasicPublishAsync("", queueName, true, new BasicProperties { MessageId = relayId.ToString(), Persistent = true }, relayBody, timeout.Token);
    await using (var recovery = Db())
    {
        var published = await recovery.Database.ExecuteSqlInterpolatedAsync($"UPDATE synapsia_admission_experiment.relay_reservation SET state = 'published' WHERE event_id = {relayId} AND state = 'in_flight' AND owner = 'relay_b' AND generation = 2", timeout.Token);
        Check(published == 1, "Le relais courant enregistre la republication confirmée");
    }
    for (var i = 0; i < 2; i++)
    {
        var delivery = await channel.BasicGetAsync(queueName, autoAck: false, cancellationToken: timeout.Token);
        Check(delivery is not null && delivery.BasicProperties.MessageId == relayId.ToString(), "La livraison conserve l'identifiant stable");
        using (var body = JsonDocument.Parse(delivery!.Body))
            Check(body.RootElement.GetProperty("eventId").GetGuid() == relayId, "Le contenu de la livraison est conforme");
        await using var consumer = Db();
        await using var transaction = await consumer.Database.BeginTransactionAsync(timeout.Token);
        var inserted = await consumer.Database.ExecuteSqlInterpolatedAsync($"INSERT INTO synapsia_admission_experiment.relay_inbox(event_id) VALUES ({relayId}) ON CONFLICT DO NOTHING", timeout.Token);
        if (inserted == 1)
            await consumer.Database.ExecuteSqlInterpolatedAsync($"INSERT INTO synapsia_admission_experiment.relay_work(event_id) VALUES ({relayId})", timeout.Token);
        await transaction.CommitAsync(timeout.Token);
        Check(inserted == (i == 0 ? 1 : 0), i == 0 ? "La première livraison crée la prise en charge" : "La seconde livraison est dédupliquée");
        await channel.BasicAckAsync(delivery!.DeliveryTag, multiple: false, cancellationToken: timeout.Token);
    }
    await using (var observer = Db())
    {
        var work = await observer.Database.SqlQueryRaw<int>("SELECT count(*)::int AS \"Value\" FROM synapsia_admission_experiment.relay_work").SingleAsync(timeout.Token);
        var inbox = await observer.Database.SqlQueryRaw<int>("SELECT count(*)::int AS \"Value\" FROM synapsia_admission_experiment.relay_inbox").SingleAsync(timeout.Token);
        var state = await observer.Database.SqlQueryRaw<int>("SELECT count(*)::int AS \"Value\" FROM synapsia_admission_experiment.relay_reservation WHERE state = 'published' AND owner = 'relay_b' AND generation = 2").SingleAsync(timeout.Token);
        Check(work == 1 && inbox == 1 && state == 1, "Un seul travail et une publication de génération 2 sont conservés");
    }
    Check(await channel.BasicGetAsync(queueName, autoAck: false, cancellationToken: timeout.Token) is null, "Aucune livraison supplémentaire");
    Console.WriteLine("Réservations synthétiques ; relais produit et protocole complet non qualifiés.");
    return 0;
}
catch (Exception error)
{
    Console.Error.WriteLine($"ÉCHEC / NON CONCLUANT : {error.GetType().Name} : {error.Message}");
    return 1;
}
