namespace Synapsia.Application.Admission;

// OrganizationId must be supplied by an authorized caller, never trusted from an HTTP body.
public sealed record AdmissionRequest(string OrganizationId, string IdempotencyKey, string RevisionId, string ApprovalId);

public enum AdmissionOutcome { Accepted, Replay, Conflict, Denied }

public sealed record AdmissionResult(AdmissionOutcome Outcome, Guid? ExecutionId);

public interface IAdmissionService
{
    Task<AdmissionResult> AdmitAsync(AdmissionRequest request, CancellationToken cancellationToken = default);
}
