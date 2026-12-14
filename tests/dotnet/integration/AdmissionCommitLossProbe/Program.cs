using System.Data.Common;
using System.Diagnostics;
using Microsoft.EntityFrameworkCore;
using Microsoft.EntityFrameworkCore.Diagnostics;
using Npgsql;
using Synapsia.Application.Admission;
using Synapsia.Infrastructure.Admission;
using Testcontainers.PostgreSql;

if (args.Length != 1 || !File.Exists(args[0]))
{
    Console.Error.WriteLine("Usage: AdmissionCommitLossProbe <chemin-vers-spike02_proxy_control.py>");
    return 2;
}

try
{
    using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(90));
    await using var postgres = new PostgreSqlBuilder("postgres:18.4").Build();
    await postgres.StartAsync(timeout.Token);
    var directConnection = new NpgsqlConnectionStringBuilder(postgres.GetConnectionString())
        { Pooling = false, Timeout = 10, CommandTimeout = 10 };
    var directOptions = new DbContextOptionsBuilder<AdmissionContext>().UseNpgsql(directConnection.ConnectionString).Options;
    AdmissionContext Direct() => new(directOptions);
    await using (var setup = Direct())
    {
        if (!await setup.Database.EnsureCreatedAsync(timeout.Token)) throw new InvalidOperationException("Base non vierge");
        setup.Slots.Add(new GlobalSlot { Id = 1 });
        setup.Approvals.AddRange(
            new Approval { OrganizationId = "org", Id = "approval-before", RevisionId = "revision-before" },
            new Approval { OrganizationId = "org", Id = "approval-after", RevisionId = "revision-after" });
        await setup.SaveChangesAsync(timeout.Token);
    }

    foreach (var afterCommit in new[] { false, true })
    {
        Console.WriteLine(afterCommit ? "CAS — Réponse COMMIT interceptée" : "CAS — Coupure avant COMMIT");
        var suffix = afterCommit ? "after" : "before";
        var request = new AdmissionRequest("org", "request-" + suffix, "revision-" + suffix, "approval-" + suffix);
        using var process = new Process { StartInfo = new ProcessStartInfo("python3")
        {
            RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true,
            UseShellExecute = false
        } };
        process.StartInfo.ArgumentList.Add(args[0]);
        process.StartInfo.ArgumentList.Add("--host");
        process.StartInfo.ArgumentList.Add(directConnection.Host ?? throw new InvalidOperationException("Hôte PostgreSQL absent"));
        process.StartInfo.ArgumentList.Add("--port");
        process.StartInfo.ArgumentList.Add(directConnection.Port.ToString());
        if (!process.Start()) throw new InvalidOperationException("Démarrage du proxy impossible");
        var stderr = process.StandardError.ReadToEndAsync(timeout.Token);
        try
        {
            var ready = await process.StandardOutput.ReadLineAsync(timeout.Token);
            if (ready is null || !ready.StartsWith("READY ", StringComparison.Ordinal) || !int.TryParse(ready[6..], out var proxyPort))
                throw new InvalidOperationException("Proxy non prêt : " + ready);

            async Task<string?> Command(string command)
            {
                await process.StandardInput.WriteLineAsync(command.AsMemory(), timeout.Token);
                await process.StandardInput.FlushAsync(timeout.Token);
                return await process.StandardOutput.ReadLineAsync(timeout.Token);
            }

            var reached = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
            var release = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
            var barrier = new CommitBarrier(reached, release);
            var proxiedConnection = new NpgsqlConnectionStringBuilder(directConnection.ConnectionString)
                { Host = "127.0.0.1", Port = proxyPort, SslMode = SslMode.Disable, Pooling = false };
            var options = new DbContextOptionsBuilder<AdmissionContext>().UseNpgsql(proxiedConnection.ConnectionString)
                .AddInterceptors(barrier).Options;
            await using var client = new AdmissionContext(options);
            var admission = new PostgresAdmissionService(client).AdmitAsync(request, timeout.Token);
            await reached.Task.WaitAsync(timeout.Token);
            await using (var observer = Direct())
            {
                if (await observer.Executions.AsNoTracking().AnyAsync(x => x.IdempotencyKey == request.IdempotencyKey, timeout.Token))
                    throw new InvalidOperationException("Écriture non validée visible");
            }
            Console.WriteLine("OK Transaction préparée ; aucun effet non validé visible");
            var expected = afterCommit ? "ARMED" : "CLOSED";
            if (await Command(afterCommit ? "ARM" : "CLOSE") != expected) throw new InvalidOperationException("Commande proxy refusée");
            release.TrySetResult();
            var failed = false;
            try { await admission.WaitAsync(timeout.Token); }
            catch (Exception error) when (!timeout.IsCancellationRequested && error is NpgsqlException or IOException or InvalidOperationException)
            { failed = true; }
            if (!failed) throw new InvalidOperationException("Le client a reçu une confirmation inattendue");
            Console.WriteLine("OK Le demandeur ne reçoit aucune confirmation du commit");
            if (afterCommit)
            {
                if (await Command("WAIT") != "COMMIT_RESPONSE_INTERCEPTED") throw new InvalidOperationException("Réponse COMMIT non interceptée");
                Console.WriteLine("OK La réponse COMMIT PostgreSQL a été interceptée");
            }
            else Console.WriteLine("OK Connexion fermée avant l'envoi du commit");

            await using var retry = Direct();
            var result = await new PostgresAdmissionService(retry).AdmitAsync(request, timeout.Token);
            if (result.Outcome != (afterCommit ? AdmissionOutcome.Replay : AdmissionOutcome.Accepted) || result.ExecutionId is null)
                throw new InvalidOperationException("Résultat de répétition inattendu");
            await using var verify = Direct();
            var execution = await verify.Executions.AsNoTracking().SingleAsync(x => x.IdempotencyKey == request.IdempotencyKey, timeout.Token);
            var approval = await verify.Approvals.AsNoTracking().SingleAsync(x => x.Id == request.ApprovalId, timeout.Token);
            var slot = await verify.Slots.AsNoTracking().SingleAsync(timeout.Token);
            if (execution.Id != result.ExecutionId || !approval.Consumed || slot.ExecutionId != execution.Id
                || await verify.Outbox.CountAsync(x => x.ExecutionId == execution.Id, timeout.Token) != 1
                || await verify.Audit.CountAsync(x => x.ExecutionId == execution.Id, timeout.Token) != 1
                || await verify.Executions.CountAsync(x => x.IdempotencyKey == request.IdempotencyKey, timeout.Token) != 1)
                throw new InvalidOperationException("État durable incohérent");
            Console.WriteLine(afterCommit ? "OK La répétition retrouve l'exécution persistée" : "OK La répétition crée une seule admission après rollback");
            Console.WriteLine("OK Approbation, créneau, événement et audit sont cohérents");
            if (!afterCommit)
            {
                await using var reset = Direct();
                var testSlot = await reset.Slots.SingleAsync(timeout.Token);
                testSlot.ExecutionId = null; // Only the isolated disposable database is touched.
                await reset.SaveChangesAsync(timeout.Token);
            }
        }
        finally
        {
            if (!process.HasExited) { process.Kill(entireProcessTree: true); await process.WaitForExitAsync(); }
            var error = await stderr;
            if (!string.IsNullOrWhiteSpace(error)) Console.Error.WriteLine("Proxy : " + error);
        }
    }
    Console.WriteLine("Essai expérimental isolé ; admission complète et reprise non qualifiées.");
    return 0;
}
catch (Exception error)
{
    Console.Error.WriteLine($"ÉCHEC / NON CONCLUANT : {error.GetType().Name} : {error.Message}");
    return 1;
}

sealed class CommitBarrier(TaskCompletionSource reached, TaskCompletionSource release) : DbTransactionInterceptor
{
    public override async ValueTask<InterceptionResult> TransactionCommittingAsync(
        DbTransaction transaction, TransactionEventData eventData, InterceptionResult result,
        CancellationToken cancellationToken = default)
    {
        reached.TrySetResult();
        await release.Task.WaitAsync(cancellationToken);
        return result;
    }
}
