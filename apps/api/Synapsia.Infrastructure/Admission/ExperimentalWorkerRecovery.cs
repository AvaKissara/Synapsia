using Microsoft.EntityFrameworkCore;

namespace Synapsia.Infrastructure.Admission;

public enum WorkerRecoveryResult { Recovered, AlreadyRecovering, Rejected }

// Test-only transition. The caller must independently establish the owner's exit;
// the boolean is an assertion, not a proof or a process-liveness check. No target authority is granted.
public sealed class ExperimentalWorkerRecovery(AdmissionContext db)
{
    public async Task<WorkerRecoveryResult> RecoverAfterConfirmedExitAsync(
        Guid eventId, Guid executionId, long expectedGeneration, bool ownerExitConfirmed, CancellationToken token = default)
    {
        if (!ownerExitConfirmed || eventId == Guid.Empty || executionId == Guid.Empty || expectedGeneration < 1 || expectedGeneration == long.MaxValue)
            return WorkerRecoveryResult.Rejected;

        await using var tx = await db.Database.BeginTransactionAsync(token);
        var changed = await db.WorkerClaims
            .Where(x => x.EventId == eventId && x.ExecutionId == executionId && x.State == "claimed" && x.Generation == expectedGeneration)
            .ExecuteUpdateAsync(s => s.SetProperty(x => x.State, "recovering").SetProperty(x => x.Generation, expectedGeneration + 1), token);
        if (changed == 1)
        {
            await tx.CommitAsync(token);
            return WorkerRecoveryResult.Recovered;
        }

        var alreadyRecovering = await db.WorkerClaims.AsNoTracking().AnyAsync(
            x => x.EventId == eventId && x.ExecutionId == executionId && x.State == "recovering" && x.Generation == expectedGeneration + 1, token);
        return alreadyRecovering ? WorkerRecoveryResult.AlreadyRecovering : WorkerRecoveryResult.Rejected;
    }
}
