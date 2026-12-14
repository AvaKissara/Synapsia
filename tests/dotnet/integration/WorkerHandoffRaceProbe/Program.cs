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
    Console.Error.WriteLine("Usage: WorkerHandoffRaceProbe <python>");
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
    await using (var setup = Db())
    {
        Check(await setup.Database.EnsureCreatedAsync(timeout.Token), "Schéma expérimental initialisé");
        setup.Slots.Add(new GlobalSlot { Id = 1 });
        setup.Approvals.AddRange(
            new Approval { OrganizationId = "org", Id = "approval-commit", RevisionId = "revision-commit" },
            new Approval { OrganizationId = "org", Id = "approval-rollback", RevisionId = "revision-rollback" });
        await setup.SaveChangesAsync(timeout.Token);
    }
    foreach (var rollback in new[] { false, true })
    {
        var suffix = rollback ? "rollback" : "commit";
        Console.WriteLine(rollback ? "CAS — Rollback du premier transfert concurrent" : "CAS — Commit du premier transfert concurrent");
        if (rollback)
        {
            await using var reset = Db();
            (await reset.Slots.SingleAsync(timeout.Token)).ExecutionId = null; // Disposable test DB only.
            await reset.SaveChangesAsync(timeout.Token);
        }
        Guid eventId, executionId;
        var oldAttempt = Guid.NewGuid();
        var firstAttempt = Guid.NewGuid();
        var secondAttempt = Guid.NewGuid();
        await using (var admissionDb = Db())
        {
            var admitted = await new PostgresAdmissionService(admissionDb).AdmitAsync(new("org", "request-" + suffix, "revision-" + suffix, "approval-" + suffix), timeout.Token);
            Check(admitted.Outcome == AdmissionOutcome.Accepted && admitted.ExecutionId.HasValue, "Admission synthétique persistée");
            executionId = admitted.ExecutionId!.Value;
            eventId = await admissionDb.Outbox.AsNoTracking().Where(x => x.ExecutionId == executionId).Select(x => x.Id).SingleAsync(timeout.Token);
            Check(await new WorkerClaimService(admissionDb).ClaimForAttemptAsync(eventId, executionId, oldAttempt, timeout.Token) == WorkerClaimResult.Created,
                "Prise en charge liée à la tentative initiale");
        }
        using var owner = new Process { StartInfo = new ProcessStartInfo(args[0])
        {
            UseShellExecute = false, RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true
        } };
        owner.StartInfo.ArgumentList.Add("-u");
        owner.StartInfo.ArgumentList.Add("-c");
        owner.StartInfo.ArgumentList.Add("import sys; print('READY', flush=True); sys.stdin.readline()");
        if (!owner.Start()) throw new InvalidOperationException("Démarrage du propriétaire synthétique impossible");
        var stderr = owner.StandardError.ReadToEndAsync(timeout.Token);
        var prepared = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var release = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        try
        {
            Check(await owner.StandardOutput.ReadLineAsync(timeout.Token) == "READY", "Processus synthétique vivant");
            var firstOptions = new DbContextOptionsBuilder<AdmissionContext>().UseNpgsql(direct.ConnectionString)
                .AddInterceptors(new HandoffBarrier(prepared, release, rollback)).Options;
            await using var firstDb = new AdmissionContext(firstOptions);
            await using var secondDb = Db();
            await using var control = new NpgsqlConnection(direct.ConnectionString);
            await firstDb.Database.OpenConnectionAsync(timeout.Token);
            await secondDb.Database.OpenConnectionAsync(timeout.Token);
            await control.OpenAsync(timeout.Token);
            var firstPid = ((NpgsqlConnection)firstDb.Database.GetDbConnection()).ProcessID;
            var secondPid = ((NpgsqlConnection)secondDb.Database.GetDbConnection()).ProcessID;
            var first = new ExperimentalSupervisedRecovery(new ExperimentalWorkerRecovery(firstDb));
            var second = new ExperimentalSupervisedRecovery(new ExperimentalWorkerRecovery(secondDb));
            // Both registrations are test assertions about the same Process handle, not independent proof of ownership.
            var firstTicket = first.RegisterLiveOwner(eventId, executionId, 1, oldAttempt, owner);
            var secondTicket = second.RegisterLiveOwner(eventId, executionId, 1, oldAttempt, owner);
            Check(await first.TransferAfterObservedExitAsync(firstTicket, eventId, executionId, 1, firstAttempt, timeout.Token) == WorkerRecoveryResult.Rejected,
                "Aucun transfert tant que le processus enregistré est vivant");
            owner.Kill(entireProcessTree: true);
            await owner.WaitForExitAsync(timeout.Token);
            Check(owner.HasExited, "Fin du processus enregistrée sur le handle");
            var firstTask = first.TransferAfterObservedExitAsync(firstTicket, eventId, executionId, 1, firstAttempt, timeout.Token);
            await prepared.Task.WaitAsync(timeout.Token);
            Check(true, "Le premier transfert est préparé avant commit");
            var secondTask = second.TransferAfterObservedExitAsync(secondTicket, eventId, executionId, 1, secondAttempt, timeout.Token);
            while (true)
            {
                timeout.Token.ThrowIfCancellationRequested();
                if (secondTask.IsCompleted) throw new InvalidOperationException("Le second transfert n'a pas attendu le verrou PostgreSQL");
                await using var query = new NpgsqlCommand("SELECT @blocker = ANY(pg_blocking_pids(@blocked))", control);
                query.Parameters.AddWithValue("blocker", firstPid);
                query.Parameters.AddWithValue("blocked", secondPid);
                if ((bool)(await query.ExecuteScalarAsync(timeout.Token))!) break;
                await Task.Delay(50, timeout.Token);
            }
            Check(true, "PostgreSQL confirme l'attente du second transfert");
            await using (var observer = Db())
                Check(await observer.WorkerClaims.CountAsync(x => x.EventId == eventId && x.ExecutionId == executionId && x.State == "claimed" && x.Generation == 1 && x.OwnerAttemptId == oldAttempt, timeout.Token) == 1,
                    "Le transfert non validé reste invisible indépendamment");
            release.TrySetResult();
            if (rollback)
            {
                var aborted = false;
                try { await firstTask.WaitAsync(timeout.Token); }
                catch (SyntheticHandoffAbortException) { aborted = true; }
                Check(aborted, "Le premier transfert est annulé avant commit");
                Check(await secondTask.WaitAsync(timeout.Token) == WorkerRecoveryResult.Recovered, "Le second transfert réussit après rollback");
            }
            else
            {
                Check(await firstTask.WaitAsync(timeout.Token) == WorkerRecoveryResult.Recovered, "Le premier transfert est validé");
                Check(await secondTask.WaitAsync(timeout.Token) == WorkerRecoveryResult.Rejected, "Le transfert vers l'autre tentative est refusé");
            }
            var winner = rollback ? secondAttempt : firstAttempt;
            var loser = rollback ? firstAttempt : secondAttempt;
            var retrySupervisor = rollback ? second : first;
            var retryTicket = rollback ? secondTicket : firstTicket;
            Check(await retrySupervisor.TransferAfterObservedExitAsync(retryTicket, eventId, executionId, 1, winner, timeout.Token) == WorkerRecoveryResult.AlreadyRecovering,
                "La répétition du transfert gagnant retrouve le même résultat");
            Check(await retrySupervisor.TransferAfterObservedExitAsync(retryTicket, eventId, executionId, 1, loser, timeout.Token) == WorkerRecoveryResult.Rejected,
                "Une répétition vers l'autre tentative est refusée");
            await using (var claimDb = Db())
            {
                var claim = new WorkerClaimService(claimDb);
                Check(await claim.ClaimForAttemptAsync(eventId, executionId, winner, timeout.Token) == WorkerClaimResult.Existing,
                    "La tentative gagnante retrouve la prise en charge");
                Check(await claim.ClaimForAttemptAsync(eventId, executionId, loser, timeout.Token) == WorkerClaimResult.Rejected,
                    "La tentative perdante ne retrouve pas la prise en charge");
            }
            await using (var observer = Db())
                Check(await observer.WorkerInbox.CountAsync(x => x.EventId == eventId && x.ExecutionId == executionId, timeout.Token) == 1
                      && await observer.WorkerClaims.CountAsync(x => x.EventId == eventId && x.ExecutionId == executionId && x.OwnerAttemptId == winner && x.PriorOwnerAttemptId == oldAttempt && x.State == "recovering" && x.Generation == 2, timeout.Token) == 1
                      && await observer.WorkerClaims.CountAsync(x => x.EventId == eventId, timeout.Token) == 1,
                    "Une seule prise en charge liée au gagnant est persistée indépendamment");
        }
        finally
        {
            release.TrySetResult();
            if (!owner.HasExited) { owner.Kill(entireProcessTree: true); await owner.WaitForExitAsync(); }
            var error = await stderr;
            if (!string.IsNullOrWhiteSpace(error)) Console.Error.WriteLine("Processus : " + error);
        }
    }
    Console.WriteLine("Course de transfert expérimentale ; identité des processus, broker et autorité cible non qualifiés.");
    return 0;
}
catch (Exception error)
{
    Console.Error.WriteLine($"ÉCHEC / NON CONCLUANT : {error.GetType().Name} : {error.Message}");
    return 1;
}

sealed class SyntheticHandoffAbortException : Exception;

sealed class HandoffBarrier(TaskCompletionSource reached, TaskCompletionSource release, bool abort) : DbTransactionInterceptor
{
    public override async ValueTask<InterceptionResult> TransactionCommittingAsync(
        DbTransaction transaction, TransactionEventData eventData, InterceptionResult result, CancellationToken cancellationToken = default)
    {
        reached.TrySetResult();
        await release.Task.WaitAsync(cancellationToken);
        if (abort) throw new SyntheticHandoffAbortException();
        return result;
    }
}
