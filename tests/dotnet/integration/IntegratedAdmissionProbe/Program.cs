using System.Diagnostics;
using System.Reflection;
using System.Text.Json;
using System.Net;
using System.Net.Http.Headers;
using System.Net.Http.Json;
using Microsoft.AspNetCore.Builder;
using Microsoft.AspNetCore.Hosting;
using Microsoft.AspNetCore.Hosting.Server;
using Microsoft.AspNetCore.Hosting.Server.Features;
using Microsoft.EntityFrameworkCore;
using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.Hosting;
using Npgsql;
using RabbitMQ.Client;
using Synapsia.Api;
using Synapsia.Application.Admission;
using Synapsia.Infrastructure.Admission;
using Testcontainers.PostgreSql;
using Testcontainers.RabbitMq;

if (args.Length == 4 && args[0] == "--relay-worker" && Guid.TryParse(args[2], out var workerEvent) && Guid.TryParse(args[3], out var workerExecution))
    return await InterruptedRelay.Run(args[1], workerEvent, workerExecution);
if (args.Length != 2 || !File.Exists(args[0]) || !File.Exists(args[1]))
{
    Console.Error.WriteLine("Usage: IntegratedAdmissionProbe <python> <worker.py>");
    return 2;
}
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
    var options = new DbContextOptionsBuilder<AdmissionContext>().UseNpgsql(postgres.GetConnectionString()).Options;
    AdmissionContext Db() => new(options);
    await using (var setup = Db())
    {
        Check(await setup.Database.EnsureCreatedAsync(timeout.Token), "Schéma synthétique créé");
        setup.Slots.Add(new GlobalSlot { Id = 1 });
        setup.Approvals.Add(new Approval { OrganizationId = "org", Id = "approval", RevisionId = "revision" });
        await setup.SaveChangesAsync(timeout.Token);
    }
    var request = new AdmissionRequest("org", "request", "revision", "approval");
    AdmissionResult admission;
    await using (var db = Db()) admission = await new PostgresAdmissionService(db).AdmitAsync(request, timeout.Token);
    Check(admission.Outcome == AdmissionOutcome.Accepted && admission.ExecutionId is not null, "Admission réelle acceptée");
    OutboxEvent entry;
    await using (var observer = Db())
    {
        entry = await observer.Outbox.AsNoTracking().SingleAsync(timeout.Token);
        var slot = await observer.Slots.AsNoTracking().SingleAsync(timeout.Token);
        var approval = await observer.Approvals.AsNoTracking().SingleAsync(timeout.Token);
        Check(entry.ExecutionId == admission.ExecutionId && entry.Status == "pending" && slot.ExecutionId == admission.ExecutionId && approval.Consumed,
            "Admission, approbation, créneau et outbox persistés");
    }
    var factory = new ConnectionFactory { Uri = new Uri(rabbit.GetConnectionString()), AutomaticRecoveryEnabled = false };
    await using var connection = await factory.CreateConnectionAsync(timeout.Token);
    var channelOptions = new CreateChannelOptions(publisherConfirmationsEnabled: true, publisherConfirmationTrackingEnabled: true);
    await using var channel = await connection.CreateChannelAsync(channelOptions, timeout.Token);
    var queue = "synapsia.integrated." + Guid.NewGuid().ToString("N");
    await channel.QueueDeclareAsync(queue, durable: true, exclusive: false, autoDelete: false, cancellationToken: timeout.Token);
    await using (var locked = Db())
    await using (var contender = Db())
    {
        await using var transaction = await locked.Database.BeginTransactionAsync(timeout.Token);
        var row = await locked.Outbox.FromSqlInterpolated($"SELECT * FROM synapsia_admission_experiment.\"Outbox\" WHERE \"Id\" = {entry.Id} FOR UPDATE")
            .SingleAsync(timeout.Token);
        Check(row.Status == "pending", "Événement réel verrouillé dans une transaction de contrôle");
        Check(await new OutboxReservations(contender).TryReserveAsync(entry.Id, "relay-b", timeout.Token) is null,
            "La réservation ignore l'événement réel déjà verrouillé");
        await transaction.RollbackAsync(timeout.Token);
    }
    OutboxReservation? reservation;
    await using (var relay = Db())
        reservation = await new OutboxReservations(relay).TryReserveAsync(entry.Id, "relay-a", timeout.Token);
    Check(reservation is not null && reservation.EventId == entry.Id && reservation.ExecutionId == entry.ExecutionId && reservation.Generation == 1,
        "Événement de l'admission réservé par le relais");
    await using (var competitor = Db())
    {
        Check(await new OutboxReservations(competitor).TryReserveAsync(entry.Id, "relay-b", timeout.Token) is null,
            "Un second relais ne reprend pas la réservation active");
        Check(!await new OutboxReservations(competitor).MarkConfirmedAsync(reservation! with { Owner = "relay-b" }, timeout.Token),
            "Un autre propriétaire ne peut pas finaliser la réservation");
    }
    Console.WriteLine("CAS — Confirmation perdue sur l'outbox de l'admission");
    using (var interrupted = new Process { StartInfo = new ProcessStartInfo("dotnet")
    {
        UseShellExecute = false, RedirectStandardOutput = true, RedirectStandardError = true
    } })
    {
        interrupted.StartInfo.ArgumentList.Add(Assembly.GetExecutingAssembly().Location);
        interrupted.StartInfo.ArgumentList.Add("--relay-worker");
        interrupted.StartInfo.ArgumentList.Add(queue);
        interrupted.StartInfo.ArgumentList.Add(entry.Id.ToString());
        interrupted.StartInfo.ArgumentList.Add(entry.ExecutionId.ToString());
        interrupted.StartInfo.Environment["SYNAPSIA_PROBE_BROKER"] = rabbit.GetConnectionString();
        if (!interrupted.Start()) throw new InvalidOperationException("Démarrage du relais impossible");
        var stderr = interrupted.StandardError.ReadToEndAsync(timeout.Token);
        try
        {
            Check(await interrupted.StandardOutput.ReadLineAsync(timeout.Token) == "RELAY_CONFIRM_INTERCEPTED", "Confirmation du relais initial interceptée");
            interrupted.Kill(entireProcessTree: true);
            await interrupted.WaitForExitAsync(timeout.Token);
            Check(interrupted.HasExited, "Fin du relais initial confirmée");
        }
        finally
        {
            if (!interrupted.HasExited) { interrupted.Kill(entireProcessTree: true); await interrupted.WaitForExitAsync(); }
            var error = await stderr;
            if (!string.IsNullOrWhiteSpace(error)) Console.Error.WriteLine("Relais : " + error);
        }
    }
    await using (var observer = Db())
    {
        var current = await observer.Outbox.AsNoTracking().SingleAsync(x => x.Id == entry.Id, timeout.Token);
        Check(current.Status == "in_flight" && current.RelayOwner == "relay-a" && current.RelayGeneration == 1,
            "Réservation initiale durable et publication non confirmée");
    }
    await using (var recovery = Db())
        Check(await new OutboxReservations(recovery).RequeueAfterConfirmedOwnerExitAsync(reservation!, timeout.Token), "Réservation récupérable après fin confirmée");
    await using (var stale = Db())
        Check(!await new OutboxReservations(stale).MarkConfirmedAsync(reservation!, timeout.Token), "Ancienne réservation refusée après remise en attente");

    using (var host = Host.CreateDefaultBuilder().ConfigureServices((_, services) =>
    {
        services.AddDbContext<AdmissionContext>(db => db.UseNpgsql(postgres.GetConnectionString()));
        services.AddSingleton(new ExperimentalRelaySettings(rabbit.GetConnectionString(), queue));
        services.AddHostedService<ExperimentalOutboxRelay>();
    }).Build())
    {
        await host.StartAsync(timeout.Token);
        try
        {
            while (true)
            {
                timeout.Token.ThrowIfCancellationRequested();
                await using var observer = Db();
                var current = await observer.Outbox.AsNoTracking().SingleAsync(x => x.Id == entry.Id, timeout.Token);
                if (current.Status == "confirmed")
                {
                    Check(current.RelayGeneration == 2 && current.RelayOwner is not null && current.RelayOwner != reservation!.Owner,
                        "Relais hébergé : nouvelle génération confirmée");
                    break;
                }
                await Task.Delay(100, timeout.Token);
            }
        }
        finally
        {
            using var stopTimeout = new CancellationTokenSource(TimeSpan.FromSeconds(10));
            await host.StopAsync(stopTimeout.Token);
        }
        Check(true, "Relais hébergé arrêté après publication");
    }
    await using (var stale = Db())
        Check(!await new OutboxReservations(stale).MarkConfirmedAsync(reservation!, timeout.Token), "Ancienne génération ne peut pas finaliser après reprise");
    var secret = Convert.ToHexString(System.Security.Cryptography.RandomNumberGenerator.GetBytes(32));
    var apiBuilder = WebApplication.CreateSlimBuilder();
    apiBuilder.WebHost.UseUrls("http://127.0.0.1:0");
    apiBuilder.Services.AddDbContext<AdmissionContext>(db => db.UseNpgsql(postgres.GetConnectionString()));
    await using var api = apiBuilder.Build();
    ExperimentalWorkerEndpoint.Map(api, secret);
    await api.StartAsync(timeout.Token);
    var address = api.Services.GetRequiredService<IServer>().Features.Get<IServerAddressesFeature>()!.Addresses.Single();
    var claimUrl = address + "/internal/experimental/v1/claims";
    using var http = new HttpClient { Timeout = TimeSpan.FromSeconds(10) };
    var claimRequest = new { eventId = entry.Id, executionId = entry.ExecutionId };
    using (var denied = await http.PostAsJsonAsync(claimUrl, claimRequest, timeout.Token))
        Check(denied.StatusCode == HttpStatusCode.Unauthorized, "Commande sans identité technique refusée");
    using (var invalid = new HttpRequestMessage(HttpMethod.Post, claimUrl) { Content = JsonContent.Create(claimRequest) })
    {
        invalid.Headers.Authorization = new AuthenticationHeaderValue("Bearer", "wrong-token");
        using var denied = await http.SendAsync(invalid, timeout.Token);
        Check(denied.StatusCode == HttpStatusCode.Unauthorized, "Secret incorrect refusé");
    }
    using (var mismatched = new HttpRequestMessage(HttpMethod.Post, claimUrl) { Content = JsonContent.Create(new { eventId = entry.Id, executionId = Guid.NewGuid() }) })
    {
        mismatched.Headers.Authorization = new AuthenticationHeaderValue("Bearer", secret);
        using var denied = await http.SendAsync(mismatched, timeout.Token);
        Check(denied.StatusCode == HttpStatusCode.Conflict, "Événement et exécution incompatibles refusés");
    }
    using (var extra = new HttpRequestMessage(HttpMethod.Post, claimUrl) { Content = JsonContent.Create(new { eventId = entry.Id, executionId = entry.ExecutionId, generation = 99 }) })
    {
        extra.Headers.Authorization = new AuthenticationHeaderValue("Bearer", secret);
        using var denied = await http.SendAsync(extra, timeout.Token);
        Check(denied.StatusCode == HttpStatusCode.BadRequest, "Le worker ne peut pas fournir une génération");
    }
    await using (var observer = Db())
        Check(await observer.WorkerInbox.CountAsync(timeout.Token) == 0 && await observer.WorkerClaims.CountAsync(timeout.Token) == 0,
            "Commandes refusées sans prise en charge");
    Console.WriteLine("CAS — Commandes de prise en charge concurrentes");
    await using (var setup = Db())
        await setup.Database.ExecuteSqlRawAsync("""
            CREATE FUNCTION synapsia_admission_experiment.pause_claim_test() RETURNS trigger
            LANGUAGE plpgsql AS $$ BEGIN PERFORM pg_advisory_xact_lock(7298105); RETURN NEW; END; $$;
            CREATE TRIGGER pause_claim_test BEFORE INSERT ON synapsia_admission_experiment."WorkerInbox"
            FOR EACH ROW EXECUTE FUNCTION synapsia_admission_experiment.pause_claim_test();
            """, timeout.Token);
    await using (var coordinator = new NpgsqlConnection(postgres.GetConnectionString()))
    {
        await coordinator.OpenAsync(timeout.Token);
        await using (var hold = new NpgsqlCommand("SELECT pg_advisory_lock(7298105)", coordinator))
            await hold.ExecuteNonQueryAsync(timeout.Token);
        async Task<int> WaitForBlockedBy(int blocker, Task<HttpResponseMessage> requestTask)
        {
            while (true)
            {
                timeout.Token.ThrowIfCancellationRequested();
                if (requestTask.IsCompleted) throw new InvalidOperationException("La commande n'a pas atteint la barrière attendue");
                await using var query = new NpgsqlCommand("SELECT pid FROM pg_stat_activity WHERE datname = current_database() AND @blocker = ANY(pg_blocking_pids(pid)) LIMIT 1", coordinator);
                query.Parameters.AddWithValue("blocker", blocker);
                var result = await query.ExecuteScalarAsync(timeout.Token);
                if (result is int pid) return pid;
                await Task.Delay(25, timeout.Token);
            }
        }
        async Task<HttpResponseMessage> SendClaim()
        {
            using var message = new HttpRequestMessage(HttpMethod.Post, claimUrl) { Content = JsonContent.Create(claimRequest) };
            message.Headers.Authorization = new AuthenticationHeaderValue("Bearer", secret);
            return await http.SendAsync(message, timeout.Token);
        }
        var firstClaim = SendClaim();
        var firstPid = await WaitForBlockedBy(coordinator.ProcessID, firstClaim);
        Check(true, "Première commande suspendue avant commit");
        var secondClaim = SendClaim();
        _ = await WaitForBlockedBy(firstPid, secondClaim);
        Check(true, "Seconde commande attend le verrou de la première");
        await using (var observer = Db())
            Check(await observer.WorkerInbox.CountAsync(timeout.Token) == 0 && await observer.WorkerClaims.CountAsync(timeout.Token) == 0,
                "Prise en charge non validée invisible");
        await using (var release = new NpgsqlCommand("SELECT pg_advisory_unlock(7298105)", coordinator))
            Check((bool)(await release.ExecuteScalarAsync(timeout.Token))!, "Barrière de prise en charge libérée");
        using var firstResponse = await firstClaim.WaitAsync(timeout.Token);
        using var secondResponse = await secondClaim.WaitAsync(timeout.Token);
        using var firstResult = JsonDocument.Parse(await firstResponse.Content.ReadAsStringAsync(timeout.Token));
        using var secondResult = JsonDocument.Parse(await secondResponse.Content.ReadAsStringAsync(timeout.Token));
        Check(firstResponse.IsSuccessStatusCode && secondResponse.IsSuccessStatusCode
              && firstResult.RootElement.GetProperty("status").GetString() == "created"
              && secondResult.RootElement.GetProperty("status").GetString() == "existing",
            "Une commande crée la prise en charge, l'autre la retrouve");
    }
    await using (var observer = Db())
        Check(await observer.WorkerInbox.CountAsync(timeout.Token) == 1 && await observer.WorkerClaims.CountAsync(timeout.Token) == 1,
            "Une seule entrée inbox et une seule prise en charge sont persistées");
    using (var worker = new Process { StartInfo = new ProcessStartInfo(args[0])
    {
        UseShellExecute = false, RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true
    } })
    {
        worker.StartInfo.ArgumentList.Add(args[1]);
        worker.StartInfo.ArgumentList.Add(queue);
        worker.StartInfo.Environment["SYNAPSIA_PROBE_BROKER"] = rabbit.GetConnectionString();
        worker.StartInfo.Environment["SYNAPSIA_PROBE_CLAIM_URL"] = claimUrl;
        worker.StartInfo.Environment["SYNAPSIA_PROBE_WORKER_SECRET"] = secret;
        if (!worker.Start()) throw new InvalidOperationException("Démarrage du worker impossible");
        var stderr = worker.StandardError.ReadToEndAsync(timeout.Token);
        try
        {
            var line = await worker.StandardOutput.ReadLineAsync(timeout.Token);
            if (line is null || !line.StartsWith("DELIVERY ", StringComparison.Ordinal)) throw new InvalidOperationException("Livraison Python absente");
            using (var delivery = JsonDocument.Parse(line[9..]))
                Check(delivery.RootElement.GetProperty("eventId").GetGuid() == entry.Id && delivery.RootElement.GetProperty("executionId").GetGuid() == admission.ExecutionId,
                    "Worker Python reçoit les identités de l'admission");
            Check(await worker.StandardOutput.ReadLineAsync(timeout.Token) == "CLAIM_ACCEPTED", "Prise en charge acceptée par l'API interne");
            await using (var observer = Db())
                Check(await observer.WorkerInbox.CountAsync(timeout.Token) == 1 && await observer.WorkerClaims.CountAsync(timeout.Token) == 1,
                    "Inbox et prise en charge visibles indépendamment");
            Check(await worker.StandardOutput.ReadLineAsync(timeout.Token) == "ACK_PROCESSED", "Prise en charge durable avant acquittement traité");
            worker.Kill(entireProcessTree: true);
            await worker.WaitForExitAsync(timeout.Token);
            Check(worker.HasExited, "Fin du worker Python confirmée");
        }
        finally
        {
            if (!worker.HasExited) { worker.Kill(entireProcessTree: true); await worker.WaitForExitAsync(); }
            var error = await stderr;
            if (!string.IsNullOrWhiteSpace(error)) Console.Error.WriteLine("Worker : " + error);
        }
    }
    var duplicate = await channel.BasicGetAsync(queue, autoAck: false, cancellationToken: timeout.Token);
    Check(duplicate is not null && duplicate.BasicProperties.MessageId == entry.Id.ToString(), "La republication conserve l'identifiant");
    using (var duplicateBody = JsonDocument.Parse(duplicate!.Body))
        Check(duplicateBody.RootElement.GetProperty("eventId").GetGuid() == entry.Id && duplicateBody.RootElement.GetProperty("executionId").GetGuid() == entry.ExecutionId, "Contenu de la seconde livraison conforme");
    using (var retry = new HttpRequestMessage(HttpMethod.Post, claimUrl) { Content = JsonContent.Create(claimRequest) })
    {
        retry.Headers.Authorization = new AuthenticationHeaderValue("Bearer", secret);
        using var response = await http.SendAsync(retry, timeout.Token);
        using var json = JsonDocument.Parse(await response.Content.ReadAsStringAsync(timeout.Token));
        Check(response.IsSuccessStatusCode && json.RootElement.GetProperty("status").GetString() == "existing",
            "La commande répétée retrouve la prise en charge durable");
    }
    await channel.BasicAckAsync(duplicate!.DeliveryTag, multiple: false, cancellationToken: timeout.Token);
    Check(await channel.BasicGetAsync(queue, autoAck: false, cancellationToken: timeout.Token) is null, "Aucune livraison supplémentaire");
    await using (var recovery = Db())
    {
        var count = await recovery.WorkerClaims.Where(x => x.EventId == entry.Id && x.ExecutionId == entry.ExecutionId && x.State == "claimed" && x.Generation == 1).ExecuteUpdateAsync(s => s.SetProperty(x => x.State, "recovering").SetProperty(x => x.Generation, 2), timeout.Token);
        var repeat = await recovery.WorkerClaims.Where(x => x.EventId == entry.Id && x.ExecutionId == entry.ExecutionId && x.State == "claimed" && x.Generation == 1).ExecuteUpdateAsync(s => s.SetProperty(x => x.State, "recovering").SetProperty(x => x.Generation, 2), timeout.Token);
        Check(count == 1 && repeat == 0, "Reprise durable unique après fin confirmée");
    }
    await using (var observer = Db())
    {
        var inbox = await observer.WorkerInbox.CountAsync(timeout.Token);
        var work = await observer.WorkerClaims.CountAsync(x => x.State == "recovering" && x.Generation == 2, timeout.Token);
        Check(inbox == 1 && work == 1, "Une seule entrée inbox et une seule reprise persistées");
    }
    await api.StopAsync(timeout.Token);
    Console.WriteLine("Parcours intégré synthétique ; relais, API, autorité cible et récupération produit non qualifiés.");
    return 0;
}
catch (Exception error)
{
    Console.Error.WriteLine($"ÉCHEC / NON CONCLUANT : {error.GetType().Name} : {error.Message}");
    return 1;
}
