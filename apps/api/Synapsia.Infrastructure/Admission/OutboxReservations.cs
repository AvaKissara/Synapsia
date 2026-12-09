using Microsoft.EntityFrameworkCore;

namespace Synapsia.Infrastructure.Admission;

public sealed record OutboxReservation(Guid EventId, Guid ExecutionId, string Owner, long Generation);

// Experimental: use a fresh scoped context per operation. Not registered with the API.
public sealed class OutboxReservations(AdmissionContext db)
{
    public async Task<OutboxReservation?> TryReserveAsync(Guid eventId, string owner, CancellationToken token = default)
    {
        ArgumentException.ThrowIfNullOrEmpty(owner);
        await using var transaction = await db.Database.BeginTransactionAsync(token);
        var entry = await db.Outbox.FromSqlInterpolated($"SELECT * FROM synapsia_admission_experiment.\"Outbox\" WHERE \"Id\" = {eventId} AND \"Status\" = 'pending' FOR UPDATE SKIP LOCKED")
            .SingleOrDefaultAsync(token);
        if (entry is null) return null;
        entry.Status = "in_flight";
        entry.RelayOwner = owner;
        entry.RelayGeneration = checked(entry.RelayGeneration + 1);
        await db.SaveChangesAsync(token);
        await transaction.CommitAsync(token);
        return new(entry.Id, entry.ExecutionId, owner, entry.RelayGeneration);
    }

    public async Task<bool> MarkConfirmedAsync(OutboxReservation claim, CancellationToken token = default)
    {
        ArgumentNullException.ThrowIfNull(claim);
        var count = await db.Outbox.Where(x => x.Id == claim.EventId && x.Status == "in_flight"
                && x.RelayOwner == claim.Owner && x.RelayGeneration == claim.Generation)
            .ExecuteUpdateAsync(setters => setters.SetProperty(x => x.Status, "confirmed"), token);
        return count == 1;
    }

    // Caller must independently establish owner termination. A timeout alone is not proof.
    public async Task<bool> RequeueAfterConfirmedOwnerExitAsync(OutboxReservation claim, CancellationToken token = default)
    {
        ArgumentNullException.ThrowIfNull(claim);
        var count = await db.Outbox.Where(x => x.Id == claim.EventId && x.Status == "in_flight"
                && x.RelayOwner == claim.Owner && x.RelayGeneration == claim.Generation)
            .ExecuteUpdateAsync(setters => setters.SetProperty(x => x.Status, "pending")
                .SetProperty(x => x.RelayOwner, (string?)null), token);
        return count == 1;
    }
}
