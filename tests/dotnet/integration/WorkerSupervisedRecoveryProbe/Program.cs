using System.Diagnostics;
using Microsoft.EntityFrameworkCore;
using Npgsql;
using Synapsia.Application.Admission;
using Synapsia.Infrastructure.Admission;
using Testcontainers.PostgreSql;

if (args.Length != 1 || !File.Exists(args[0]))
{
    Console.Error.WriteLine("Usage: WorkerSupervisedRecoveryProbe <python>");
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
    Guid eventId;
    Guid executionId;
    var ownerAttemptId = Guid.NewGuid();
    var otherAttemptId = Guid.NewGuid();
    await using (var setup = Db())
    {
        Check(await setup.Database.EnsureCreatedAsync(timeout.Token), "Schéma expérimental initialisé");
        setup.Slots.Add(new GlobalSlot { Id = 1 });
        setup.Approvals.Add(new Approval { OrganizationId = "org", Id = "approval", RevisionId = "revision" });
        await setup.SaveChangesAsync(timeout.Token);
    }
    await using (var admissionDb = Db())
    {
        var admission = await new PostgresAdmissionService(admissionDb).AdmitAsync(new("org", "request", "revision", "approval"), timeout.Token);
        Check(admission.Outcome == AdmissionOutcome.Accepted && admission.ExecutionId.HasValue, "Admission synthétique persistée");
        executionId = admission.ExecutionId!.Value;
        eventId = await admissionDb.Outbox.AsNoTracking().Where(x => x.ExecutionId == executionId).Select(x => x.Id).SingleAsync(timeout.Token);
    }
    using var worker = new Process { StartInfo = new ProcessStartInfo(args[0])
    {
        UseShellExecute = false, RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true
    } };
    worker.StartInfo.ArgumentList.Add("-u");
    worker.StartInfo.ArgumentList.Add("-c");
    worker.StartInfo.ArgumentList.Add("import sys; print('READY ' + ' '.join(sys.argv[1:]), flush=True); sys.stdin.readline()");
    worker.StartInfo.ArgumentList.Add(eventId.ToString());
    worker.StartInfo.ArgumentList.Add(executionId.ToString());
    worker.StartInfo.ArgumentList.Add(ownerAttemptId.ToString());
    if (!worker.Start()) throw new InvalidOperationException("Démarrage du processus synthétique impossible");
    var workerError = worker.StandardError.ReadToEndAsync(timeout.Token);
    try
    {
        Check(await worker.StandardOutput.ReadLineAsync(timeout.Token) == $"READY {eventId} {executionId} {ownerAttemptId}", "Le processus synthétique annonce les identités confiées");
        await using (var claimDb = Db())
        {
            var claim = new WorkerClaimService(claimDb);
            Check(await claim.ClaimForAttemptAsync(eventId, executionId, ownerAttemptId, timeout.Token) == WorkerClaimResult.Created,
                "La prise en charge persiste l'identité de la tentative synthétique");
            Check(await claim.ClaimForAttemptAsync(eventId, executionId, ownerAttemptId, timeout.Token) == WorkerClaimResult.Existing,
                "La répétition avec la même tentative retrouve la prise en charge");
            Check(await claim.ClaimForAttemptAsync(eventId, executionId, otherAttemptId, timeout.Token) == WorkerClaimResult.Rejected,
                "Une tentative différente ne se présente pas comme propriétaire existant");
        }
        await using (var observer = Db())
            Check(await observer.WorkerClaims.CountAsync(x => x.EventId == eventId && x.ExecutionId == executionId && x.State == "claimed" && x.Generation == 1 && x.OwnerAttemptId == ownerAttemptId, timeout.Token) == 1,
                "L'identité de la tentative est visible indépendamment en base");
        await using var db = Db();
        var supervised = new ExperimentalSupervisedRecovery(new ExperimentalWorkerRecovery(db));
        var ticket = supervised.RegisterLiveOwner(eventId, executionId, 1, ownerAttemptId, worker);
        Check(!worker.HasExited, "Le superviseur conserve le handle du processus vivant");
        Check(await supervised.RecoverAfterObservedExitAsync(ticket, eventId, executionId, 1, timeout.Token) == WorkerRecoveryResult.Rejected,
            "La reprise est refusée tant que le processus enregistré est vivant");
        Check(await supervised.RecoverAfterObservedExitAsync(Guid.NewGuid(), eventId, executionId, 1, timeout.Token) == WorkerRecoveryResult.Rejected,
            "Un ticket inconnu est refusé");
        Check(await supervised.RecoverAfterObservedExitAsync(ticket, Guid.NewGuid(), executionId, 1, timeout.Token) == WorkerRecoveryResult.Rejected,
            "Un autre événement est refusé");
        Check(await supervised.RecoverAfterObservedExitAsync(ticket, eventId, Guid.NewGuid(), 1, timeout.Token) == WorkerRecoveryResult.Rejected,
            "Une autre exécution est refusée");
        Check(await supervised.RecoverAfterObservedExitAsync(ticket, eventId, executionId, 2, timeout.Token) == WorkerRecoveryResult.Rejected,
            "Une autre génération est refusée");
        using (var otherWorker = new Process { StartInfo = new ProcessStartInfo(args[0])
        {
            UseShellExecute = false, RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true
        } })
        {
            otherWorker.StartInfo.ArgumentList.Add("-u");
            otherWorker.StartInfo.ArgumentList.Add("-c");
            otherWorker.StartInfo.ArgumentList.Add("import sys; print('READY', flush=True); sys.stdin.readline()");
            if (!otherWorker.Start()) throw new InvalidOperationException("Démarrage de l'autre processus impossible");
            var otherError = otherWorker.StandardError.ReadToEndAsync(timeout.Token);
            try
            {
                Check(await otherWorker.StandardOutput.ReadLineAsync(timeout.Token) == "READY", "Une autre tentative synthétique est lancée");
                var otherSupervisor = new ExperimentalSupervisedRecovery(new ExperimentalWorkerRecovery(db));
                var otherTicket = otherSupervisor.RegisterLiveOwner(eventId, executionId, 1, otherAttemptId, otherWorker);
                otherWorker.Kill(entireProcessTree: true);
                await otherWorker.WaitForExitAsync(timeout.Token);
                Check(otherWorker.HasExited && !worker.HasExited, "L'autre processus est terminé tandis que le propriétaire déclaré reste vivant");
                Check(await otherSupervisor.RecoverAfterObservedExitAsync(otherTicket, eventId, executionId, 1, timeout.Token) == WorkerRecoveryResult.Rejected,
                    "La fin observée d'une autre tentative ne permet pas la reprise");
            }
            finally
            {
                if (!otherWorker.HasExited) { otherWorker.Kill(entireProcessTree: true); await otherWorker.WaitForExitAsync(); }
                var error = await otherError;
                if (!string.IsNullOrWhiteSpace(error)) Console.Error.WriteLine("Autre processus : " + error);
            }
        }
        await using (var observer = Db())
            Check(await observer.WorkerClaims.CountAsync(x => x.EventId == eventId && x.ExecutionId == executionId && x.State == "claimed" && x.Generation == 1 && x.OwnerAttemptId == ownerAttemptId, timeout.Token) == 1,
                "Aucune reprise n'est persistée pendant que le processus est vivant");
        worker.Kill(entireProcessTree: true);
        await worker.WaitForExitAsync(timeout.Token);
        Check(worker.HasExited, "La fin du processus enregistré est confirmée sur son handle");
        Check(await supervised.RecoverAfterObservedExitAsync(ticket, eventId, Guid.NewGuid(), 1, timeout.Token) == WorkerRecoveryResult.Rejected,
            "La fin observée ne vaut pas pour une autre exécution");
        var newSupervisor = new ExperimentalSupervisedRecovery(new ExperimentalWorkerRecovery(db));
        Check(await newSupervisor.RecoverAfterObservedExitAsync(ticket, eventId, executionId, 1, timeout.Token) == WorkerRecoveryResult.Rejected,
            "Un superviseur sans enregistrement refuse le ticket après redémarrage simulé");
        Check(await supervised.RecoverAfterObservedExitAsync(ticket, eventId, executionId, 1, timeout.Token) == WorkerRecoveryResult.Recovered,
            "La reprise est effectuée après observation de la fin");
        Check(await supervised.RecoverAfterObservedExitAsync(ticket, eventId, executionId, 1, timeout.Token) == WorkerRecoveryResult.AlreadyRecovering,
            "Une répétition n'avance pas de nouveau la génération");
        Check(await new ExperimentalWorkerRecovery(db).RecoverAfterConfirmedExitForAttemptAsync(eventId, executionId, 1, otherAttemptId, true, timeout.Token) == WorkerRecoveryResult.Rejected,
            "Une autre tentative ne peut pas revendiquer la reprise déjà enregistrée");
        Check(await supervised.RecoverAfterObservedExitAsync(ticket, eventId, executionId, 2, timeout.Token) == WorkerRecoveryResult.Rejected,
            "Le ticket de génération 1 ne permet pas une reprise de génération 2");
        await using (var observer = Db())
            Check(await observer.WorkerInbox.CountAsync(x => x.EventId == eventId && x.ExecutionId == executionId, timeout.Token) == 1
                  && await observer.WorkerClaims.CountAsync(x => x.EventId == eventId && x.ExecutionId == executionId && x.State == "recovering" && x.Generation == 2 && x.OwnerAttemptId == ownerAttemptId, timeout.Token) == 1
                  && await observer.WorkerClaims.CountAsync(x => x.EventId == eventId, timeout.Token) == 1,
                "Une seule entrée inbox et une seule reprise de génération 2 sont persistées");
    }
    finally
    {
        if (!worker.HasExited) { worker.Kill(entireProcessTree: true); await worker.WaitForExitAsync(); }
        var error = await workerError;
        if (!string.IsNullOrWhiteSpace(error)) Console.Error.WriteLine("Processus : " + error);
    }
    Console.WriteLine("Supervision locale synthétique ; association de propriétaire confiée au harnais, autorité cible et récupération produit non qualifiées.");
    return 0;
}
catch (Exception error)
{
    Console.Error.WriteLine($"ÉCHEC / NON CONCLUANT : {error.GetType().Name} : {error.Message}");
    return 1;
}
