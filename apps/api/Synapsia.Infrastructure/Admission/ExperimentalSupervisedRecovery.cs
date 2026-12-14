using System.ComponentModel;
using System.Diagnostics;

namespace Synapsia.Infrastructure.Admission;

// Test-only, in-memory supervisor. Registration is a trusted assertion by the
// caller that this process corresponds to the persisted attempt identifier.
// A restart loses registrations and fails closed. This is not a security boundary.
public sealed class ExperimentalSupervisedRecovery(ExperimentalWorkerRecovery recovery)
{
    private sealed record Registration(Guid EventId, Guid ExecutionId, long Generation, Guid AttemptId, Process Owner);
    private readonly Dictionary<Guid, Registration> registrations = new();
    private readonly object sync = new();

    public Guid RegisterLiveOwner(Guid eventId, Guid executionId, long generation, Guid attemptId, Process owner)
    {
        ArgumentNullException.ThrowIfNull(owner);
        if (eventId == Guid.Empty || executionId == Guid.Empty || attemptId == Guid.Empty || generation < 1 || generation == long.MaxValue)
            throw new ArgumentException("Identité ou génération invalide.");
        try
        {
            if (owner.HasExited) throw new ArgumentException("Le processus doit être vivant lors de son enregistrement.");
        }
        catch (InvalidOperationException error) { throw new ArgumentException("Le handle du processus doit être actif.", nameof(owner), error); }
        catch (Win32Exception error) { throw new ArgumentException("État du processus inaccessible.", nameof(owner), error); }
        lock (sync)
        {
            if (registrations.Values.Any(x => x.EventId == eventId))
                throw new InvalidOperationException("Un propriétaire est déjà enregistré pour cet événement.");
            var ticket = Guid.NewGuid();
            registrations.Add(ticket, new(eventId, executionId, generation, attemptId, owner));
            return ticket;
        }
    }

    public async Task<WorkerRecoveryResult> RecoverAfterObservedExitAsync(
        Guid ticket, Guid eventId, Guid executionId, long generation, CancellationToken token = default)
    {
        Registration? registration;
        lock (sync) registrations.TryGetValue(ticket, out registration);
        if (registration is null || registration.EventId != eventId || registration.ExecutionId != executionId || registration.Generation != generation)
            return WorkerRecoveryResult.Rejected;
        try
        {
            if (!registration.Owner.HasExited) return WorkerRecoveryResult.Rejected;
        }
        catch (InvalidOperationException) { return WorkerRecoveryResult.Rejected; }
        catch (Win32Exception) { return WorkerRecoveryResult.Rejected; }
        return await recovery.RecoverAfterConfirmedExitForAttemptAsync(eventId, executionId, generation, registration.AttemptId, true, token);
    }

    public async Task<WorkerRecoveryResult> TransferAfterObservedExitAsync(
        Guid ticket, Guid eventId, Guid executionId, long generation, Guid nextAttemptId, CancellationToken token = default)
    {
        Registration? registration;
        lock (sync) registrations.TryGetValue(ticket, out registration);
        if (registration is null || registration.EventId != eventId || registration.ExecutionId != executionId || registration.Generation != generation)
            return WorkerRecoveryResult.Rejected;
        try
        {
            if (!registration.Owner.HasExited) return WorkerRecoveryResult.Rejected;
        }
        catch (InvalidOperationException) { return WorkerRecoveryResult.Rejected; }
        catch (Win32Exception) { return WorkerRecoveryResult.Rejected; }
        return await recovery.TransferAfterConfirmedExitAsync(eventId, executionId, generation, registration.AttemptId, nextAttemptId, true, token);
    }
}
