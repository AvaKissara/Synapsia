using Microsoft.EntityFrameworkCore;
using Synapsia.Application.Admission;
using Synapsia.Infrastructure.Admission;
using Testcontainers.PostgreSql;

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
    Console.WriteLine("Essai séquentiel expérimental ; concurrence et commit incertain non qualifiés.");
    return 0;
}
catch (Exception error)
{
    Console.Error.WriteLine($"ÉCHEC / NON CONCLUANT : {error.GetType().Name} : {error.Message}");
    return 1;
}
