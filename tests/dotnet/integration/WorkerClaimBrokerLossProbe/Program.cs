using System.Data.Common;
using RabbitMQ.Client;
using Testcontainers.RabbitMq;
using System.Diagnostics;
using System.Text.Json;
using Microsoft.AspNetCore.Builder;
using Microsoft.AspNetCore.Hosting;
using Microsoft.AspNetCore.Hosting.Server;
using Microsoft.AspNetCore.Hosting.Server.Features;
using Microsoft.EntityFrameworkCore;
using Microsoft.EntityFrameworkCore.Diagnostics;
using Microsoft.Extensions.DependencyInjection;
using Npgsql;
using Synapsia.Api;
using Synapsia.Application.Admission;
using Synapsia.Infrastructure.Admission;
using Testcontainers.PostgreSql;

if (args.Length != 3 || !File.Exists(args[0]) || !File.Exists(args[1]) || !File.Exists(args[2]))
{
    Console.Error.WriteLine("Usage: WorkerClaimBrokerLossProbe <python> <worker.py> <proxy.py>");
    return 2;
}
static void Check(bool condition, string message)
{
    if (!condition) throw new InvalidOperationException(message);
    Console.WriteLine("OK " + message);
}
static async Task<bool> WriteWithSessionAuthorization(NpgsqlConnection current, NpgsqlConnection authorized, int authorizedPid, Guid eventId, Guid executionId, CancellationToken token)
{
    if (!ReferenceEquals(current, authorized) || current.ProcessID != authorizedPid) return false;
    await using var insert = new NpgsqlCommand("INSERT INTO public.synthetic_recovery_effects (event_id, execution_id) VALUES (@event, @execution)", current);
    insert.Parameters.AddWithValue("event", eventId);
    insert.Parameters.AddWithValue("execution", executionId);
    await insert.ExecuteNonQueryAsync(token);
    return true;
}
static async Task ResolutionCommitDisconnect(string python, string proxyScript, string directConnection, Guid effectId, Guid executionId, string disposition, bool checkpoint, bool responseLost, CancellationToken token)
{
    var direct = new NpgsqlConnectionStringBuilder(directConnection);
    using var proxy = new Process { StartInfo = new ProcessStartInfo(python)
    {
        UseShellExecute = false, RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true
    } };
    proxy.StartInfo.ArgumentList.Add(proxyScript);
    proxy.StartInfo.ArgumentList.Add("--host"); proxy.StartInfo.ArgumentList.Add(direct.Host!);
    proxy.StartInfo.ArgumentList.Add("--port"); proxy.StartInfo.ArgumentList.Add(direct.Port.ToString());
    if (!proxy.Start()) throw new InvalidOperationException("Démarrage du proxy de résolution impossible");
    var proxyError = proxy.StandardError.ReadToEndAsync(token);
    try
    {
        var ready = await proxy.StandardOutput.ReadLineAsync(token);
        if (ready is null || !ready.StartsWith("READY ", StringComparison.Ordinal) || !int.TryParse(ready[6..], out var proxyPort))
            throw new InvalidOperationException("Proxy de résolution non prêt : " + ready);
        async Task<string?> Command(string command)
        {
            await proxy.StandardInput.WriteLineAsync(command.AsMemory(), token);
            await proxy.StandardInput.FlushAsync(token);
            return await proxy.StandardOutput.ReadLineAsync(token);
        }
        var proxied = new NpgsqlConnectionStringBuilder(directConnection) { Host = "127.0.0.1", Port = proxyPort, SslMode = SslMode.Disable, Pooling = false };
        await using var connection = new NpgsqlConnection(proxied.ConnectionString);
        await connection.OpenAsync(token);
        await using var tx = await connection.BeginTransactionAsync(token);
        await using (var update = new NpgsqlCommand("UPDATE synapsia_admission_experiment.synthetic_target_intent SET disposition = @disposition, checkpoint = @checkpoint WHERE effect_id = @effect AND execution_id = @execution AND disposition IS NULL AND checkpoint = false", connection, tx))
        {
            update.Parameters.AddWithValue("disposition", disposition);
            update.Parameters.AddWithValue("checkpoint", checkpoint);
            update.Parameters.AddWithValue("effect", effectId);
            update.Parameters.AddWithValue("execution", executionId);
            Check(await update.ExecuteNonQueryAsync(token) == 1, "Disposition et checkpoint sont préparés dans une transaction");
        }
        await using (var observer = new NpgsqlConnection(directConnection))
        {
            await observer.OpenAsync(token);
            await using var pending = new NpgsqlCommand("SELECT count(*) FROM synapsia_admission_experiment.synthetic_target_intent WHERE effect_id = @effect AND disposition IS NULL AND checkpoint = false", observer);
            pending.Parameters.AddWithValue("effect", effectId);
            Check((long)(await pending.ExecuteScalarAsync(token))! == 1, "La disposition non validée reste invisible indépendamment");
        }
        Check(await Command(responseLost ? "ARM" : "CLOSE") == (responseLost ? "ARMED" : "CLOSED"),
            responseLost ? "Le proxy de résolution attend la réponse COMMIT" : "Le canal interne du résolveur est fermé avant envoi du commit");
        var failed = false;
        try { await tx.CommitAsync(token); }
        catch (NpgsqlException) { failed = true; }
        catch (InvalidOperationException) { failed = true; }
        Check(failed, "Le résolveur ne reçoit aucune confirmation du commit");
        if (responseLost)
            Check(await Command("WAIT") == "COMMIT_RESPONSE_INTERCEPTED", "La réponse COMMIT du résolveur est interceptée");
    }
    finally
    {
        if (!proxy.HasExited) { proxy.Kill(entireProcessTree: true); await proxy.WaitForExitAsync(); }
        var error = await proxyError;
        if (!string.IsNullOrWhiteSpace(error)) Console.Error.WriteLine("Proxy de résolution : " + error);
    }
}
// Test-only guard: session lock remains held through the authority read and insert.
static async Task<string> GuardedSyntheticWrite(NpgsqlConnection target, string internalConnection, Guid eventId, Guid executionId, int generation, CancellationToken token, Func<Task>? afterAuthorityRead = null, Guid? effectId = null)
{
    await using var take = new NpgsqlCommand("SELECT pg_try_advisory_lock(7298106)", target);
    if (!(bool)(await take.ExecuteScalarAsync(token))!) return "lock_busy";
    try
    {
        await using var internalDb = new NpgsqlConnection(internalConnection);
        await internalDb.OpenAsync(token);
        await using var authority = new NpgsqlCommand("SELECT count(*) FROM synapsia_admission_experiment.\"WorkerClaims\" WHERE \"EventId\" = @event AND \"ExecutionId\" = @execution AND \"State\" = 'recovering' AND \"Generation\" = @generation", internalDb);
        authority.Parameters.AddWithValue("event", eventId);
        authority.Parameters.AddWithValue("execution", executionId);
        authority.Parameters.AddWithValue("generation", generation);
        if ((long)(await authority.ExecuteScalarAsync(token))! != 1) return "authority_denied";
        if (afterAuthorityRead is not null) await afterAuthorityRead();
        await using var insert = new NpgsqlCommand("INSERT INTO public.synthetic_recovery_effects (event_id, execution_id) VALUES (@event, @execution)", target);
        insert.Parameters.AddWithValue("event", effectId ?? eventId);
        insert.Parameters.AddWithValue("execution", executionId);
        await insert.ExecuteNonQueryAsync(token);
        return "written";
    }
    finally
    {
        await using var release = new NpgsqlCommand("SELECT pg_advisory_unlock(7298106)", target);
        if (!(bool)(await release.ExecuteScalarAsync(token))!) throw new InvalidOperationException("Verrou cible non libéré");
    }
}

try
{
    using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(600));
    await using var postgres = new PostgreSqlBuilder().WithImage("postgres:18.4").Build();
    await postgres.StartAsync(timeout.Token);
    await using var targetPostgres = new PostgreSqlBuilder().WithImage("postgres:18.4").Build();
    await targetPostgres.StartAsync(timeout.Token);
    var targetConnection = new NpgsqlConnectionStringBuilder(targetPostgres.GetConnectionString()) { Pooling = false, Timeout = 10, CommandTimeout = 10 };
    await using (var setupTarget = new NpgsqlConnection(targetConnection.ConnectionString))
    {
        await setupTarget.OpenAsync(timeout.Token);
        await using var create = new NpgsqlCommand("CREATE TABLE public.synthetic_recovery_effects (event_id uuid PRIMARY KEY, execution_id uuid NOT NULL)", setupTarget);
        await create.ExecuteNonQueryAsync(timeout.Token);
    }
    await using var rabbit = new RabbitMqBuilder().WithImage("rabbitmq:4.4.1").Build();
    await rabbit.StartAsync(timeout.Token);
    var factory = new ConnectionFactory { Uri = new Uri(rabbit.GetConnectionString()), AutomaticRecoveryEnabled = false };
    await using var connection = await factory.CreateConnectionAsync(timeout.Token);
    await using var channel = await connection.CreateChannelAsync(new CreateChannelOptions(true, true), timeout.Token);
    var queue = "synapsia.claim-loss." + Guid.NewGuid().ToString("N");
    await channel.QueueDeclareAsync(queue, durable: true, exclusive: false, autoDelete: false, cancellationToken: timeout.Token);
    var direct = new NpgsqlConnectionStringBuilder(postgres.GetConnectionString()) { Pooling = false, Timeout = 10, CommandTimeout = 10 };
    var options = new DbContextOptionsBuilder<AdmissionContext>().UseNpgsql(direct.ConnectionString).Options;
    AdmissionContext Db() => new(options);
    await using (var setup = Db())
    {
        Check(await setup.Database.EnsureCreatedAsync(timeout.Token), "Schéma expérimental initialisé");
        setup.Slots.Add(new GlobalSlot { Id = 1 });
        setup.Approvals.AddRange(
            new Approval { OrganizationId = "org", Id = "approval-before-commit", RevisionId = "revision-before-commit" },
            new Approval { OrganizationId = "org", Id = "approval-before-rollback", RevisionId = "revision-before-rollback" },
            new Approval { OrganizationId = "org", Id = "approval-after-commit", RevisionId = "revision-after-commit" },
            new Approval { OrganizationId = "org", Id = "approval-after-rollback", RevisionId = "revision-after-rollback" });
        await setup.SaveChangesAsync(timeout.Token);
        await setup.Database.ExecuteSqlRawAsync("CREATE TABLE synapsia_admission_experiment.synthetic_target_intent (effect_id uuid PRIMARY KEY, execution_id uuid NOT NULL, disposition text, checkpoint boolean NOT NULL DEFAULT false)", timeout.Token);
    }
    var secret = Convert.ToHexString(System.Security.Cryptography.RandomNumberGenerator.GetBytes(32));

    var firstScenario = true;
    foreach (var (afterCommit, rollbackRecovery) in new[] { (false, false), (false, true), (true, false), (true, true) })
    {
        var suffix = (afterCommit ? "after" : "before") + (rollbackRecovery ? "-rollback" : "-commit");
        Console.WriteLine(afterCommit ? "CAS — Réponse COMMIT PostgreSQL interceptée" : "CAS — Coupure PostgreSQL avant COMMIT");
        Console.WriteLine(rollbackRecovery ? "REPRISE — Annulation de la première transaction" : "REPRISE — Commit de la première transaction");
        if (!firstScenario)
        {
            await using var reset = Db();
            (await reset.Slots.SingleAsync(timeout.Token)).ExecutionId = null; // Only the disposable test DB.
            await reset.SaveChangesAsync(timeout.Token);
        }
        firstScenario = false;
        AdmissionResult admission;
        await using (var db = Db()) admission = await new PostgresAdmissionService(db).AdmitAsync(new("org", "request-" + suffix, "revision-" + suffix, "approval-" + suffix), timeout.Token);
        Check(admission.Outcome == AdmissionOutcome.Accepted && admission.ExecutionId is not null, "Admission synthétique persistée");
        OutboxEvent entry;
        await using (var db = Db()) entry = await db.Outbox.AsNoTracking().SingleAsync(x => x.ExecutionId == admission.ExecutionId, timeout.Token);

        var body = JsonSerializer.SerializeToUtf8Bytes(new { eventId = entry.Id, executionId = entry.ExecutionId });
        await channel.BasicPublishAsync("", queue, true, new BasicProperties { MessageId = entry.Id.ToString(), Persistent = true }, body, timeout.Token);
        using var proxy = new Process { StartInfo = new ProcessStartInfo(args[0])
        {
            UseShellExecute = false, RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true
        } };
        proxy.StartInfo.ArgumentList.Add(args[2]);
        proxy.StartInfo.ArgumentList.Add("--host"); proxy.StartInfo.ArgumentList.Add(direct.Host ?? throw new InvalidOperationException("Hôte PostgreSQL absent"));
        proxy.StartInfo.ArgumentList.Add("--port"); proxy.StartInfo.ArgumentList.Add(direct.Port.ToString());
        if (!proxy.Start()) throw new InvalidOperationException("Démarrage du proxy impossible");
        var stderr = proxy.StandardError.ReadToEndAsync(timeout.Token);
        try
        {
            var ready = await proxy.StandardOutput.ReadLineAsync(timeout.Token);
            if (ready is null || !ready.StartsWith("READY ", StringComparison.Ordinal) || !int.TryParse(ready[6..], out var proxyPort))
                throw new InvalidOperationException("Proxy non prêt : " + ready);
            async Task<string?> Command(string command)
            {
                await proxy.StandardInput.WriteLineAsync(command.AsMemory(), timeout.Token);
                await proxy.StandardInput.FlushAsync(timeout.Token);
                return await proxy.StandardOutput.ReadLineAsync(timeout.Token);
            }
            var reached = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
            var release = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
            var proxied = new NpgsqlConnectionStringBuilder(direct.ConnectionString) { Host = "127.0.0.1", Port = proxyPort, SslMode = SslMode.Disable, Pooling = false };
            var builder = WebApplication.CreateSlimBuilder();
            builder.WebHost.UseUrls("http://127.0.0.1:0");
            builder.Services.AddDbContext<AdmissionContext>(db => db.UseNpgsql(proxied.ConnectionString).AddInterceptors(new ClaimCommitBarrier(reached, release)));
            await using var api = builder.Build();
            ExperimentalWorkerEndpoint.Map(api, secret);
            await api.StartAsync(timeout.Token);
            var url = api.Services.GetRequiredService<IServer>().Features.Get<IServerAddressesFeature>()!.Addresses.Single() + "/internal/experimental/v1/claims";
            using var worker = new Process { StartInfo = new ProcessStartInfo(args[0])
            {
                UseShellExecute = false, RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true
            } };
            worker.StartInfo.ArgumentList.Add(args[1]);
            worker.StartInfo.ArgumentList.Add(queue);
            worker.StartInfo.Environment["SYNAPSIA_PROBE_BROKER"] = rabbit.GetConnectionString();
            worker.StartInfo.Environment["SYNAPSIA_PROBE_CLAIM_URL"] = url;
            worker.StartInfo.Environment["SYNAPSIA_PROBE_WORKER_SECRET"] = secret;
            worker.StartInfo.Environment["SYNAPSIA_PROBE_BARRIER"] = "";
            worker.StartInfo.Environment["SYNAPSIA_PROBE_DELIVERY_DETAILS"] = "";
            if (!worker.Start()) throw new InvalidOperationException("Démarrage du worker impossible");
            var workerError = worker.StandardError.ReadToEndAsync(timeout.Token);
            try
            {
                var delivered = await worker.StandardOutput.ReadLineAsync(timeout.Token);
                Check(delivered is not null && delivered.StartsWith("DELIVERY ", StringComparison.Ordinal), "Worker reçoit la livraison");
                using (var payload = JsonDocument.Parse(delivered![9..]))
                    Check(payload.RootElement.GetProperty("eventId").GetGuid() == entry.Id && payload.RootElement.GetProperty("executionId").GetGuid() == entry.ExecutionId, "Identités de la livraison vérifiées");
                await reached.Task.WaitAsync(timeout.Token);
                await using (var observer = Db())
                    Check(await observer.WorkerInbox.CountAsync(x => x.EventId == entry.Id, timeout.Token) == 0
                          && await observer.WorkerClaims.CountAsync(x => x.EventId == entry.Id, timeout.Token) == 0,
                        "Prise en charge préparée mais invisible avant commit");
                Check(await Command(afterCommit ? "ARM" : "CLOSE") == (afterCommit ? "ARMED" : "CLOSED"), "Coupure préparée à la frontière de commit");
                release.TrySetResult();
                await worker.WaitForExitAsync(timeout.Token);
                Check(worker.ExitCode != 0, "Worker terminé après échec de la commande HTTP");
                var remaining = await worker.StandardOutput.ReadToEndAsync(timeout.Token);
                Check(!remaining.Contains("CLAIM_ACCEPTED", StringComparison.Ordinal) && !remaining.Contains("ACK_PROCESSED", StringComparison.Ordinal), "Aucune confirmation ou acquittement signalé par le worker");
            }
            finally
            {
                release.TrySetResult();
                if (!worker.HasExited) { worker.Kill(entireProcessTree: true); await worker.WaitForExitAsync(); }
                var error = await workerError;
                if (!string.IsNullOrWhiteSpace(error)) Console.Error.WriteLine("Worker : " + error);
            }
            if (afterCommit)
                Check(await Command("WAIT") == "COMMIT_RESPONSE_INTERCEPTED", "Réponse COMMIT PostgreSQL interceptée");
            else Console.WriteLine("OK Canal fermé avant l'envoi du commit");
            await api.StopAsync(timeout.Token);

            await using (var observer = Db())
            {
                var inbox = await observer.WorkerInbox.CountAsync(x => x.EventId == entry.Id, timeout.Token);
                var work = await observer.WorkerClaims.CountAsync(x => x.EventId == entry.Id, timeout.Token);
                Check(inbox == (afterCommit ? 1 : 0) && work == inbox, "État durable relu sur une connexion indépendante");
            }

            var retryBuilder = WebApplication.CreateSlimBuilder();
            retryBuilder.WebHost.UseUrls("http://127.0.0.1:0");
            retryBuilder.Services.AddDbContext<AdmissionContext>(db => db.UseNpgsql(direct.ConnectionString));
            await using var retryApi = retryBuilder.Build();
            ExperimentalWorkerEndpoint.Map(retryApi, secret);
            await retryApi.StartAsync(timeout.Token);
            var retryUrl = retryApi.Services.GetRequiredService<IServer>().Features.Get<IServerAddressesFeature>()!.Addresses.Single() + "/internal/experimental/v1/claims";
            foreach (var finalWorker in new[] { false, true })
            {
                while ((await channel.QueueDeclarePassiveAsync(queue, timeout.Token)).MessageCount == 0)
                {
                    timeout.Token.ThrowIfCancellationRequested();
                    await Task.Delay(50, timeout.Token);
                }
                using var retryWorker = new Process { StartInfo = new ProcessStartInfo(args[0])
                {
                    UseShellExecute = false, RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true
                } };
                retryWorker.StartInfo.ArgumentList.Add(args[1]);
                retryWorker.StartInfo.ArgumentList.Add(queue);
                retryWorker.StartInfo.Environment["SYNAPSIA_PROBE_BROKER"] = rabbit.GetConnectionString();
                retryWorker.StartInfo.Environment["SYNAPSIA_PROBE_CLAIM_URL"] = retryUrl;
                retryWorker.StartInfo.Environment["SYNAPSIA_PROBE_WORKER_SECRET"] = secret;
                retryWorker.StartInfo.Environment["SYNAPSIA_PROBE_BARRIER"] = finalWorker ? "" : "before_ack";
                retryWorker.StartInfo.Environment["SYNAPSIA_PROBE_DELIVERY_DETAILS"] = "1";
                if (!retryWorker.Start()) throw new InvalidOperationException("Démarrage du worker de reprise impossible");
                var retryError = retryWorker.StandardError.ReadToEndAsync(timeout.Token);
                try
                {
                    var delivered = await retryWorker.StandardOutput.ReadLineAsync(timeout.Token);
                    Check(delivered is not null && delivered.StartsWith("DELIVERY ", StringComparison.Ordinal), finalWorker ? "Le troisième worker reçoit une livraison" : "Le second worker reçoit une livraison");
                    using (var payload = JsonDocument.Parse(delivered![9..]))
                        Check(payload.RootElement.GetProperty("eventId").GetGuid() == entry.Id && payload.RootElement.GetProperty("executionId").GetGuid() == entry.ExecutionId, "Identités de la redélivrance vérifiées");
                    Check(await retryWorker.StandardOutput.ReadLineAsync(timeout.Token) == "REDELIVERED true", "RabbitMQ signale une redélivrance au worker");
                    Check(await retryWorker.StandardOutput.ReadLineAsync(timeout.Token) == "CLAIM_ACCEPTED", "La commande de prise en charge est confirmée au worker");
                    Check(await retryWorker.StandardOutput.ReadLineAsync(timeout.Token) == (finalWorker || afterCommit ? "CLAIM_STATUS existing" : "CLAIM_STATUS created"), "La commande retrouve ou crée la prise en charge selon le commit durable");
                    if (finalWorker)
                    {
                        Check(await retryWorker.StandardOutput.ReadLineAsync(timeout.Token) == "ACK_PROCESSED", "L'acquittement du troisième worker est traité par le broker");
                        retryWorker.Kill(entireProcessTree: true);
                        await retryWorker.WaitForExitAsync(timeout.Token);
                        Check(retryWorker.HasExited, "Fin du troisième worker confirmée après acquittement");
                    }
                    else
                    {
                        Check(await retryWorker.StandardOutput.ReadLineAsync(timeout.Token) == "READY_BEFORE_ACK", "Le second worker attend avant acquittement");
                        await using (var observer = Db())
                            Check(await observer.WorkerInbox.CountAsync(x => x.EventId == entry.Id && x.ExecutionId == entry.ExecutionId, timeout.Token) == 1
                                  && await observer.WorkerClaims.CountAsync(x => x.EventId == entry.Id && x.ExecutionId == entry.ExecutionId, timeout.Token) == 1,
                                "La prise en charge est durable avant interruption du second worker");
                        retryWorker.Kill(entireProcessTree: true);
                        await retryWorker.WaitForExitAsync(timeout.Token);
                        Check(retryWorker.HasExited, "Fin du second worker confirmée avant acquittement");
                        var remaining = await retryWorker.StandardOutput.ReadToEndAsync(timeout.Token);
                        Check(!remaining.Contains("ACK_PROCESSED", StringComparison.Ordinal), "Le second worker n'a pas signalé d'acquittement");
                    }
                }
                finally
                {
                    if (!retryWorker.HasExited) { retryWorker.Kill(entireProcessTree: true); await retryWorker.WaitForExitAsync(); }
                    var error = await retryError;
                    if (!string.IsNullOrWhiteSpace(error)) Console.Error.WriteLine("Worker de reprise : " + error);
                }
            }
            await channel.QueueDeclarePassiveAsync(queue, timeout.Token);
            Check(await channel.BasicGetAsync(queue, autoAck: false, cancellationToken: timeout.Token) is null, "Aucune livraison supplémentaire");
            await retryApi.StopAsync(timeout.Token);
            await using (var observer = Db())
                Check(await observer.WorkerInbox.CountAsync(x => x.EventId == entry.Id && x.ExecutionId == entry.ExecutionId, timeout.Token) == 1
                      && await observer.WorkerClaims.CountAsync(x => x.EventId == entry.Id && x.ExecutionId == entry.ExecutionId, timeout.Token) == 1,
                    "Une seule entrée inbox et une seule prise en charge persistées");
            Console.WriteLine("CAS — Reprises synthétiques concurrentes après acquittement et fin confirmée");
            await using (var observer = Db())
                Check(await observer.WorkerClaims.CountAsync(x => x.EventId == entry.Id && x.ExecutionId == entry.ExecutionId && x.State == "claimed" && x.Generation == 1, timeout.Token) == 1,
                    "Le travail pris en charge reste durable après la fin du worker");
            var recoveryPrepared = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
            var recoveryRelease = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
            var firstRecoveryOptions = new DbContextOptionsBuilder<AdmissionContext>().UseNpgsql(direct.ConnectionString)
                .AddInterceptors(new RecoveryCommitBarrier(recoveryPrepared, recoveryRelease, rollbackRecovery)).Options;
            await using (var first = new AdmissionContext(firstRecoveryOptions))
            await using (var second = Db())
            await using (var control = new NpgsqlConnection(direct.ConnectionString))
            {
                await first.Database.OpenConnectionAsync(timeout.Token);
                await second.Database.OpenConnectionAsync(timeout.Token);
                await control.OpenAsync(timeout.Token);
                var firstPid = ((NpgsqlConnection)first.Database.GetDbConnection()).ProcessID;
                var secondPid = ((NpgsqlConnection)second.Database.GetDbConnection()).ProcessID;
                var firstService = new ExperimentalWorkerRecovery(first);
                var secondService = new ExperimentalWorkerRecovery(second);
                Check(await secondService.RecoverAfterConfirmedExitAsync(entry.Id, entry.ExecutionId, 1, false, timeout.Token) == WorkerRecoveryResult.Rejected,
                    "La reprise est refusée sans fin confirmée par l'appelant");
                Check(await secondService.RecoverAfterConfirmedExitAsync(entry.Id, Guid.NewGuid(), 1, true, timeout.Token) == WorkerRecoveryResult.Rejected,
                    "Une identité d'exécution incompatible est refusée");
                Check(await secondService.RecoverAfterConfirmedExitAsync(entry.Id, entry.ExecutionId, 2, true, timeout.Token) == WorkerRecoveryResult.Rejected,
                    "Une génération inattendue est refusée");
                var firstAttempt = firstService.RecoverAfterConfirmedExitAsync(entry.Id, entry.ExecutionId, 1, true, timeout.Token);
                await recoveryPrepared.Task.WaitAsync(timeout.Token);
                Check(true, "Le composant prépare la première reprise sans commit");
                var concurrent = secondService.RecoverAfterConfirmedExitAsync(entry.Id, entry.ExecutionId, 1, true, timeout.Token);
                while (true)
                {
                    timeout.Token.ThrowIfCancellationRequested();
                    if (concurrent.IsCompleted) throw new InvalidOperationException("La seconde reprise n'a pas attendu le verrou");
                    await using var query = new NpgsqlCommand("SELECT @blocker = ANY(pg_blocking_pids(@blocked))", control);
                    query.Parameters.AddWithValue("blocker", firstPid);
                    query.Parameters.AddWithValue("blocked", secondPid);
                    if ((bool)(await query.ExecuteScalarAsync(timeout.Token))!) break;
                    await Task.Delay(50, timeout.Token);
                }
                Check(true, "PostgreSQL confirme que la seconde reprise attend la première");
                await using (var observer = Db())
                    Check(await observer.WorkerClaims.CountAsync(x => x.EventId == entry.Id && x.ExecutionId == entry.ExecutionId && x.State == "claimed" && x.Generation == 1, timeout.Token) == 1,
                        "La reprise non validée reste invisible sur une connexion indépendante");
                recoveryRelease.TrySetResult();
                if (rollbackRecovery)
                {
                    var aborted = false;
                    try { await firstAttempt.WaitAsync(timeout.Token); }
                    catch (SyntheticRecoveryAbortException) { aborted = true; }
                    Check(aborted, "La première reprise est annulée avant commit");
                    Check(await concurrent.WaitAsync(timeout.Token) == WorkerRecoveryResult.Recovered, "Après rollback de la première reprise, la seconde reprend le travail");
                }
                else
                {
                    Check(await firstAttempt.WaitAsync(timeout.Token) == WorkerRecoveryResult.Recovered, "La première reprise est validée par le composant");
                    Check(await concurrent.WaitAsync(timeout.Token) == WorkerRecoveryResult.AlreadyRecovering, "La seconde reprise constate le travail déjà en reprise");
                }
                Check(await secondService.RecoverAfterConfirmedExitAsync(entry.Id, entry.ExecutionId, 1, true, timeout.Token) == WorkerRecoveryResult.AlreadyRecovering,
                    "Une répétition constate la reprise sans nouvelle génération");
            }
            await using (var observer = Db())
                Check(await observer.WorkerInbox.CountAsync(x => x.EventId == entry.Id && x.ExecutionId == entry.ExecutionId, timeout.Token) == 1
                      && await observer.WorkerClaims.CountAsync(x => x.EventId == entry.Id && x.ExecutionId == entry.ExecutionId && x.State == "recovering" && x.Generation == 2, timeout.Token) == 1
                      && await observer.WorkerClaims.CountAsync(x => x.EventId == entry.Id, timeout.Token) == 1,
                    "Une seule entrée inbox et un seul travail en reprise sont persistés");
            Check(await channel.BasicGetAsync(queue, autoAck: false, cancellationToken: timeout.Token) is null, "La reprise ne dépend d'aucune nouvelle livraison");
            Console.WriteLine("CAS — Garde synthétique et verrou cible de session");
            await using (var holder = new NpgsqlConnection(targetConnection.ConnectionString))
            await using (var writer = new NpgsqlConnection(targetConnection.ConnectionString))
            await using (var targetObserver = new NpgsqlConnection(targetConnection.ConnectionString))
            {
                await holder.OpenAsync(timeout.Token);
                await writer.OpenAsync(timeout.Token);
                await targetObserver.OpenAsync(timeout.Token);
                await using (var take = new NpgsqlCommand("SELECT pg_try_advisory_lock(7298106)", holder))
                    Check((bool)(await take.ExecuteScalarAsync(timeout.Token))!, "La session concurrente détient le verrou cible");
                Check(await GuardedSyntheticWrite(writer, direct.ConnectionString, entry.Id, entry.ExecutionId, 2, timeout.Token) == "lock_busy", "La garde refuse l'écriture tant que le verrou cible est détenu");
                async Task<long> CountTarget()
                {
                    await using var count = new NpgsqlCommand("SELECT count(*) FROM public.synthetic_recovery_effects WHERE event_id = @event", targetObserver);
                    count.Parameters.AddWithValue("event", entry.Id);
                    return (long)(await count.ExecuteScalarAsync(timeout.Token))!;
                }
                Check(await CountTarget() == 0, "Aucun effet cible malgré la reprise en base interne");
                await using (var unlockHolder = new NpgsqlCommand("SELECT pg_advisory_unlock(7298106)", holder))
                    Check((bool)(await unlockHolder.ExecuteScalarAsync(timeout.Token))!, "La session concurrente libère le verrou cible");
                Check(await GuardedSyntheticWrite(writer, direct.ConnectionString, entry.Id, entry.ExecutionId, 1, timeout.Token) == "authority_denied", "La garde refuse la génération périmée même avec le verrou");
                Check(await CountTarget() == 0, "La génération périmée ne produit aucun effet cible");
                Console.WriteLine("CAS — Perte de la session cible avant écriture");
                await using (var lostSession = new NpgsqlConnection(targetConnection.ConnectionString))
                await using (var newSession = new NpgsqlConnection(targetConnection.ConnectionString))
                {
                    await lostSession.OpenAsync(timeout.Token);
                    await newSession.OpenAsync(timeout.Token);
                    await using (var acquireLost = new NpgsqlCommand("SELECT pg_try_advisory_lock(7298106)", lostSession))
                        Check((bool)(await acquireLost.ExecuteScalarAsync(timeout.Token))!, "La session initiale acquiert le verrou cible");
                    var originalPid = lostSession.ProcessID;
                    // This test-only authorization is bound to the exact connection instance and backend.
                    var authorizedConnection = lostSession;
                    var authorizedPid = originalPid;
                    await using (var terminate = new NpgsqlCommand("SELECT pg_terminate_backend(@pid)", targetObserver))
                    {
                        terminate.Parameters.AddWithValue("pid", originalPid);
                        Check((bool)(await terminate.ExecuteScalarAsync(timeout.Token))!, "La terminaison de la session cible est demandée");
                    }
                    while (true)
                    {
                        await using var exists = new NpgsqlCommand("SELECT EXISTS (SELECT 1 FROM pg_stat_activity WHERE pid = @pid)", targetObserver);
                        exists.Parameters.AddWithValue("pid", originalPid);
                        if (!(bool)(await exists.ExecuteScalarAsync(timeout.Token))!) break;
                        await Task.Delay(50, timeout.Token);
                    }
                    Check(true, "La disparition de la session cible est confirmée indépendamment");
                    var rejectedByConnection = false;
                    try
                    {
                        await using var probe = new NpgsqlCommand("SELECT 1", lostSession);
                        await probe.ExecuteScalarAsync(timeout.Token);
                    }
                    catch (NpgsqlException) { rejectedByConnection = true; }
                    catch (InvalidOperationException) { rejectedByConnection = true; }
                    Check(rejectedByConnection, "L'ancienne connexion ne peut plus exécuter de commande");
                    await using (var acquireNew = new NpgsqlCommand("SELECT pg_try_advisory_lock(7298106)", newSession))
                        Check((bool)(await acquireNew.ExecuteScalarAsync(timeout.Token))!, "Une nouvelle session acquiert le verrou libéré");
                    Check(authorizedPid != newSession.ProcessID && !await WriteWithSessionAuthorization(newSession, authorizedConnection, authorizedPid, entry.Id, entry.ExecutionId, timeout.Token),
                        "La garde expérimentale refuse l'autorisation liée à l'ancienne session");
                    Check(await CountTarget() == 0, "Aucun effet cible après la perte et la reconnexion");
                    await using (var unlockNew = new NpgsqlCommand("SELECT pg_advisory_unlock(7298106)", newSession))
                        Check((bool)(await unlockNew.ExecuteScalarAsync(timeout.Token))!, "La nouvelle session libère le verrou cible");
                }
                Check(await GuardedSyntheticWrite(writer, direct.ConnectionString, entry.Id, entry.ExecutionId, 2, timeout.Token) == "written", "La garde autorise l'écriture avec verrou et génération courante");
                Check(await CountTarget() == 1, "Une seule écriture synthétique est visible indépendamment");
                Console.WriteLine("CAS — Changement d'autorité après lecture sans coordination cible");
                var raceEffectId = Guid.NewGuid();
                var generationAdvanced = false;
                async Task AdvanceGenerationWithoutTargetLock()
                {
                    await using var changer = Db();
                    var changed = await changer.WorkerClaims.Where(x => x.EventId == entry.Id && x.ExecutionId == entry.ExecutionId && x.State == "recovering" && x.Generation == 2)
                        .ExecuteUpdateAsync(s => s.SetProperty(x => x.Generation, 3), timeout.Token);
                    Check(changed == 1, "La génération interne est modifiée après la lecture, sans acquérir le verrou cible");
                    await using var verify = Db();
                    generationAdvanced = await verify.WorkerClaims.CountAsync(x => x.EventId == entry.Id && x.ExecutionId == entry.ExecutionId && x.Generation == 3, timeout.Token) == 1;
                    Check(generationAdvanced, "La nouvelle génération est visible indépendamment avant l'écriture");
                }
                Check(await GuardedSyntheticWrite(writer, direct.ConnectionString, entry.Id, entry.ExecutionId, 2, timeout.Token, AdvanceGenerationWithoutTargetLock, raceEffectId) == "written",
                    "La garde à lecture unique écrit malgré le changement de génération");
                await using (var raceCount = new NpgsqlCommand("SELECT count(*) FROM public.synthetic_recovery_effects WHERE event_id = @event AND execution_id = @execution", targetObserver))
                {
                    raceCount.Parameters.AddWithValue("event", raceEffectId);
                    raceCount.Parameters.AddWithValue("execution", entry.ExecutionId);
                    Check(generationAdvanced && (long)(await raceCount.ExecuteScalarAsync(timeout.Token))! == 1,
                        "La limite de la garde est confirmée par lecture indépendante de la cible");
                }
                Console.WriteLine("CAS — Transfert coordonné par le verrou cible");
                var coordinatedEffectId = Guid.NewGuid();
                var deniedEffectId = Guid.NewGuid();
                async Task AttemptTransferWhileWriterHoldsLock()
                {
                    await using var tryTake = new NpgsqlCommand("SELECT pg_try_advisory_lock(7298106)", holder);
                    Check(!(bool)(await tryTake.ExecuteScalarAsync(timeout.Token))!, "Le transfert coordonné ne prend pas le verrou détenu par le premier acteur");
                    await using var verify = Db();
                    Check(await verify.WorkerClaims.CountAsync(x => x.EventId == entry.Id && x.ExecutionId == entry.ExecutionId && x.Generation == 3, timeout.Token) == 1,
                        "La génération reste inchangée pendant le refus du verrou");
                }
                Check(await GuardedSyntheticWrite(writer, direct.ConnectionString, entry.Id, entry.ExecutionId, 3, timeout.Token, AttemptTransferWhileWriterHoldsLock, coordinatedEffectId) == "written",
                    "Le premier acteur écrit sous verrou avec la génération courante");
                await using (var count = new NpgsqlCommand("SELECT count(*) FROM public.synthetic_recovery_effects WHERE event_id = @event AND execution_id = @execution", targetObserver))
                {
                    count.Parameters.AddWithValue("event", coordinatedEffectId);
                    count.Parameters.AddWithValue("execution", entry.ExecutionId);
                    Check((long)(await count.ExecuteScalarAsync(timeout.Token))! == 1, "L'écriture précédant le transfert est visible indépendamment");
                }
                await using (var acquireTransfer = new NpgsqlCommand("SELECT pg_try_advisory_lock(7298106)", holder))
                    Check((bool)(await acquireTransfer.ExecuteScalarAsync(timeout.Token))!, "Le transfert acquiert le verrou après libération");
                try
                {
                    await using var changer = Db();
                    var changed = await changer.WorkerClaims.Where(x => x.EventId == entry.Id && x.ExecutionId == entry.ExecutionId && x.State == "recovering" && x.Generation == 3)
                        .ExecuteUpdateAsync(s => s.SetProperty(x => x.Generation, 4), timeout.Token);
                    Check(changed == 1, "Le transfert sous verrou avance la génération");
                }
                finally
                {
                    await using var unlockTransfer = new NpgsqlCommand("SELECT pg_advisory_unlock(7298106)", holder);
                    if (!(bool)(await unlockTransfer.ExecuteScalarAsync(timeout.Token))!) throw new InvalidOperationException("Verrou du transfert non libéré");
                }
                await using (var verify = Db())
                    Check(await verify.WorkerClaims.CountAsync(x => x.EventId == entry.Id && x.ExecutionId == entry.ExecutionId && x.Generation == 4, timeout.Token) == 1,
                        "La nouvelle génération est visible indépendamment");
                Check(await GuardedSyntheticWrite(writer, direct.ConnectionString, entry.Id, entry.ExecutionId, 3, timeout.Token, effectId: deniedEffectId) == "authority_denied",
                    "Après transfert, la garde refuse l'ancienne génération");
                await using (var count = new NpgsqlCommand("SELECT count(*) FROM public.synthetic_recovery_effects WHERE event_id = @event", targetObserver))
                {
                    count.Parameters.AddWithValue("event", deniedEffectId);
                    Check((long)(await count.ExecuteScalarAsync(timeout.Token))! == 0, "Aucun effet cible avec l'ancienne génération après transfert");
                }
                Console.WriteLine("CAS — Perte de session pendant la course coordonnée");
                var lateEffectId = Guid.NewGuid();
                await using (var oldActor = new NpgsqlConnection(targetConnection.ConnectionString))
                await using (var reconnectedActor = new NpgsqlConnection(targetConnection.ConnectionString))
                {
                    await oldActor.OpenAsync(timeout.Token);
                    await reconnectedActor.OpenAsync(timeout.Token);
                    await using (var acquireOld = new NpgsqlCommand("SELECT pg_try_advisory_lock(7298106)", oldActor))
                        Check((bool)(await acquireOld.ExecuteScalarAsync(timeout.Token))!, "L'acteur initial détient le verrou avant interruption");
                    var oldPid = oldActor.ProcessID;
                    await using (var attempt = new NpgsqlCommand("SELECT pg_try_advisory_lock(7298106)", holder))
                        Check(!(bool)(await attempt.ExecuteScalarAsync(timeout.Token))!, "Le transfert est refusé tant que la session initiale détient le verrou");
                    await using (var before = Db())
                        Check(await before.WorkerClaims.CountAsync(x => x.EventId == entry.Id && x.ExecutionId == entry.ExecutionId && x.Generation == 4, timeout.Token) == 1,
                            "La génération initiale reste courante avant interruption");
                    await using (var terminate = new NpgsqlCommand("SELECT pg_terminate_backend(@pid)", targetObserver))
                    {
                        terminate.Parameters.AddWithValue("pid", oldPid);
                        Check((bool)(await terminate.ExecuteScalarAsync(timeout.Token))!, "La terminaison de la session initiale est demandée");
                    }
                    while (true)
                    {
                        await using var exists = new NpgsqlCommand("SELECT EXISTS (SELECT 1 FROM pg_stat_activity WHERE pid = @pid)", targetObserver);
                        exists.Parameters.AddWithValue("pid", oldPid);
                        if (!(bool)(await exists.ExecuteScalarAsync(timeout.Token))!) break;
                        await Task.Delay(50, timeout.Token);
                    }
                    Check(true, "La fin de la session initiale est confirmée indépendamment");
                    var oldConnectionRejected = false;
                    try
                    {
                        await using var oldProbe = new NpgsqlCommand("SELECT 1", oldActor);
                        await oldProbe.ExecuteScalarAsync(timeout.Token);
                    }
                    catch (NpgsqlException) { oldConnectionRejected = true; }
                    catch (InvalidOperationException) { oldConnectionRejected = true; }
                    Check(oldConnectionRejected, "L'ancienne connexion ne peut plus exécuter de commande");
                    await using (var acquireTransfer = new NpgsqlCommand("SELECT pg_try_advisory_lock(7298106)", holder))
                        Check((bool)(await acquireTransfer.ExecuteScalarAsync(timeout.Token))!, "Le transfert acquiert le verrou après perte de session");
                    try
                    {
                        await using var changer = Db();
                        var changed = await changer.WorkerClaims.Where(x => x.EventId == entry.Id && x.ExecutionId == entry.ExecutionId && x.State == "recovering" && x.Generation == 4)
                            .ExecuteUpdateAsync(s => s.SetProperty(x => x.Generation, 5), timeout.Token);
                        Check(changed == 1, "Le transfert avance la génération sous verrou");
                        Check(await GuardedSyntheticWrite(reconnectedActor, direct.ConnectionString, entry.Id, entry.ExecutionId, 4, timeout.Token, effectId: lateEffectId) == "lock_busy",
                            "L'acteur reconnecté ne prend pas le verrou pendant le transfert");
                    }
                    finally
                    {
                        await using var unlock = new NpgsqlCommand("SELECT pg_advisory_unlock(7298106)", holder);
                        if (!(bool)(await unlock.ExecuteScalarAsync(timeout.Token))!) throw new InvalidOperationException("Verrou du transfert non libéré");
                    }
                    await using (var verify = Db())
                        Check(await verify.WorkerClaims.CountAsync(x => x.EventId == entry.Id && x.ExecutionId == entry.ExecutionId && x.Generation == 5, timeout.Token) == 1,
                            "La génération transférée est confirmée indépendamment");
                    await using (var acquireRetry = new NpgsqlCommand("SELECT pg_try_advisory_lock(7298106)", reconnectedActor))
                        Check((bool)(await acquireRetry.ExecuteScalarAsync(timeout.Token))!, "L'acteur reconnecté prend le verrou après le transfert");
                    Check(!await WriteWithSessionAuthorization(reconnectedActor, oldActor, oldPid, lateEffectId, entry.ExecutionId, timeout.Token),
                        "L'autorisation liée à la session perdue est refusée après transfert");
                    await using (var unlock = new NpgsqlCommand("SELECT pg_advisory_unlock(7298106)", reconnectedActor))
                        Check((bool)(await unlock.ExecuteScalarAsync(timeout.Token))!, "L'acteur reconnecté libère le verrou");
                    Check(await GuardedSyntheticWrite(reconnectedActor, direct.ConnectionString, entry.Id, entry.ExecutionId, 4, timeout.Token, effectId: lateEffectId) == "authority_denied",
                        "La génération antérieure reste refusée après libération du verrou");
                    await using var count = new NpgsqlCommand("SELECT count(*) FROM public.synthetic_recovery_effects WHERE event_id = @event", targetObserver);
                    count.Parameters.AddWithValue("event", lateEffectId);
                    Check((long)(await count.ExecuteScalarAsync(timeout.Token))! == 0, "Aucun effet tardif de l'acteur initial n'est visible");
                }
                var baseGeneration = 5;
                foreach (var committed in new[] { false, true })
                {
                    Console.WriteLine(committed ? "CAS — Interruption après commit du transfert" : "CAS — Interruption avant commit du transfert");
                    var effectId = Guid.NewGuid();
                    await using (var transferTarget = new NpgsqlConnection(targetConnection.ConnectionString))
                    await using (var transferDb = Db())
                    {
                        await transferTarget.OpenAsync(timeout.Token);
                        await using (var acquire = new NpgsqlCommand("SELECT pg_try_advisory_lock(7298106)", transferTarget))
                            Check((bool)(await acquire.ExecuteScalarAsync(timeout.Token))!, "Le transfert détient le verrou cible");
                        await using var tx = await transferDb.Database.BeginTransactionAsync(timeout.Token);
                        var prepared = await transferDb.WorkerClaims.Where(x => x.EventId == entry.Id && x.ExecutionId == entry.ExecutionId && x.State == "recovering" && x.Generation == baseGeneration)
                            .ExecuteUpdateAsync(s => s.SetProperty(x => x.Generation, baseGeneration + 1), timeout.Token);
                        Check(prepared == 1, "La nouvelle génération est préparée sans écriture cible");
                        await using (var observer = Db())
                            Check(await observer.WorkerClaims.CountAsync(x => x.EventId == entry.Id && x.Generation == baseGeneration, timeout.Token) == 1,
                                "La génération non validée reste invisible");
                        if (committed)
                        {
                            await tx.CommitAsync(timeout.Token);
                            Check(true, "Le commit du transfert est confirmé avant interruption");
                        }
                        // Disposal closes the transaction and physically closes the target session.
                    }
                    Check(true, committed ? "Sessions du transfert fermées après commit" : "Sessions du transfert fermées avant commit ; transaction annulée");
                    await using (var observer = Db())
                        Check(await observer.WorkerClaims.CountAsync(x => x.EventId == entry.Id && x.Generation == baseGeneration + (committed ? 1 : 0), timeout.Token) == 1,
                            "La génération durable correspond à la frontière de commit");
                    await using (var count = new NpgsqlCommand("SELECT count(*) FROM public.synthetic_recovery_effects WHERE event_id = @event", targetObserver))
                    {
                        count.Parameters.AddWithValue("event", effectId);
                        Check((long)(await count.ExecuteScalarAsync(timeout.Token))! == 0, "Aucune écriture du transfert interrompu n'est visible");
                    }
                    var observedGeneration = baseGeneration + (committed ? 1 : 0);
                    await using (var recoveryTarget = new NpgsqlConnection(targetConnection.ConnectionString))
                    {
                        await recoveryTarget.OpenAsync(timeout.Token);
                        await using (var acquire = new NpgsqlCommand("SELECT pg_try_advisory_lock(7298106)", recoveryTarget))
                            Check((bool)(await acquire.ExecuteScalarAsync(timeout.Token))!, "La reprise acquiert le verrou libéré");
                        await using (var recoveryDb = Db())
                        {
                            var observed = await recoveryDb.WorkerClaims.AsNoTracking().SingleAsync(x => x.EventId == entry.Id && x.ExecutionId == entry.ExecutionId, timeout.Token);
                            Check(observed.State == "recovering" && observed.Generation == observedGeneration, "La reprise relit l'état durable sous verrou cible");
                            var transferred = await recoveryDb.WorkerClaims.Where(x => x.EventId == entry.Id && x.ExecutionId == entry.ExecutionId && x.State == "recovering" && x.Generation == observedGeneration)
                                .ExecuteUpdateAsync(s => s.SetProperty(x => x.Generation, observedGeneration + 1), timeout.Token);
                            Check(transferred == 1, "La reprise enregistre une nouvelle génération sous verrou");
                        }
                        await using (var insert = new NpgsqlCommand("INSERT INTO public.synthetic_recovery_effects (event_id, execution_id) VALUES (@event, @execution)", recoveryTarget))
                        {
                            insert.Parameters.AddWithValue("event", effectId);
                            insert.Parameters.AddWithValue("execution", entry.ExecutionId);
                            await insert.ExecuteNonQueryAsync(timeout.Token);
                        }
                        await using (var unlock = new NpgsqlCommand("SELECT pg_advisory_unlock(7298106)", recoveryTarget))
                            Check((bool)(await unlock.ExecuteScalarAsync(timeout.Token))!, "La reprise libère le verrou après écriture");
                    }
                    await using (var observer = Db())
                        Check(await observer.WorkerClaims.CountAsync(x => x.EventId == entry.Id && x.Generation == observedGeneration + 1, timeout.Token) == 1,
                            "La génération de reprise est durable");
                    await using (var count = new NpgsqlCommand("SELECT count(*) FROM public.synthetic_recovery_effects WHERE event_id = @event AND execution_id = @execution", targetObserver))
                    {
                        count.Parameters.AddWithValue("event", effectId);
                        count.Parameters.AddWithValue("execution", entry.ExecutionId);
                        Check((long)(await count.ExecuteScalarAsync(timeout.Token))! == 1, "Une seule écriture de reprise est visible indépendamment");
                    }
                    baseGeneration = observedGeneration + 1;
                }
                foreach (var responseLost in new[] { false, true })
                {
                    Console.WriteLine(responseLost ? "CAS — Réponse du commit interne du transfert perdue" : "CAS — Coupure interne avant envoi du commit du transfert");
                    var uncertainEffectId = Guid.NewGuid();
                    using var transferProxy = new Process { StartInfo = new ProcessStartInfo(args[0])
                    {
                        UseShellExecute = false, RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true
                    } };
                    transferProxy.StartInfo.ArgumentList.Add(args[2]);
                    transferProxy.StartInfo.ArgumentList.Add("--host"); transferProxy.StartInfo.ArgumentList.Add(direct.Host!);
                    transferProxy.StartInfo.ArgumentList.Add("--port"); transferProxy.StartInfo.ArgumentList.Add(direct.Port.ToString());
                    if (!transferProxy.Start()) throw new InvalidOperationException("Démarrage du proxy de transfert impossible");
                    var transferProxyError = transferProxy.StandardError.ReadToEndAsync(timeout.Token);
                    try
                    {
                        var proxyReady = await transferProxy.StandardOutput.ReadLineAsync(timeout.Token);
                        if (proxyReady is null || !proxyReady.StartsWith("READY ", StringComparison.Ordinal) || !int.TryParse(proxyReady[6..], out var transferProxyPort))
                            throw new InvalidOperationException("Proxy du transfert non prêt : " + proxyReady);
                        async Task<string?> TransferProxyCommand(string command)
                        {
                            await transferProxy.StandardInput.WriteLineAsync(command.AsMemory(), timeout.Token);
                            await transferProxy.StandardInput.FlushAsync(timeout.Token);
                            return await transferProxy.StandardOutput.ReadLineAsync(timeout.Token);
                        }
                        var proxiedTransfer = new NpgsqlConnectionStringBuilder(direct.ConnectionString) { Host = "127.0.0.1", Port = transferProxyPort, SslMode = SslMode.Disable, Pooling = false };
                        await using (var transferTarget = new NpgsqlConnection(targetConnection.ConnectionString))
                        await using (var transferDb = new NpgsqlConnection(proxiedTransfer.ConnectionString))
                        {
                            await transferTarget.OpenAsync(timeout.Token);
                            await using (var acquire = new NpgsqlCommand("SELECT pg_try_advisory_lock(7298106)", transferTarget))
                                Check((bool)(await acquire.ExecuteScalarAsync(timeout.Token))!, "Le transfert incertain détient le verrou cible");
                            await transferDb.OpenAsync(timeout.Token);
                            await using var tx = await transferDb.BeginTransactionAsync(timeout.Token);
                            await using (var update = new NpgsqlCommand("UPDATE synapsia_admission_experiment.\"WorkerClaims\" SET \"Generation\" = @next WHERE \"EventId\" = @event AND \"ExecutionId\" = @execution AND \"State\" = 'recovering' AND \"Generation\" = @current", transferDb, tx))
                            {
                                update.Parameters.AddWithValue("next", baseGeneration + 1);
                                update.Parameters.AddWithValue("event", entry.Id);
                                update.Parameters.AddWithValue("execution", entry.ExecutionId);
                                update.Parameters.AddWithValue("current", baseGeneration);
                                Check(await update.ExecuteNonQueryAsync(timeout.Token) == 1, "Le transfert prépare la génération sans commit");
                            }
                            await using (var observer = Db())
                                Check(await observer.WorkerClaims.CountAsync(x => x.EventId == entry.Id && x.Generation == baseGeneration, timeout.Token) == 1, "La génération préparée reste invisible");
                            Check(await TransferProxyCommand(responseLost ? "ARM" : "CLOSE") == (responseLost ? "ARMED" : "CLOSED"),
                                responseLost ? "Le proxy est prêt à intercepter la réponse COMMIT" : "Le canal interne est fermé avant envoi du commit");
                            var commitFailed = false;
                            try { await tx.CommitAsync(timeout.Token); }
                            catch (NpgsqlException) { commitFailed = true; }
                            catch (InvalidOperationException) { commitFailed = true; }
                            Check(commitFailed, "Le participant ne reçoit aucune confirmation du commit");
                            if (responseLost)
                                Check(await TransferProxyCommand("WAIT") == "COMMIT_RESPONSE_INTERCEPTED", "La réponse COMMIT PostgreSQL a été interceptée");
                        }
                        Check(true, "Les sessions du transfert incertain sont fermées");
                        await using (var count = new NpgsqlCommand("SELECT count(*) FROM public.synthetic_recovery_effects WHERE event_id = @event", targetObserver))
                        {
                            count.Parameters.AddWithValue("event", uncertainEffectId);
                            Check((long)(await count.ExecuteScalarAsync(timeout.Token))! == 0, "Aucune écriture du transfert incertain n'est visible");
                        }
                        await using (var recoveryTarget = new NpgsqlConnection(targetConnection.ConnectionString))
                        {
                            await recoveryTarget.OpenAsync(timeout.Token);
                            await using (var acquire = new NpgsqlCommand("SELECT pg_try_advisory_lock(7298106)", recoveryTarget))
                                Check((bool)(await acquire.ExecuteScalarAsync(timeout.Token))!, "La reprise acquiert le verrou après fermeture de la session");
                            await using (var recoveryDb = Db())
                            {
                                var observed = await recoveryDb.WorkerClaims.AsNoTracking().SingleAsync(x => x.EventId == entry.Id && x.ExecutionId == entry.ExecutionId, timeout.Token);
                                Check(observed.State == "recovering" && observed.Generation == baseGeneration + (responseLost ? 1 : 0),
                                    responseLost ? "La reprise relit le transfert effectivement validé sous verrou" : "La reprise relit l'ancienne génération sous verrou");
                                var advanced = await recoveryDb.WorkerClaims.Where(x => x.EventId == entry.Id && x.ExecutionId == entry.ExecutionId && x.State == "recovering" && x.Generation == observed.Generation)
                                    .ExecuteUpdateAsync(s => s.SetProperty(x => x.Generation, observed.Generation + 1), timeout.Token);
                                Check(advanced == 1, "La reprise enregistre la génération suivante sous verrou");
                            }
                            await using (var insert = new NpgsqlCommand("INSERT INTO public.synthetic_recovery_effects (event_id, execution_id) VALUES (@event, @execution)", recoveryTarget))
                            {
                                insert.Parameters.AddWithValue("event", uncertainEffectId);
                                insert.Parameters.AddWithValue("execution", entry.ExecutionId);
                                await insert.ExecuteNonQueryAsync(timeout.Token);
                            }
                            await using (var unlock = new NpgsqlCommand("SELECT pg_advisory_unlock(7298106)", recoveryTarget))
                                Check((bool)(await unlock.ExecuteScalarAsync(timeout.Token))!, "La reprise libère le verrou après écriture");
                        }
                        await using (var observer = Db())
                            Check(await observer.WorkerClaims.CountAsync(x => x.EventId == entry.Id && x.Generation == baseGeneration + (responseLost ? 2 : 1), timeout.Token) == 1, "La génération de reprise est durable");
                        await using (var count = new NpgsqlCommand("SELECT count(*) FROM public.synthetic_recovery_effects WHERE event_id = @event AND execution_id = @execution", targetObserver))
                        {
                            count.Parameters.AddWithValue("event", uncertainEffectId);
                            count.Parameters.AddWithValue("execution", entry.ExecutionId);
                            Check((long)(await count.ExecuteScalarAsync(timeout.Token))! == 1, "Une seule écriture de reprise est visible indépendamment");
                        }
                    }
                    finally
                    {
                        if (!transferProxy.HasExited) { transferProxy.Kill(entireProcessTree: true); await transferProxy.WaitForExitAsync(); }
                        var proxyError = await transferProxyError;
                        if (!string.IsNullOrWhiteSpace(proxyError)) Console.Error.WriteLine("Proxy de transfert : " + proxyError);
                    }
                    baseGeneration += responseLost ? 2 : 1;
                }
                foreach (var (targetCase, resolutionMode) in new[] { ("absent", "before"), ("absent", "after"), ("absent", "lost"), ("absent", "disconnect"), ("present", "before"), ("present", "after"), ("present", "lost"), ("present", "disconnect"), ("divergent", "before"), ("divergent", "after"), ("divergent", "lost"), ("divergent", "disconnect") })
                {
                    var resolutionCommitted = resolutionMode is "after" or "lost";
                    var targetResponseLost = targetCase == "present";
                    var divergent = targetCase == "divergent";
                    Console.WriteLine(divergent ? "CAS — Ligne divergente après coupure avant commit cible" : targetResponseLost ? "CAS — Réponse du commit cible perdue après transfert" : "CAS — Coupure avant commit cible après transfert");
                    Console.WriteLine(resolutionMode == "lost" ? "RÉSOLUTION — Réponse COMMIT perdue" : resolutionMode == "disconnect" ? "RÉSOLUTION — Coupure avant envoi du commit" : resolutionCommitted ? "RÉSOLUTION — Fermeture après commit" : "RÉSOLUTION — Fermeture avant commit");
                    var targetEffectId = Guid.NewGuid();
                    var divergentExecution = Guid.NewGuid();
                    await using (var intentDb = Db())
                    {
                        var added = await intentDb.Database.ExecuteSqlInterpolatedAsync($"INSERT INTO synapsia_admission_experiment.synthetic_target_intent(effect_id, execution_id) VALUES ({targetEffectId}, {entry.ExecutionId})", timeout.Token);
                        Check(added == 1, "L'intention synthétique est persistée avant écriture cible");
                    }
                    using var targetProxy = new Process { StartInfo = new ProcessStartInfo(args[0])
                    {
                        UseShellExecute = false, RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true
                    } };
                    targetProxy.StartInfo.ArgumentList.Add(args[2]);
                    targetProxy.StartInfo.ArgumentList.Add("--host"); targetProxy.StartInfo.ArgumentList.Add(targetConnection.Host!);
                    targetProxy.StartInfo.ArgumentList.Add("--port"); targetProxy.StartInfo.ArgumentList.Add(targetConnection.Port.ToString());
                    if (!targetProxy.Start()) throw new InvalidOperationException("Démarrage du proxy cible impossible");
                    var targetProxyError = targetProxy.StandardError.ReadToEndAsync(timeout.Token);
                    try
                    {
                        var readyTarget = await targetProxy.StandardOutput.ReadLineAsync(timeout.Token);
                        if (readyTarget is null || !readyTarget.StartsWith("READY ", StringComparison.Ordinal) || !int.TryParse(readyTarget[6..], out var targetProxyPort))
                            throw new InvalidOperationException("Proxy cible non prêt : " + readyTarget);
                        async Task<string?> TargetProxyCommand(string command)
                        {
                            await targetProxy.StandardInput.WriteLineAsync(command.AsMemory(), timeout.Token);
                            await targetProxy.StandardInput.FlushAsync(timeout.Token);
                            return await targetProxy.StandardOutput.ReadLineAsync(timeout.Token);
                        }
                        var proxiedTarget = new NpgsqlConnectionStringBuilder(targetConnection.ConnectionString) { Host = "127.0.0.1", Port = targetProxyPort, SslMode = SslMode.Disable, Pooling = false };
                        await using (var uncertainTarget = new NpgsqlConnection(proxiedTarget.ConnectionString))
                        {
                            await uncertainTarget.OpenAsync(timeout.Token);
                            await using (var acquire = new NpgsqlCommand("SELECT pg_try_advisory_lock(7298106)", uncertainTarget))
                                Check((bool)(await acquire.ExecuteScalarAsync(timeout.Token))!, "Le participant détient le verrou cible après transfert");
                            await using (var authority = Db())
                                Check(await authority.WorkerClaims.CountAsync(x => x.EventId == entry.Id && x.ExecutionId == entry.ExecutionId && x.State == "recovering" && x.Generation == baseGeneration, timeout.Token) == 1,
                                    "La génération courante est vérifiée sous verrou cible");
                            await using var targetTx = await uncertainTarget.BeginTransactionAsync(timeout.Token);
                            await using (var insert = new NpgsqlCommand("INSERT INTO public.synthetic_recovery_effects (event_id, execution_id) VALUES (@event, @execution)", uncertainTarget, targetTx))
                            {
                                insert.Parameters.AddWithValue("event", targetEffectId);
                                insert.Parameters.AddWithValue("execution", entry.ExecutionId);
                                await insert.ExecuteNonQueryAsync(timeout.Token);
                            }
                            await using (var count = new NpgsqlCommand("SELECT count(*) FROM public.synthetic_recovery_effects WHERE event_id = @event", targetObserver))
                            {
                                count.Parameters.AddWithValue("event", targetEffectId);
                                Check((long)(await count.ExecuteScalarAsync(timeout.Token))! == 0, "L'écriture cible non validée reste invisible");
                            }
                            Check(await TargetProxyCommand(targetResponseLost ? "ARM" : "CLOSE") == (targetResponseLost ? "ARMED" : "CLOSED"),
                                targetResponseLost ? "Le proxy cible est prêt à intercepter le commit" : "Le canal cible est fermé avant envoi du commit");
                            var commitFailed = false;
                            try { await targetTx.CommitAsync(timeout.Token); }
                            catch (NpgsqlException) { commitFailed = true; }
                            catch (InvalidOperationException) { commitFailed = true; }
                            Check(commitFailed, "Le participant ne reçoit aucune confirmation du commit cible");
                            if (targetResponseLost)
                                Check(await TargetProxyCommand("WAIT") == "COMMIT_RESPONSE_INTERCEPTED", "La réponse COMMIT de la cible est interceptée");
                        }
                        await using (var intentDb = Db())
                        {
                            var pending = await intentDb.Database.SqlQueryRaw<int>("SELECT count(*)::int AS \"Value\" FROM synapsia_admission_experiment.synthetic_target_intent WHERE effect_id = {0} AND disposition IS NULL AND checkpoint = false", targetEffectId).SingleAsync(timeout.Token);
                            Check(pending == 1, "L'intention reste sans disposition ni checkpoint");
                        }
                        if (divergent)
                        {
                            await using var external = new NpgsqlCommand("INSERT INTO public.synthetic_recovery_effects (event_id, execution_id) VALUES (@event, @execution)", targetObserver);
                            external.Parameters.AddWithValue("event", targetEffectId);
                            external.Parameters.AddWithValue("execution", divergentExecution);
                            Check(await external.ExecuteNonQueryAsync(timeout.Token) == 1, "Un acteur externe insère une ligne divergente après la coupure");
                        }
                        string disposition;
                        await using (var resolver = new NpgsqlConnection(targetConnection.ConnectionString))
                        {
                            await resolver.OpenAsync(timeout.Token);
                            await using (var acquire = new NpgsqlCommand("SELECT pg_try_advisory_lock(7298106)", resolver))
                                Check((bool)(await acquire.ExecuteScalarAsync(timeout.Token))!, "La résolution acquiert le verrou cible");
                            await using (var read = new NpgsqlCommand("SELECT execution_id FROM public.synthetic_recovery_effects WHERE event_id = @event", resolver))
                            {
                                read.Parameters.AddWithValue("event", targetEffectId);
                                var actual = await read.ExecuteScalarAsync(timeout.Token);
                                disposition = actual is null ? "absent" : (Guid)actual == entry.ExecutionId ? "present_conforme_origine_incertaine" : "TARGET_CONFLICT";
                                Check(disposition == (divergent ? "TARGET_CONFLICT" : targetResponseLost ? "present_conforme_origine_incertaine" : "absent"),
                                    divergent ? "La résolution classe la ligne divergente en conflit" : targetResponseLost ? "La résolution observe une ligne cible conforme" : "La résolution constate l'absence de la ligne cible");
                            }
                            if (resolutionMode is "lost" or "disconnect")
                                await ResolutionCommitDisconnect(args[0], args[2], direct.ConnectionString, targetEffectId, entry.ExecutionId, disposition, targetResponseLost, resolutionMode == "lost", timeout.Token);
                            else
                            await using (var resolutionDb = Db())
                            {
                                await using var resolutionTx = await resolutionDb.Database.BeginTransactionAsync(timeout.Token);
                                var finalized = await resolutionDb.Database.ExecuteSqlInterpolatedAsync($"UPDATE synapsia_admission_experiment.synthetic_target_intent SET disposition = {disposition}, checkpoint = {targetResponseLost} WHERE effect_id = {targetEffectId} AND execution_id = {entry.ExecutionId} AND disposition IS NULL AND checkpoint = false", timeout.Token);
                                Check(finalized == 1, "Disposition et checkpoint sont préparés dans une transaction");
                                await using (var observer = Db())
                                {
                                    var pending = await observer.Database.SqlQueryRaw<int>("SELECT count(*)::int AS \"Value\" FROM synapsia_admission_experiment.synthetic_target_intent WHERE effect_id = {0} AND disposition IS NULL AND checkpoint = false", targetEffectId).SingleAsync(timeout.Token);
                                    Check(pending == 1, "La disposition non validée reste invisible indépendamment");
                                }
                                if (resolutionCommitted)
                                {
                                    await resolutionTx.CommitAsync(timeout.Token);
                                    Check(true, "Le commit de la résolution est confirmé avant fermeture");
                                }
                            }
                            // Closing the target session simulates resolver termination, not a process crash.
                        }
                        Check(true, resolutionMode == "lost" ? "Sessions du résolveur fermées après perte de confirmation" : resolutionMode == "disconnect" ? "Sessions du résolveur fermées après coupure avant commit" : resolutionCommitted ? "Sessions du résolveur fermées après commit" : "Sessions du résolveur fermées avant commit ; transaction annulée");
                        await using (var retryResolver = new NpgsqlConnection(targetConnection.ConnectionString))
                        {
                            await retryResolver.OpenAsync(timeout.Token);
                            await using (var acquire = new NpgsqlCommand("SELECT pg_try_advisory_lock(7298106)", retryResolver))
                                Check((bool)(await acquire.ExecuteScalarAsync(timeout.Token))!, "La reprise acquiert le verrou cible après fermeture du résolveur");
                            await using (var read = new NpgsqlCommand("SELECT execution_id FROM public.synthetic_recovery_effects WHERE event_id = @event", retryResolver))
                            {
                                read.Parameters.AddWithValue("event", targetEffectId);
                                var actual = await read.ExecuteScalarAsync(timeout.Token);
                                var rereadDisposition = actual is null ? "absent" : (Guid)actual == entry.ExecutionId ? "present_conforme_origine_incertaine" : "TARGET_CONFLICT";
                                Check(rereadDisposition == disposition, "La reprise relit le même résultat cible sous verrou");
                            }
                            await using (var recoveryDb = Db())
                            {
                                var pending = await recoveryDb.Database.SqlQueryRaw<int>("SELECT count(*)::int AS \"Value\" FROM synapsia_admission_experiment.synthetic_target_intent WHERE effect_id = {0} AND disposition IS NULL AND checkpoint = false", targetEffectId).SingleAsync(timeout.Token);
                                var persisted = await recoveryDb.Database.SqlQueryRaw<int>("SELECT count(*)::int AS \"Value\" FROM synapsia_admission_experiment.synthetic_target_intent WHERE effect_id = {0} AND execution_id = {1} AND disposition = {2} AND checkpoint = {3}", targetEffectId, entry.ExecutionId, disposition, targetResponseLost).SingleAsync(timeout.Token);
                                Check(pending == (resolutionCommitted ? 0 : 1) && persisted == (resolutionCommitted ? 1 : 0), "L'état durable correspond à la frontière de commit du résolveur");
                                var resumed = await recoveryDb.Database.ExecuteSqlInterpolatedAsync($"UPDATE synapsia_admission_experiment.synthetic_target_intent SET disposition = {disposition}, checkpoint = {targetResponseLost} WHERE effect_id = {targetEffectId} AND execution_id = {entry.ExecutionId} AND disposition IS NULL AND checkpoint = false", timeout.Token);
                                Check(resumed == (resolutionCommitted ? 0 : 1), "La reprise retrouve ou enregistre la disposition selon l'état durable");
                                var repeated = await recoveryDb.Database.ExecuteSqlInterpolatedAsync($"UPDATE synapsia_admission_experiment.synthetic_target_intent SET disposition = {disposition}, checkpoint = {targetResponseLost} WHERE effect_id = {targetEffectId} AND execution_id = {entry.ExecutionId} AND disposition IS NULL AND checkpoint = false", timeout.Token);
                                Check(repeated == 0, "Une répétition ne réapplique pas la disposition");
                            }
                            await using (var unlock = new NpgsqlCommand("SELECT pg_advisory_unlock(7298106)", retryResolver))
                                Check((bool)(await unlock.ExecuteScalarAsync(timeout.Token))!, "La reprise libère le verrou cible");
                        }
                        await using (var observer = Db())
                        {
                            var durable = await observer.Database.SqlQueryRaw<int>("SELECT count(*)::int AS \"Value\" FROM synapsia_admission_experiment.synthetic_target_intent WHERE effect_id = {0} AND execution_id = {1} AND disposition = {2} AND checkpoint = {3}", targetEffectId, entry.ExecutionId, disposition, targetResponseLost).SingleAsync(timeout.Token);
                            Check(durable == 1, divergent ? "Le conflit sans checkpoint est visible indépendamment" : targetResponseLost ? "Disposition prudente et checkpoint sont visibles indépendamment" : "Disposition d'absence sans checkpoint visible indépendamment");
                        }
                        await using (var count = new NpgsqlCommand("SELECT execution_id FROM public.synthetic_recovery_effects WHERE event_id = @event", targetObserver))
                        {
                            count.Parameters.AddWithValue("event", targetEffectId);
                            var actual = await count.ExecuteScalarAsync(timeout.Token);
                            Check(!divergent && !targetResponseLost ? actual is null : actual is Guid id && id == (divergent ? divergentExecution : entry.ExecutionId),
                                divergent ? "La ligne divergente reste inchangée sans insertion ni écrasement" : targetResponseLost ? "Une seule ligne conforme reste visible sans réinsertion" : "La ligne reste absente sans réinsertion");
                        }
                    }
                    finally
                    {
                        if (!targetProxy.HasExited) { targetProxy.Kill(entireProcessTree: true); await targetProxy.WaitForExitAsync(); }
                        var proxyError = await targetProxyError;
                        if (!string.IsNullOrWhiteSpace(proxyError)) Console.Error.WriteLine("Proxy cible : " + proxyError);
                    }
                }
            }
        }
        finally
        {
            if (!proxy.HasExited) { proxy.Kill(entireProcessTree: true); await proxy.WaitForExitAsync(); }
            var error = await stderr;
            if (!string.IsNullOrWhiteSpace(error)) Console.Error.WriteLine("Proxy : " + error);
        }
    }
    Console.WriteLine("Redélivrance et reprise synthétiques ; autorité cible et protocole complet non qualifiés.");
    return 0;
}
catch (Exception error)
{
    Console.Error.WriteLine($"ÉCHEC / NON CONCLUANT : {error.GetType().Name} : {error.Message}");
    return 1;
}

sealed class ClaimCommitBarrier(TaskCompletionSource reached, TaskCompletionSource release) : DbTransactionInterceptor
{
    public override async ValueTask<InterceptionResult> TransactionCommittingAsync(
        DbTransaction transaction, TransactionEventData eventData, InterceptionResult result, CancellationToken cancellationToken = default)
    {
        reached.TrySetResult();
        await release.Task.WaitAsync(cancellationToken);
        return result;
    }
}

sealed class SyntheticRecoveryAbortException : Exception;

sealed class RecoveryCommitBarrier(TaskCompletionSource reached, TaskCompletionSource release, bool abort) : DbTransactionInterceptor
{
    public override async ValueTask<InterceptionResult> TransactionCommittingAsync(
        DbTransaction transaction, TransactionEventData eventData, InterceptionResult result, CancellationToken cancellationToken = default)
    {
        reached.TrySetResult();
        await release.Task.WaitAsync(cancellationToken);
        if (abort) throw new SyntheticRecoveryAbortException();
        return result;
    }
}
