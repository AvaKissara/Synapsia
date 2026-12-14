using System.Data.Common;
using System.Diagnostics;
using System.Net;
using System.Net.Http.Headers;
using System.Net.Http.Json;
using System.Text.Json;
using Microsoft.AspNetCore.Builder;
using Microsoft.AspNetCore.Hosting;
using Microsoft.AspNetCore.Hosting.Server;
using Microsoft.AspNetCore.Hosting.Server.Features;
using Microsoft.EntityFrameworkCore;
using Microsoft.EntityFrameworkCore.Diagnostics;
using Microsoft.Extensions.DependencyInjection;
using Npgsql;
using RabbitMQ.Client;
using Synapsia.Api;
using Synapsia.Application.Admission;
using Synapsia.Infrastructure.Admission;
using Testcontainers.PostgreSql;
using Testcontainers.RabbitMq;

if (args.Length != 3 || !File.Exists(args[0]) || !File.Exists(args[1]) || !File.Exists(args[2]))
{
    Console.Error.WriteLine("Usage: WorkerHandoffRedeliveryCommitLossProbe <python> <worker.py> <proxy.py>");
    return 2;
}
static void Check(bool condition, string message)
{
    if (!condition) throw new InvalidOperationException(message);
    Console.WriteLine("OK " + message);
}
static Process Worker(string python, string script, string queue, string broker, string url, string secret, Guid attempt, bool beforeAck)
{
    var worker = new Process { StartInfo = new ProcessStartInfo(python)
    {
        UseShellExecute = false, RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true
    } };
    worker.StartInfo.ArgumentList.Add(script);
    worker.StartInfo.ArgumentList.Add(queue);
    worker.StartInfo.Environment["SYNAPSIA_PROBE_BROKER"] = broker;
    worker.StartInfo.Environment["SYNAPSIA_PROBE_CLAIM_URL"] = url;
    worker.StartInfo.Environment["SYNAPSIA_PROBE_WORKER_SECRET"] = secret;
    worker.StartInfo.Environment["SYNAPSIA_PROBE_ATTEMPT_ID"] = attempt.ToString();
    worker.StartInfo.Environment["SYNAPSIA_PROBE_BARRIER"] = beforeAck ? "before_ack" : "";
    worker.StartInfo.Environment["SYNAPSIA_PROBE_DELIVERY_DETAILS"] = "1";
    return worker;
}
try
{
    using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(180));
    await using var postgres = new PostgreSqlBuilder("postgres:18.4").Build();
    await using var rabbit = new RabbitMqBuilder("rabbitmq:4.4.1").Build();
    await postgres.StartAsync(timeout.Token);
    await rabbit.StartAsync(timeout.Token);
    var direct = new NpgsqlConnectionStringBuilder(postgres.GetConnectionString()) { Pooling = false, Timeout = 10, CommandTimeout = 10 };
    var options = new DbContextOptionsBuilder<AdmissionContext>().UseNpgsql(direct.ConnectionString).Options;
    AdmissionContext Db() => new(options);
    await using (var setup = Db())
    {
        Check(await setup.Database.EnsureCreatedAsync(timeout.Token), "Schéma expérimental initialisé");
        setup.Slots.Add(new GlobalSlot { Id = 1 });
        setup.Approvals.AddRange(
            new Approval { OrganizationId = "org", Id = "approval-before", RevisionId = "revision-before" },
            new Approval { OrganizationId = "org", Id = "approval-after", RevisionId = "revision-after" });
        await setup.SaveChangesAsync(timeout.Token);
    }
    var secret = Convert.ToHexString(System.Security.Cryptography.RandomNumberGenerator.GetBytes(32));
    var builder = WebApplication.CreateSlimBuilder();
    builder.WebHost.UseUrls("http://127.0.0.1:0");
    builder.Services.AddDbContext<AdmissionContext>(db => db.UseNpgsql(direct.ConnectionString));
    await using var api = builder.Build();
    ExperimentalWorkerEndpoint.Map(api, secret);
    await api.StartAsync(timeout.Token);
    var address = api.Services.GetRequiredService<IServer>().Features.Get<IServerAddressesFeature>()!.Addresses.Single();
    var claimUrl = address + "/internal/experimental/v2/claims";
    using var http = new HttpClient { Timeout = TimeSpan.FromSeconds(10) };
    async Task<HttpStatusCode> Claim(Guid eventId, Guid executionId, Guid attemptId)
    {
        using var request = new HttpRequestMessage(HttpMethod.Post, claimUrl) { Content = JsonContent.Create(new { eventId, executionId, attemptId }) };
        request.Headers.Authorization = new AuthenticationHeaderValue("Bearer", secret);
        using var response = await http.SendAsync(request, timeout.Token);
        return response.StatusCode;
    }
    var factory = new ConnectionFactory { Uri = new Uri(rabbit.GetConnectionString()), AutomaticRecoveryEnabled = false };
    await using var brokerConnection = await factory.CreateConnectionAsync(timeout.Token);
    await using var channel = await brokerConnection.CreateChannelAsync(new CreateChannelOptions(true, true), timeout.Token);
    foreach (var responseLost in new[] { false, true })
    {
        Console.WriteLine(responseLost ? "CAS — Réponse COMMIT du transfert interceptée" : "CAS — Coupure avant COMMIT du transfert");
        var suffix = responseLost ? "after" : "before";
        if (responseLost)
        {
            await using var reset = Db();
            (await reset.Slots.SingleAsync(timeout.Token)).ExecutionId = null; // Only the disposable test DB.
            await reset.SaveChangesAsync(timeout.Token);
        }
        Guid eventId, executionId;
        await using (var admissionDb = Db())
        {
            var admitted = await new PostgresAdmissionService(admissionDb).AdmitAsync(new("org", "request-" + suffix, "revision-" + suffix, "approval-" + suffix), timeout.Token);
            Check(admitted.Outcome == AdmissionOutcome.Accepted && admitted.ExecutionId.HasValue, "Admission synthétique persistée");
            executionId = admitted.ExecutionId!.Value;
            eventId = await admissionDb.Outbox.AsNoTracking().Where(x => x.ExecutionId == executionId).Select(x => x.Id).SingleAsync(timeout.Token);
        }
        var oldAttempt = Guid.NewGuid();
        var nextAttempt = Guid.NewGuid();
        var otherAttempt = Guid.NewGuid();
        var queue = "synapsia.handoff-loss." + Guid.NewGuid().ToString("N");
        await channel.QueueDeclareAsync(queue, durable: true, exclusive: false, autoDelete: false, cancellationToken: timeout.Token);
        var body = JsonSerializer.SerializeToUtf8Bytes(new { eventId, executionId });
        await channel.BasicPublishAsync("", queue, true, new BasicProperties { MessageId = eventId.ToString(), Persistent = true }, body, timeout.Token);
        using var owner = Worker(args[0], args[1], queue, rabbit.GetConnectionString(), claimUrl, secret, oldAttempt, true);
        if (!owner.Start()) throw new InvalidOperationException("Démarrage du worker initial impossible");
        var ownerError = owner.StandardError.ReadToEndAsync(timeout.Token);
        var release = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        try
        {
            var delivery = await owner.StandardOutput.ReadLineAsync(timeout.Token);
            Check(delivery is not null && delivery.StartsWith("DELIVERY ", StringComparison.Ordinal), "Le worker initial reçoit une livraison");
            using (var payload = JsonDocument.Parse(delivery![9..]))
                Check(payload.RootElement.GetProperty("eventId").GetGuid() == eventId && payload.RootElement.GetProperty("executionId").GetGuid() == executionId,
                    "Les identités de la livraison sont conformes");
            Check(await owner.StandardOutput.ReadLineAsync(timeout.Token) == "REDELIVERED false", "La première livraison est nouvelle");
            Check(await owner.StandardOutput.ReadLineAsync(timeout.Token) == "CLAIM_ACCEPTED", "La commande v2 est confirmée");
            Check(await owner.StandardOutput.ReadLineAsync(timeout.Token) == "CLAIM_STATUS created", "La tentative initiale crée la prise en charge");
            Check(await owner.StandardOutput.ReadLineAsync(timeout.Token) == "READY_BEFORE_ACK", "Le worker initial attend avant acquittement");
            using var proxy = new Process { StartInfo = new ProcessStartInfo(args[0])
            {
                UseShellExecute = false, RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true
            } };
            proxy.StartInfo.ArgumentList.Add(args[2]);
            proxy.StartInfo.ArgumentList.Add("--host"); proxy.StartInfo.ArgumentList.Add(direct.Host!);
            proxy.StartInfo.ArgumentList.Add("--port"); proxy.StartInfo.ArgumentList.Add(direct.Port.ToString());
            if (!proxy.Start()) throw new InvalidOperationException("Démarrage du proxy impossible");
            var proxyError = proxy.StandardError.ReadToEndAsync(timeout.Token);
            try
            {
                var ready = await proxy.StandardOutput.ReadLineAsync(timeout.Token);
                if (ready is null || !ready.StartsWith("READY ", StringComparison.Ordinal) || !int.TryParse(ready[6..], out var port))
                    throw new InvalidOperationException("Proxy non prêt : " + ready);
                async Task<string?> Command(string value)
                {
                    await proxy.StandardInput.WriteLineAsync(value.AsMemory(), timeout.Token);
                    await proxy.StandardInput.FlushAsync(timeout.Token);
                    return await proxy.StandardOutput.ReadLineAsync(timeout.Token);
                }
                var reached = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
                var proxied = new NpgsqlConnectionStringBuilder(direct.ConnectionString) { Host = "127.0.0.1", Port = port, SslMode = SslMode.Disable, Pooling = false };
                var proxiedOptions = new DbContextOptionsBuilder<AdmissionContext>().UseNpgsql(proxied.ConnectionString)
                    .AddInterceptors(new HandoffBarrier(reached, release)).Options;
                await using var transferDb = new AdmissionContext(proxiedOptions);
                await using var retryDb = Db();
                var transfer = new ExperimentalSupervisedRecovery(new ExperimentalWorkerRecovery(transferDb));
                var retry = new ExperimentalSupervisedRecovery(new ExperimentalWorkerRecovery(retryDb));
                // The association between the process handle and attempt remains a trusted test assertion.
                var ticket = transfer.RegisterLiveOwner(eventId, executionId, 1, oldAttempt, owner);
                var retryTicket = retry.RegisterLiveOwner(eventId, executionId, 1, oldAttempt, owner);
                Check(await transfer.TransferAfterObservedExitAsync(ticket, eventId, executionId, 1, nextAttempt, timeout.Token) == WorkerRecoveryResult.Rejected,
                    "Le transfert est refusé tant que le worker enregistré est vivant");
                owner.Kill(entireProcessTree: true);
                await owner.WaitForExitAsync(timeout.Token);
                Check(owner.HasExited, "Fin du worker initial confirmée avant acquittement");
                var operation = transfer.TransferAfterObservedExitAsync(ticket, eventId, executionId, 1, nextAttempt, timeout.Token);
                await reached.Task.WaitAsync(timeout.Token);
                await using (var observer = Db())
                    Check(await observer.WorkerClaims.CountAsync(x => x.EventId == eventId && x.ExecutionId == executionId && x.OwnerAttemptId == oldAttempt && x.PriorOwnerAttemptId == null && x.State == "claimed" && x.Generation == 1, timeout.Token) == 1,
                        "Le transfert préparé reste invisible");
                Check(await Command(responseLost ? "ARM" : "CLOSE") == (responseLost ? "ARMED" : "CLOSED"),
                    responseLost ? "Le proxy attend la réponse COMMIT" : "Le canal est fermé avant envoi du commit");
                release.TrySetResult();
                var failed = false;
                try { await operation.WaitAsync(timeout.Token); }
                catch (NpgsqlException) { failed = true; }
                catch (InvalidOperationException) { failed = true; }
                Check(failed, "Le transfert ne renvoie aucune confirmation");
                if (responseLost)
                    Check(await Command("WAIT") == "COMMIT_RESPONSE_INTERCEPTED", "La réponse COMMIT du transfert est interceptée");
                await using (var observer = Db())
                {
                    var row = await observer.WorkerClaims.AsNoTracking().SingleAsync(x => x.EventId == eventId, timeout.Token);
                    Check(row.ExecutionId == executionId && row.State == (responseLost ? "recovering" : "claimed") && row.Generation == (responseLost ? 2 : 1)
                          && row.OwnerAttemptId == (responseLost ? nextAttempt : oldAttempt) && row.PriorOwnerAttemptId == (responseLost ? oldAttempt : null),
                        "L'état durable et les identités sont relus indépendamment");
                }
                Check(await retry.TransferAfterObservedExitAsync(retryTicket, eventId, executionId, 1, nextAttempt, timeout.Token)
                      == (responseLost ? WorkerRecoveryResult.AlreadyRecovering : WorkerRecoveryResult.Recovered),
                    "La répétition retrouve ou effectue le transfert selon l'état durable");
                Check(await retry.TransferAfterObservedExitAsync(retryTicket, eventId, executionId, 1, nextAttempt, timeout.Token) == WorkerRecoveryResult.AlreadyRecovering,
                    "La répétition identique n'avance pas de nouveau la génération");
                Check(await retry.TransferAfterObservedExitAsync(retryTicket, eventId, executionId, 1, otherAttempt, timeout.Token) == WorkerRecoveryResult.Rejected,
                    "Un transfert vers une autre tentative est refusé");
            }
            finally
            {
                release.TrySetResult();
                if (!proxy.HasExited) { proxy.Kill(entireProcessTree: true); await proxy.WaitForExitAsync(); }
                var error = await proxyError;
                if (!string.IsNullOrWhiteSpace(error)) Console.Error.WriteLine("Proxy : " + error);
            }
            Check(await Claim(eventId, executionId, oldAttempt) == HttpStatusCode.Conflict, "L'ancienne tentative est refusée par la commande v2");
            Check(await Claim(eventId, executionId, otherAttempt) == HttpStatusCode.Conflict, "Une tentative non désignée est refusée par la commande v2");
            while ((await channel.QueueDeclarePassiveAsync(queue, timeout.Token)).MessageCount == 0)
                await Task.Delay(50, timeout.Token);
            using var successor = Worker(args[0], args[1], queue, rabbit.GetConnectionString(), claimUrl, secret, nextAttempt, false);
            if (!successor.Start()) throw new InvalidOperationException("Démarrage du worker de reprise impossible");
            var successorError = successor.StandardError.ReadToEndAsync(timeout.Token);
            try
            {
                var redelivery = await successor.StandardOutput.ReadLineAsync(timeout.Token);
                Check(redelivery is not null && redelivery.StartsWith("DELIVERY ", StringComparison.Ordinal), "Le worker désigné reçoit une livraison");
                using (var payload = JsonDocument.Parse(redelivery![9..]))
                    Check(payload.RootElement.GetProperty("eventId").GetGuid() == eventId && payload.RootElement.GetProperty("executionId").GetGuid() == executionId,
                        "Les identités de la redélivrance sont inchangées");
                Check(await successor.StandardOutput.ReadLineAsync(timeout.Token) == "REDELIVERED true", "RabbitMQ signale la redélivrance");
                Check(await successor.StandardOutput.ReadLineAsync(timeout.Token) == "CLAIM_ACCEPTED", "La tentative désignée reçoit confirmation");
                Check(await successor.StandardOutput.ReadLineAsync(timeout.Token) == "CLAIM_STATUS existing", "La tentative désignée retrouve le transfert");
                Check(await successor.StandardOutput.ReadLineAsync(timeout.Token) == "ACK_PROCESSED", "Le worker désigné acquitte le message");
            }
            finally
            {
                if (!successor.HasExited) { successor.Kill(entireProcessTree: true); await successor.WaitForExitAsync(); }
                var error = await successorError;
                if (!string.IsNullOrWhiteSpace(error)) Console.Error.WriteLine("Worker de reprise : " + error);
            }
            await using (var observer = Db())
                Check(await observer.WorkerInbox.CountAsync(x => x.EventId == eventId && x.ExecutionId == executionId, timeout.Token) == 1
                      && await observer.WorkerClaims.CountAsync(x => x.EventId == eventId && x.ExecutionId == executionId && x.OwnerAttemptId == nextAttempt && x.PriorOwnerAttemptId == oldAttempt && x.State == "recovering" && x.Generation == 2, timeout.Token) == 1
                      && await observer.WorkerClaims.CountAsync(x => x.EventId == eventId, timeout.Token) == 1,
                    "Une seule prise en charge liée à la tentative désignée est persistée");
            await channel.QueueDeclarePassiveAsync(queue, timeout.Token);
            Check(await channel.BasicGetAsync(queue, autoAck: false, cancellationToken: timeout.Token) is null, "Aucune nouvelle livraison après l'acquittement");
        }
        finally
        {
            release.TrySetResult();
            if (!owner.HasExited) { owner.Kill(entireProcessTree: true); await owner.WaitForExitAsync(); }
            var error = await ownerError;
            if (!string.IsNullOrWhiteSpace(error)) Console.Error.WriteLine("Worker initial : " + error);
        }
    }
    await api.StopAsync(timeout.Token);
    Console.WriteLine("Transfert incertain et redélivrance expérimentaux ; identité du processus, reprise produit et autorité cible non qualifiées.");
    return 0;
}
catch (Exception error)
{
    Console.Error.WriteLine($"ÉCHEC / NON CONCLUANT : {error.GetType().Name} : {error.Message}");
    return 1;
}

sealed class HandoffBarrier(TaskCompletionSource reached, TaskCompletionSource release) : DbTransactionInterceptor
{
    public override async ValueTask<InterceptionResult> TransactionCommittingAsync(
        DbTransaction transaction, TransactionEventData eventData, InterceptionResult result, CancellationToken cancellationToken = default)
    {
        reached.TrySetResult();
        await release.Task.WaitAsync(cancellationToken);
        return result;
    }
}
