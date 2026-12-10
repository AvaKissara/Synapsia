using Microsoft.EntityFrameworkCore;

namespace Synapsia.Infrastructure.Admission;

public enum WorkerClaimResult { Created, Existing, Rejected }

// Test-only claim; does not grant target-write authority or implement revocation.
public sealed class WorkerClaimService(AdmissionContext db)
{
    public async Task<WorkerClaimResult> ClaimAsync(Guid eventId, Guid executionId, CancellationToken token = default)
    {
        if (eventId == Guid.Empty || executionId == Guid.Empty) return WorkerClaimResult.Rejected;
        await using var tx = await db.Database.BeginTransactionAsync(token);
        var entry = await db.Outbox.FromSqlInterpolated($"SELECT * FROM synapsia_admission_experiment.\"Outbox\" WHERE \"Id\" = {eventId} FOR UPDATE")
            .SingleOrDefaultAsync(token);
        if (entry is null || entry.EventType != "admission.accepted" || entry.ExecutionId != executionId)
            return WorkerClaimResult.Rejected;
        var existing = await db.WorkerInbox.AsNoTracking().SingleOrDefaultAsync(x => x.EventId == eventId, token);
        if (existing is not null)
            return existing.ExecutionId == executionId && await db.WorkerClaims.AsNoTracking()
                .AnyAsync(x => x.EventId == eventId && x.ExecutionId == executionId, token)
                ? WorkerClaimResult.Existing : WorkerClaimResult.Rejected;
        var execution = await db.Executions.AsNoTracking().AnyAsync(x => x.Id == executionId, token);
        var slot = await db.Slots.AsNoTracking().AnyAsync(x => x.Id == 1 && x.ExecutionId == executionId, token);
        if (!execution || !slot) return WorkerClaimResult.Rejected;
        db.WorkerInbox.Add(new WorkerInboxEntry { EventId = eventId, ExecutionId = executionId });
        db.WorkerClaims.Add(new WorkerClaim { EventId = eventId, ExecutionId = executionId });
        await db.SaveChangesAsync(token);
        await tx.CommitAsync(token);
        return WorkerClaimResult.Created;
    }
}
