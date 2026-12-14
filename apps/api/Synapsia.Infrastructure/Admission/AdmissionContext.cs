using Microsoft.EntityFrameworkCore;

namespace Synapsia.Infrastructure.Admission;

// Experimental model: schema creation and real approval lifecycle remain to be designed.
public sealed class AdmissionContext(DbContextOptions<AdmissionContext> options) : DbContext(options)
{
    public DbSet<Approval> Approvals => Set<Approval>();
    public DbSet<GlobalSlot> Slots => Set<GlobalSlot>();
    public DbSet<Execution> Executions => Set<Execution>();
    public DbSet<OutboxEvent> Outbox => Set<OutboxEvent>();
    public DbSet<AdmissionAudit> Audit => Set<AdmissionAudit>();
    public DbSet<WorkerInboxEntry> WorkerInbox => Set<WorkerInboxEntry>();
    public DbSet<WorkerClaim> WorkerClaims => Set<WorkerClaim>();

    protected override void OnModelCreating(ModelBuilder model)
    {
        model.HasDefaultSchema("synapsia_admission_experiment");
        model.UseCollation("C");
        model.Entity<Approval>().HasKey(x => new { x.OrganizationId, x.Id });
        model.Entity<GlobalSlot>().HasKey(x => x.Id);
        model.Entity<GlobalSlot>().ToTable(t => t.HasCheckConstraint("ck_global_slot_id", "\"Id\" = 1"));
        model.Entity<Execution>().HasKey(x => x.Id);
        model.Entity<Execution>().HasIndex(x => new { x.OrganizationId, x.IdempotencyKey }).IsUnique();
        model.Entity<OutboxEvent>().HasKey(x => x.Id);
        model.Entity<OutboxEvent>().HasIndex(x => x.ExecutionId).IsUnique();
        model.Entity<AdmissionAudit>().HasKey(x => x.Id);
        model.Entity<AdmissionAudit>().HasIndex(x => x.ExecutionId).IsUnique();
        model.Entity<WorkerInboxEntry>().HasKey(x => x.EventId);
        model.Entity<WorkerClaim>().HasKey(x => x.EventId);
        model.Entity<WorkerClaim>().HasIndex(x => x.ExecutionId).IsUnique();
    }
}

public sealed class WorkerInboxEntry
{
    public Guid EventId { get; set; }
    public Guid ExecutionId { get; set; }
}

public sealed class WorkerClaim
{
    public Guid EventId { get; set; }
    public Guid ExecutionId { get; set; }
    public string State { get; set; } = "claimed";
    public long Generation { get; set; } = 1;
    // Optional only for the isolated supervisor experiment; existing claim flow does not populate it.
    public Guid? OwnerAttemptId { get; set; }
    public Guid? PriorOwnerAttemptId { get; set; }
}

public sealed class Approval
{
    public string OrganizationId { get; set; } = "";
    public string Id { get; set; } = "";
    public string RevisionId { get; set; } = "";
    public bool Consumed { get; set; }
}

public sealed class GlobalSlot
{
    public int Id { get; set; }
    public Guid? ExecutionId { get; set; }
}

public sealed class Execution
{
    public Guid Id { get; set; }
    public string OrganizationId { get; set; } = "";
    public string IdempotencyKey { get; set; } = "";
    public string RevisionId { get; set; } = "";
    public string ApprovalId { get; set; } = "";
}

public sealed class OutboxEvent
{
    public Guid Id { get; set; }
    public Guid ExecutionId { get; set; }
    public string EventType { get; set; } = "";
    public string Status { get; set; } = "";
    public string? RelayOwner { get; set; }
    public long RelayGeneration { get; set; }
}

public sealed class AdmissionAudit
{
    public Guid Id { get; set; }
    public Guid ExecutionId { get; set; }
    public string Action { get; set; } = "";
}
