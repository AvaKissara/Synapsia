using System.Data.Common;
using System.Diagnostics;
using Microsoft.EntityFrameworkCore;
using Microsoft.EntityFrameworkCore.Diagnostics;
using Npgsql;
using Synapsia.Infrastructure.Admission;
using Testcontainers.PostgreSql;

if (args.Length != 2 || !File.Exists(args[0]) || !File.Exists(args[1]))
{
    Console.Error.WriteLine("Usage: WorkerHandoffCommitLossProbe <python> <proxy.py>");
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
    await using var postgres = new PostgreSqlBuilder("postgres:18.4").Build();
    await postgres.StartAsync(timeout.Token);
    var direct = new NpgsqlConnectionStringBuilder(postgres.GetConnectionString()) { Pooling = false, Timeout = 10, CommandTimeout = 10 };
    var options = new DbContextOptionsBuilder<AdmissionContext>().UseNpgsql(direct.ConnectionString).Options;
    AdmissionContext Db() => new(options);
    var events = new[] { Guid.NewGuid(), Guid.NewGuid() };
    var executions = new[] { Guid.NewGuid(), Guid.NewGuid() };
    var oldAttempts = new[] { Guid.NewGuid(), Guid.NewGuid() };
    await using (var setup = Db())
    {
        Check(await setup.Database.EnsureCreatedAsync(timeout.Token), "Schéma expérimental initialisé");
        for (var i = 0; i < events.Length; i++)
        {
            setup.WorkerInbox.Add(new WorkerInboxEntry { EventId = events[i], ExecutionId = executions[i] });
            setup.WorkerClaims.Add(new WorkerClaim { EventId = events[i], ExecutionId = executions[i], OwnerAttemptId = oldAttempts[i] });
        }
        await setup.SaveChangesAsync(timeout.Token);
    }
    for (var i = 0; i < events.Length; i++)
    {
        var afterCommit = i == 1;
        var eventId = events[i];
        var executionId = executions[i];
        var oldAttempt = oldAttempts[i];
        var nextAttempt = Guid.NewGuid();
        var differentAttempt = Guid.NewGuid();
        Console.WriteLine(afterCommit ? "CAS — Réponse COMMIT du transfert supervisé interceptée" : "CAS — Coupure avant COMMIT du transfert supervisé");
        using var owner = new Process { StartInfo = new ProcessStartInfo(args[0])
        {
            UseShellExecute = false, RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true
        } };
        owner.StartInfo.ArgumentList.Add("-u");
        owner.StartInfo.ArgumentList.Add("-c");
        owner.StartInfo.ArgumentList.Add("import sys; print('READY', flush=True); sys.stdin.readline()");
        if (!owner.Start()) throw new InvalidOperationException("Démarrage du propriétaire synthétique impossible");
        var ownerError = owner.StandardError.ReadToEndAsync(timeout.Token);
        var release = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        try
        {
            Check(await owner.StandardOutput.ReadLineAsync(timeout.Token) == "READY", "Processus synthétique vivant");
            using var proxy = new Process { StartInfo = new ProcessStartInfo(args[0])
            {
                UseShellExecute = false, RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true
            } };
            proxy.StartInfo.ArgumentList.Add(args[1]);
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
                    .AddInterceptors(new HandoffCommitBarrier(reached, release)).Options;
                await using var transferDb = new AdmissionContext(proxiedOptions);
                await using var retryDb = Db();
                var transfer = new ExperimentalSupervisedRecovery(new ExperimentalWorkerRecovery(transferDb));
                var retry = new ExperimentalSupervisedRecovery(new ExperimentalWorkerRecovery(retryDb));
                // Both supervisors trust the harness association with the same process handle.
                var ticket = transfer.RegisterLiveOwner(eventId, executionId, 1, oldAttempt, owner);
                var retryTicket = retry.RegisterLiveOwner(eventId, executionId, 1, oldAttempt, owner);
                Check(await transfer.TransferAfterObservedExitAsync(ticket, eventId, executionId, 1, nextAttempt, timeout.Token) == WorkerRecoveryResult.Rejected,
                    "Le transfert est refusé tant que le processus déclaré est vivant");
                owner.Kill(entireProcessTree: true);
                await owner.WaitForExitAsync(timeout.Token);
                Check(owner.HasExited, "Fin du processus confirmée sur son handle");
                var operation = transfer.TransferAfterObservedExitAsync(ticket, eventId, executionId, 1, nextAttempt, timeout.Token);
                await reached.Task.WaitAsync(timeout.Token);
                await using (var observer = Db())
                    Check(await observer.WorkerClaims.CountAsync(x => x.EventId == eventId && x.ExecutionId == executionId && x.OwnerAttemptId == oldAttempt && x.PriorOwnerAttemptId == null && x.State == "claimed" && x.Generation == 1, timeout.Token) == 1,
                        "Le transfert préparé reste invisible avant commit");
                Check(await Command(afterCommit ? "ARM" : "CLOSE") == (afterCommit ? "ARMED" : "CLOSED"),
                    afterCommit ? "Le proxy attend la réponse COMMIT" : "Le canal est fermé avant envoi du commit");
                release.TrySetResult();
                var failed = false;
                try { await operation.WaitAsync(timeout.Token); }
                catch (NpgsqlException) { failed = true; }
                catch (InvalidOperationException) { failed = true; }
                Check(failed, "L'appelant ne reçoit aucun résultat de transfert confirmé");
                if (afterCommit)
                    Check(await Command("WAIT") == "COMMIT_RESPONSE_INTERCEPTED", "La réponse COMMIT PostgreSQL est interceptée");
                await using (var observer = Db())
                {
                    var row = await observer.WorkerClaims.AsNoTracking().SingleAsync(x => x.EventId == eventId, timeout.Token);
                    Check(row.ExecutionId == executionId && row.State == (afterCommit ? "recovering" : "claimed") && row.Generation == (afterCommit ? 2 : 1)
                          && row.OwnerAttemptId == (afterCommit ? nextAttempt : oldAttempt) && row.PriorOwnerAttemptId == (afterCommit ? oldAttempt : null),
                        "L'état durable et les identités sont relus indépendamment");
                }
                Check(await retry.TransferAfterObservedExitAsync(retryTicket, eventId, executionId, 1, nextAttempt, timeout.Token)
                      == (afterCommit ? WorkerRecoveryResult.AlreadyRecovering : WorkerRecoveryResult.Recovered),
                    "La répétition retrouve ou effectue le transfert selon l'état durable");
                Check(await retry.TransferAfterObservedExitAsync(retryTicket, eventId, executionId, 1, nextAttempt, timeout.Token) == WorkerRecoveryResult.AlreadyRecovering,
                    "Une répétition identique n'avance pas la génération");
                Check(await retry.TransferAfterObservedExitAsync(retryTicket, eventId, executionId, 1, differentAttempt, timeout.Token) == WorkerRecoveryResult.Rejected,
                    "Une tentative de remplacement différente est refusée");
                await using (var observer = Db())
                    Check(await observer.WorkerInbox.CountAsync(x => x.EventId == eventId && x.ExecutionId == executionId, timeout.Token) == 1
                          && await observer.WorkerClaims.CountAsync(x => x.EventId == eventId && x.ExecutionId == executionId && x.OwnerAttemptId == nextAttempt && x.PriorOwnerAttemptId == oldAttempt && x.State == "recovering" && x.Generation == 2, timeout.Token) == 1
                          && await observer.WorkerClaims.CountAsync(x => x.EventId == eventId, timeout.Token) == 1,
                        "Une seule prise en charge liée à la tentative désignée est persistée");
            }
            finally
            {
                release.TrySetResult();
                if (!proxy.HasExited) { proxy.Kill(entireProcessTree: true); await proxy.WaitForExitAsync(); }
                var error = await proxyError;
                if (!string.IsNullOrWhiteSpace(error)) Console.Error.WriteLine("Proxy : " + error);
            }
        }
        finally
        {
            release.TrySetResult();
            if (!owner.HasExited) { owner.Kill(entireProcessTree: true); await owner.WaitForExitAsync(); }
            var error = await ownerError;
            if (!string.IsNullOrWhiteSpace(error)) Console.Error.WriteLine("Processus : " + error);
        }
    }
    Console.WriteLine("Transfert supervisé isolé ; association de propriétaire confiée au harnais, broker et autorité cible non qualifiés.");
    return 0;
}
catch (Exception error)
{
    Console.Error.WriteLine($"ÉCHEC / NON CONCLUANT : {error.GetType().Name} : {error.Message}");
    return 1;
}

sealed class HandoffCommitBarrier(TaskCompletionSource reached, TaskCompletionSource release) : DbTransactionInterceptor
{
    public override async ValueTask<InterceptionResult> TransactionCommittingAsync(
        DbTransaction transaction, TransactionEventData eventData, InterceptionResult result, CancellationToken cancellationToken = default)
    {
        reached.TrySetResult();
        await release.Task.WaitAsync(cancellationToken);
        return result;
    }
}
