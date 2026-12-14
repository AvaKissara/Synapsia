using Microsoft.EntityFrameworkCore;

namespace Synapsia.Infrastructure.Admission;

public enum WorkerClaimResult { Created, Existing, Rejected }

// Test-only claim; does not grant target-write authority or implement revocation.
public sealed class WorkerClaimService(AdmissionContext db)
{
    public async Task<WorkerClaimResult> ClaimAsync(Guid eventId, Guid executionId, CancellationToken token = default)
        => await ClaimCoreAsync(eventId, executionId, null, false, token);

    // Isolated experiment: the caller supplies the attempt identity; no process authentication is implied.
    public async Task<WorkerClaimResult> ClaimForAttemptAsync(Guid eventId, Guid executionId, Guid attemptId, CancellationToken token = default)
        => await ClaimCoreAsync(eventId, executionId, attemptId, true, token);

    private async Task<WorkerClaimResult> ClaimCoreAsync(Guid eventId, Guid executionId, Guid? attemptId, bool requireAttempt, CancellationToken token)
    {
        if (eventId == Guid.Empty || executionId == Guid.Empty || (requireAttempt && (attemptId is null || attemptId == Guid.Empty))) return WorkerClaimResult.Rejected;
        await using var tx = await db.Database.BeginTransactionAsync(token);
        var entry = await db.Outbox.FromSqlInterpolated($"SELECT * FROM synapsia_admission_experiment.\"Outbox\" WHERE \"Id\" = {eventId} FOR UPDATE")
            .SingleOrDefaultAsync(token);
        if (entry is null || entry.EventType != "admission.accepted" || entry.ExecutionId != executionId)
            return WorkerClaimResult.Rejected;
        var existing = await db.WorkerInbox.AsNoTracking().SingleOrDefaultAsync(x => x.EventId == eventId, token);
        if (existing is not null)
            return existing.ExecutionId == executionId && await db.WorkerClaims.AsNoTracking()
                .AnyAsync(x => x.EventId == eventId && x.ExecutionId == executionId && (requireAttempt ? x.OwnerAttemptId == attemptId : x.OwnerAttemptId == null), token)
                ? WorkerClaimResult.Existing : WorkerClaimResult.Rejected;
        var execution = await db.Executions.AsNoTracking().AnyAsync(x => x.Id == executionId, token);
        var slot = await db.Slots.AsNoTracking().AnyAsync(x => x.Id == 1 && x.ExecutionId == executionId, token);
        if (!execution || !slot) return WorkerClaimResult.Rejected;
        db.WorkerInbox.Add(new WorkerInboxEntry { EventId = eventId, ExecutionId = executionId });
        db.WorkerClaims.Add(new WorkerClaim { EventId = eventId, ExecutionId = executionId, OwnerAttemptId = attemptId });
        await db.SaveChangesAsync(token);
        await tx.CommitAsync(token);
        return WorkerClaimResult.Created;
    }
}
