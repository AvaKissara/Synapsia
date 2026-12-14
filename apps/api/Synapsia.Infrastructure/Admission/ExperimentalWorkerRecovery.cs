using Microsoft.EntityFrameworkCore;

namespace Synapsia.Infrastructure.Admission;

public enum WorkerRecoveryResult { Recovered, AlreadyRecovering, Rejected }

// Test-only transition. The caller must independently establish the owner's exit;
// the boolean is an assertion, not a proof or a process-liveness check. No target authority is granted.
public sealed class ExperimentalWorkerRecovery(AdmissionContext db)
{
    // Test-only handoff. The caller asserts observed exit; this does not authenticate either process.
    public async Task<WorkerRecoveryResult> TransferAfterConfirmedExitAsync(
        Guid eventId, Guid executionId, long expectedGeneration, Guid priorAttemptId, Guid nextAttemptId, bool ownerExitConfirmed, CancellationToken token = default)
    {
        if (!ownerExitConfirmed || eventId == Guid.Empty || executionId == Guid.Empty || priorAttemptId == Guid.Empty || nextAttemptId == Guid.Empty
            || priorAttemptId == nextAttemptId || expectedGeneration < 1 || expectedGeneration == long.MaxValue)
            return WorkerRecoveryResult.Rejected;
        await using var tx = await db.Database.BeginTransactionAsync(token);
        var changed = await db.WorkerClaims
            .Where(x => x.EventId == eventId && x.ExecutionId == executionId && x.State == "claimed" && x.Generation == expectedGeneration && x.OwnerAttemptId == priorAttemptId)
            .ExecuteUpdateAsync(s => s.SetProperty(x => x.State, "recovering")
                .SetProperty(x => x.Generation, expectedGeneration + 1)
                .SetProperty(x => x.PriorOwnerAttemptId, priorAttemptId)
                .SetProperty(x => x.OwnerAttemptId, nextAttemptId), token);
        if (changed == 1)
        {
            await tx.CommitAsync(token);
            return WorkerRecoveryResult.Recovered;
        }
        var alreadyTransferred = await db.WorkerClaims.AsNoTracking().AnyAsync(x => x.EventId == eventId && x.ExecutionId == executionId
            && x.State == "recovering" && x.Generation == expectedGeneration + 1 && x.PriorOwnerAttemptId == priorAttemptId && x.OwnerAttemptId == nextAttemptId, token);
        return alreadyTransferred ? WorkerRecoveryResult.AlreadyRecovering : WorkerRecoveryResult.Rejected;
    }

    public async Task<WorkerRecoveryResult> RecoverAfterConfirmedExitAsync(
        Guid eventId, Guid executionId, long expectedGeneration, bool ownerExitConfirmed, CancellationToken token = default)
        => await RecoverAsync(eventId, executionId, expectedGeneration, ownerExitConfirmed, null, false, token);

    // An attempt identifier narrows the experimental transition; it is not proof of process ownership.
    public async Task<WorkerRecoveryResult> RecoverAfterConfirmedExitForAttemptAsync(
        Guid eventId, Guid executionId, long expectedGeneration, Guid attemptId, bool ownerExitConfirmed, CancellationToken token = default)
        => await RecoverAsync(eventId, executionId, expectedGeneration, ownerExitConfirmed, attemptId, true, token);

    private async Task<WorkerRecoveryResult> RecoverAsync(
        Guid eventId, Guid executionId, long expectedGeneration, bool ownerExitConfirmed, Guid? attemptId, bool requireAttempt, CancellationToken token)
    {
        if (!ownerExitConfirmed || eventId == Guid.Empty || executionId == Guid.Empty || expectedGeneration < 1 || expectedGeneration == long.MaxValue || (requireAttempt && (attemptId is null || attemptId == Guid.Empty)))
            return WorkerRecoveryResult.Rejected;

        await using var tx = await db.Database.BeginTransactionAsync(token);
        var changed = await db.WorkerClaims
            .Where(x => x.EventId == eventId && x.ExecutionId == executionId && x.State == "claimed" && x.Generation == expectedGeneration && (!requireAttempt || x.OwnerAttemptId == attemptId))
            .ExecuteUpdateAsync(s => s.SetProperty(x => x.State, "recovering").SetProperty(x => x.Generation, expectedGeneration + 1), token);
        if (changed == 1)
        {
            await tx.CommitAsync(token);
            return WorkerRecoveryResult.Recovered;
        }

        var alreadyRecovering = await db.WorkerClaims.AsNoTracking().AnyAsync(
            x => x.EventId == eventId && x.ExecutionId == executionId && x.State == "recovering" && x.Generation == expectedGeneration + 1 && (!requireAttempt || x.OwnerAttemptId == attemptId), token);
        return alreadyRecovering ? WorkerRecoveryResult.AlreadyRecovering : WorkerRecoveryResult.Rejected;
    }
}
