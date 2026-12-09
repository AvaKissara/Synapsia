using Microsoft.EntityFrameworkCore;
using Synapsia.Application.Admission;
using Synapsia.Infrastructure.Admission;
using Testcontainers.PostgreSql;
using Npgsql;

static void Check(bool condition, string message)
{
    if (!condition) throw new InvalidOperationException(message);
    Console.WriteLine($"OK {message}");
}

try
{
    // Testcontainers creates a new disposable PostgreSQL instance; no existing DB is used.
    await using var postgres = new PostgreSqlBuilder().WithImage("postgres:18.4").Build();
    await postgres.StartAsync();
    var options = new DbContextOptionsBuilder<AdmissionContext>()
        .UseNpgsql(postgres.GetConnectionString()).Options;
    AdmissionContext NewContext() => new(options);

    await using (var setup = NewContext())
    {
        Check(await setup.Database.EnsureCreatedAsync(), "Schéma créé dans le conteneur temporaire");
        setup.Slots.Add(new GlobalSlot { Id = 1 });
        setup.Approvals.AddRange(
            new Approval { OrganizationId = "org", Id = "approval-1", RevisionId = "revision-1" },
            new Approval { OrganizationId = "org", Id = "approval-2", RevisionId = "revision-2" });
        await setup.SaveChangesAsync();
    }

    var request = new AdmissionRequest("org", "request-1", "revision-1", "approval-1");
    AdmissionResult accepted;
    await using (var writer = NewContext())
        accepted = await new PostgresAdmissionService(writer).AdmitAsync(request);
    Check(accepted.Outcome == AdmissionOutcome.Accepted && accepted.ExecutionId is not null, "Admission acceptée");

    await using (var observer = NewContext())
    {
        var execution = await observer.Executions.AsNoTracking().SingleAsync();
        var approval = await observer.Approvals.AsNoTracking().SingleAsync(x => x.Id == "approval-1");
        var slot = await observer.Slots.AsNoTracking().SingleAsync();
        var outbox = await observer.Outbox.AsNoTracking().SingleAsync();
        var audit = await observer.Audit.AsNoTracking().SingleAsync();
        Check(execution.Id == accepted.ExecutionId && approval.Consumed && slot.ExecutionId == execution.Id
              && outbox.ExecutionId == execution.Id && outbox.Status == "pending" && audit.ExecutionId == execution.Id,
              "Exécution, approbation, créneau, outbox et audit visibles indépendamment");
    }

    await using (var retry = NewContext())
    {
        var replay = await new PostgresAdmissionService(retry).AdmitAsync(request);
        Check(replay.Outcome == AdmissionOutcome.Replay && replay.ExecutionId == accepted.ExecutionId,
            "Répétition identique retrouve la même exécution");
    }
    await using (var retry = NewContext())
    {
        var conflict = await new PostgresAdmissionService(retry).AdmitAsync(request with { RevisionId = "other" });
        Check(conflict.Outcome == AdmissionOutcome.Conflict, "Paramètres incompatibles refusés");
    }
    await using (var retry = NewContext())
    {
        var denied = await new PostgresAdmissionService(retry).AdmitAsync(new("org", "request-2", "revision-2", "approval-2"));
        Check(denied.Outcome == AdmissionOutcome.Denied, "Seconde demande refusée lorsque le créneau est occupé");
    }
    await using (var observer = NewContext())
    {
        Check(await observer.Executions.CountAsync() == 1 && await observer.Outbox.CountAsync() == 1
              && await observer.Audit.CountAsync() == 1
              && !(await observer.Approvals.AsNoTracking().SingleAsync(x => x.Id == "approval-2")).Consumed,
              "Répétition et refus ne créent aucun effet supplémentaire");
    }

    // Reset the synthetic slot only in this isolated disposable test database.
    await using (var setup = NewContext())
    {
        var slot = await setup.Slots.SingleAsync();
        slot.ExecutionId = null;
        await setup.SaveChangesAsync();
        await setup.Database.ExecuteSqlRawAsync("""
            CREATE FUNCTION synapsia_admission_experiment.reject_test_audit() RETURNS trigger
            LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'injected test failure'; END; $$;
            CREATE TRIGGER reject_test_audit BEFORE INSERT ON synapsia_admission_experiment."Audit"
            FOR EACH ROW EXECUTE FUNCTION synapsia_admission_experiment.reject_test_audit();
            """);
    }
    var injectedFailure = false;
    try
    {
        await using var writer = NewContext();
        await new PostgresAdmissionService(writer).AdmitAsync(new("org", "rollback-key", "revision-2", "approval-2"));
    }
    catch (DbUpdateException error) when (error.InnerException is Npgsql.PostgresException pg && pg.SqlState == "P0001")
    {
        injectedFailure = true;
    }
    Check(injectedFailure, "Panne synthétique injectée pendant la transaction");
    await using (var observer = NewContext())
    {
        Check(await observer.Executions.CountAsync() == 1 && await observer.Outbox.CountAsync() == 1
              && await observer.Audit.CountAsync() == 1
              && (await observer.Slots.AsNoTracking().SingleAsync()).ExecutionId is null
              && !(await observer.Approvals.AsNoTracking().SingleAsync(x => x.Id == "approval-2")).Consumed,
              "Rollback sans admission, consommation, réservation ni événement partiels");
    }

    Console.WriteLine("CAS — Deux admissions concurrentes");
    await using (var setup = NewContext())
    {
        await setup.Database.ExecuteSqlRawAsync("""
            DROP TRIGGER reject_test_audit ON synapsia_admission_experiment."Audit";
            CREATE FUNCTION synapsia_admission_experiment.pause_test_audit() RETURNS trigger
            LANGUAGE plpgsql AS $$ BEGIN PERFORM pg_advisory_xact_lock(7298104); RETURN NEW; END; $$;
            CREATE TRIGGER pause_test_audit BEFORE INSERT ON synapsia_admission_experiment."Audit"
            FOR EACH ROW EXECUTE FUNCTION synapsia_admission_experiment.pause_test_audit();
            """);
        setup.Approvals.Add(new Approval { OrganizationId = "org", Id = "approval-3", RevisionId = "revision-3" });
        await setup.SaveChangesAsync();
    }

    using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(30));
    await using var coordinator = new NpgsqlConnection(postgres.GetConnectionString());
    await coordinator.OpenAsync(timeout.Token);
    await using var lockCommand = new NpgsqlCommand("SELECT pg_advisory_lock(7298104)", coordinator);
    await lockCommand.ExecuteNonQueryAsync(timeout.Token);
    var controllerPid = coordinator.ProcessID;

    await using var first = NewContext();
    await using var second = NewContext();
    await first.Database.OpenConnectionAsync(timeout.Token);
    await second.Database.OpenConnectionAsync(timeout.Token);
    var firstPid = ((NpgsqlConnection)first.Database.GetDbConnection()).ProcessID;
    var secondPid = ((NpgsqlConnection)second.Database.GetDbConnection()).ProcessID;

    async Task WaitBlocked(int blocked, int blocker)
    {
        while (true)
        {
            timeout.Token.ThrowIfCancellationRequested();
            await using var command = new NpgsqlCommand("SELECT @blocker = ANY(pg_blocking_pids(@blocked))", coordinator);
            command.Parameters.AddWithValue("blocker", blocker);
            command.Parameters.AddWithValue("blocked", blocked);
            if ((bool)(await command.ExecuteScalarAsync(timeout.Token))!) return;
            await Task.Delay(50, timeout.Token);
        }
    }

    var firstTask = new PostgresAdmissionService(first).AdmitAsync(new("org", "race-1", "revision-2", "approval-2"), timeout.Token);
    await WaitBlocked(firstPid, controllerPid);
    Check(!firstTask.IsCompleted, "La première admission conserve le verrou pendant sa transaction");
    var secondTask = new PostgresAdmissionService(second).AdmitAsync(new("org", "race-2", "revision-3", "approval-3"), timeout.Token);
    await WaitBlocked(secondPid, firstPid);
    Check(!secondTask.IsCompleted, "La seconde admission attend effectivement la première dans PostgreSQL");
    await using (var observer = NewContext())
        Check(await observer.Executions.CountAsync(timeout.Token) == 1, "Aucune admission concurrente non validée n'est visible");
    await using (var unlockCommand = new NpgsqlCommand("SELECT pg_advisory_unlock(7298104)", coordinator))
        Check((bool)(await unlockCommand.ExecuteScalarAsync(timeout.Token))!, "La barrière expérimentale est libérée");
    var firstResult = await firstTask.WaitAsync(timeout.Token);
    var secondResult = await secondTask.WaitAsync(timeout.Token);
    Check(firstResult.Outcome == AdmissionOutcome.Accepted && secondResult.Outcome == AdmissionOutcome.Denied,
        "La première admission réussit et la seconde est refusée");
    await using (var observer = NewContext())
    {
        var approvals = await observer.Approvals.AsNoTracking().ToListAsync(timeout.Token);
        var winning = await observer.Executions.AsNoTracking().SingleAsync(x => x.Id == firstResult.ExecutionId, timeout.Token);
        Check(approvals.Single(x => x.Id == "approval-2").Consumed
              && !approvals.Single(x => x.Id == "approval-3").Consumed
              && (await observer.Slots.AsNoTracking().SingleAsync(timeout.Token)).ExecutionId == winning.Id
              && await observer.Executions.CountAsync(timeout.Token) == 2
              && await observer.Outbox.CountAsync(timeout.Token) == 2
              && await observer.Audit.CountAsync(timeout.Token) == 2,
            "Une seule nouvelle exécution et une seule approbation consommée sont persistées");
    }
    Console.WriteLine("Concurrence expérimentale ; rollback concurrent et commit incertain non qualifiés.");
    return 0;
}
catch (Exception error)
{
    Console.Error.WriteLine($"ÉCHEC / NON CONCLUANT : {error.GetType().Name} : {error.Message}");
    return 1;
}
