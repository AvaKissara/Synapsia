using System.Data.Common;
using System.Diagnostics;
using Microsoft.EntityFrameworkCore;
using Microsoft.EntityFrameworkCore.Diagnostics;
using Npgsql;
using Synapsia.Infrastructure.Admission;
using Testcontainers.PostgreSql;

if (args.Length != 2 || !File.Exists(args[0]) || !File.Exists(args[1]))
{
    Console.Error.WriteLine("Usage: WorkerRecoveryCommitLossProbe <python> <proxy.py>");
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
    await postgres.StartAsync(timeout.Token);
    var direct = new NpgsqlConnectionStringBuilder(postgres.GetConnectionString()) { Pooling = false, Timeout = 10, CommandTimeout = 10 };
    var options = new DbContextOptionsBuilder<AdmissionContext>().UseNpgsql(direct.ConnectionString).Options;
    AdmissionContext Db() => new(options);
    var executions = new[] { Guid.NewGuid(), Guid.NewGuid() };
    var events = new[] { Guid.NewGuid(), Guid.NewGuid() };
    await using (var setup = Db())
    {
        Check(await setup.Database.EnsureCreatedAsync(timeout.Token), "Schéma expérimental initialisé");
        for (var i = 0; i < events.Length; i++)
        {
            setup.WorkerInbox.Add(new WorkerInboxEntry { EventId = events[i], ExecutionId = executions[i] });
            setup.WorkerClaims.Add(new WorkerClaim { EventId = events[i], ExecutionId = executions[i] });
        }
        await setup.SaveChangesAsync(timeout.Token);
    }
    for (var i = 0; i < events.Length; i++)
    {
        var afterCommit = i == 1;
        var eventId = events[i];
        var executionId = executions[i];
        Console.WriteLine(afterCommit ? "CAS — Réponse COMMIT de reprise interceptée" : "CAS — Coupure avant COMMIT de reprise");
        using var proxy = new Process { StartInfo = new ProcessStartInfo(args[0])
        {
            UseShellExecute = false, RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true
        } };
        proxy.StartInfo.ArgumentList.Add(args[1]);
        proxy.StartInfo.ArgumentList.Add("--host"); proxy.StartInfo.ArgumentList.Add(direct.Host!);
        proxy.StartInfo.ArgumentList.Add("--port"); proxy.StartInfo.ArgumentList.Add(direct.Port.ToString());
        if (!proxy.Start()) throw new InvalidOperationException("Démarrage du proxy impossible");
        var stderr = proxy.StandardError.ReadToEndAsync(timeout.Token);
        var release = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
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
                .AddInterceptors(new RecoveryCommitBarrier(reached, release)).Options;
            await using (var db = new AdmissionContext(proxiedOptions))
            {
                var operation = new ExperimentalWorkerRecovery(db).RecoverAfterConfirmedExitAsync(eventId, executionId, 1, true, timeout.Token);
                await reached.Task.WaitAsync(timeout.Token);
                await using (var observer = Db())
                    Check(await observer.WorkerClaims.CountAsync(x => x.EventId == eventId && x.ExecutionId == executionId && x.State == "claimed" && x.Generation == 1, timeout.Token) == 1,
                        "La reprise préparée reste invisible avant commit");
                Check(await Command(afterCommit ? "ARM" : "CLOSE") == (afterCommit ? "ARMED" : "CLOSED"),
                    afterCommit ? "Le proxy attend la réponse COMMIT" : "Le canal est fermé avant envoi du commit");
                release.TrySetResult();
                var failed = false;
                try { await operation.WaitAsync(timeout.Token); }
                catch (NpgsqlException) { failed = true; }
                catch (InvalidOperationException) { failed = true; }
                Check(failed, "L'appelant ne reçoit aucun résultat de reprise confirmé");
                if (afterCommit)
                    Check(await Command("WAIT") == "COMMIT_RESPONSE_INTERCEPTED", "La réponse COMMIT PostgreSQL est interceptée");
            }
            await using (var observer = Db())
            {
                var row = await observer.WorkerClaims.AsNoTracking().SingleAsync(x => x.EventId == eventId, timeout.Token);
                Check(row.ExecutionId == executionId && row.State == (afterCommit ? "recovering" : "claimed") && row.Generation == (afterCommit ? 2 : 1),
                    "L'état durable est relu sur une connexion indépendante");
            }
            await using (var retry = Db())
            {
                var service = new ExperimentalWorkerRecovery(retry);
                var result = await service.RecoverAfterConfirmedExitAsync(eventId, executionId, 1, true, timeout.Token);
                Check(result == (afterCommit ? WorkerRecoveryResult.AlreadyRecovering : WorkerRecoveryResult.Recovered),
                    "La répétition retrouve ou effectue la reprise selon le commit durable");
                Check(await service.RecoverAfterConfirmedExitAsync(eventId, executionId, 1, true, timeout.Token) == WorkerRecoveryResult.AlreadyRecovering,
                    "Une nouvelle répétition n'avance pas la génération");
            }
            await using (var observer = Db())
                Check(await observer.WorkerInbox.CountAsync(x => x.EventId == eventId && x.ExecutionId == executionId, timeout.Token) == 1
                      && await observer.WorkerClaims.CountAsync(x => x.EventId == eventId && x.ExecutionId == executionId && x.State == "recovering" && x.Generation == 2, timeout.Token) == 1
                      && await observer.WorkerClaims.CountAsync(x => x.EventId == eventId, timeout.Token) == 1,
                    "Une seule entrée inbox et une seule reprise de génération 2 sont persistées");
        }
        finally
        {
            release.TrySetResult();
            if (!proxy.HasExited) { proxy.Kill(entireProcessTree: true); await proxy.WaitForExitAsync(); }
            var error = await stderr;
            if (!string.IsNullOrWhiteSpace(error)) Console.Error.WriteLine("Proxy : " + error);
        }
    }
    Console.WriteLine("Reprise synthétique isolée ; fin du propriétaire affirmée par le test, autorité cible et récupération produit non qualifiées.");
    return 0;
}
catch (Exception error)
{
    Console.Error.WriteLine($"ÉCHEC / NON CONCLUANT : {error.GetType().Name} : {error.Message}");
    return 1;
}

sealed class RecoveryCommitBarrier(TaskCompletionSource reached, TaskCompletionSource release) : DbTransactionInterceptor
{
    public override async ValueTask<InterceptionResult> TransactionCommittingAsync(
        DbTransaction transaction, TransactionEventData eventData, InterceptionResult result, CancellationToken cancellationToken = default)
    {
        reached.TrySetResult();
        await release.Task.WaitAsync(cancellationToken);
        return result;
    }
}
