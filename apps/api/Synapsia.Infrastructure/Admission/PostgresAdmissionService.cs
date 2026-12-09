using Microsoft.EntityFrameworkCore;
using Synapsia.Application.Admission;

namespace Synapsia.Infrastructure.Admission;

// Experimental only: callers must resolve authentication and approval eligibility first.
public sealed class PostgresAdmissionService(AdmissionContext db) : IAdmissionService
{
    public async Task<AdmissionResult> AdmitAsync(AdmissionRequest request, CancellationToken cancellationToken = default)
    {
        ArgumentNullException.ThrowIfNull(request);
        if (new[] { request.OrganizationId, request.IdempotencyKey, request.RevisionId, request.ApprovalId }
            .Any(string.IsNullOrEmpty))
            throw new ArgumentException("Les identifiants doivent être non vides.", nameof(request));

        await using var transaction = await db.Database.BeginTransactionAsync(cancellationToken);
        // The global slot serializes both new admissions and idempotent repeats.
        var slot = await db.Slots.FromSqlRaw(
            "SELECT * FROM synapsia_admission_experiment.\"Slots\" WHERE \"Id\" = 1 FOR UPDATE")
            .SingleOrDefaultAsync(cancellationToken)
            ?? throw new InvalidOperationException("Créneau global absent.");

        var existing = await db.Executions.AsNoTracking().SingleOrDefaultAsync(
            x => x.OrganizationId == request.OrganizationId && x.IdempotencyKey == request.IdempotencyKey,
            cancellationToken);
        if (existing is not null)
        {
            var matches = existing.RevisionId == request.RevisionId && existing.ApprovalId == request.ApprovalId;
            return matches ? new(AdmissionOutcome.Replay, existing.Id) : new(AdmissionOutcome.Conflict, null);
        }

        var approval = await db.Approvals.FromSqlInterpolated(
            $"SELECT * FROM synapsia_admission_experiment.\"Approvals\" WHERE \"OrganizationId\" = {request.OrganizationId} AND \"Id\" = {request.ApprovalId} FOR UPDATE")
            .SingleOrDefaultAsync(cancellationToken);
        if (slot.ExecutionId is not null || approval is null || approval.Consumed || approval.RevisionId != request.RevisionId)
            return new(AdmissionOutcome.Denied, null);

        var id = Guid.NewGuid();
        db.Executions.Add(new Execution { Id = id, OrganizationId = request.OrganizationId,
            IdempotencyKey = request.IdempotencyKey, RevisionId = request.RevisionId, ApprovalId = request.ApprovalId });
        approval.Consumed = true;
        slot.ExecutionId = id;
        db.Outbox.Add(new OutboxEvent { Id = Guid.NewGuid(), ExecutionId = id, EventType = "admission.accepted", Status = "pending" });
        db.Audit.Add(new AdmissionAudit { Id = Guid.NewGuid(), ExecutionId = id, Action = "admission.accepted" });
        await db.SaveChangesAsync(cancellationToken);
        await transaction.CommitAsync(cancellationToken);
        return new(AdmissionOutcome.Accepted, id);
    }
}
