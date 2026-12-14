using System.Net;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using Synapsia.Infrastructure.Admission;

namespace Synapsia.Api;

// Local test only. Authentication grants this command alone, never target-write authority.
public static class ExperimentalWorkerEndpoint
{
    public static void Map(WebApplication app, string secret)
    {
        var expectedHash = SHA256.HashData(Encoding.UTF8.GetBytes(secret));
        MapVersion(app, expectedHash, false);
        MapVersion(app, expectedHash, true);
    }

    private static void MapVersion(WebApplication app, byte[] expectedHash, bool requireAttempt)
    {
        app.MapPost(requireAttempt ? "/internal/experimental/v2/claims" : "/internal/experimental/v1/claims", async (HttpContext http, AdmissionContext db) =>
        {
            if (http.Connection.RemoteIpAddress is not IPAddress address || !IPAddress.IsLoopback(address))
                return Results.StatusCode(StatusCodes.Status403Forbidden);
            var authorization = http.Request.Headers.Authorization;
            if (authorization.Count != 1 || authorization[0] is not string value || !value.StartsWith("Bearer ", StringComparison.Ordinal))
                return Results.Unauthorized();
            var actualHash = SHA256.HashData(Encoding.UTF8.GetBytes(value[7..]));
            if (!CryptographicOperations.FixedTimeEquals(expectedHash, actualHash)) return Results.Unauthorized();

            // Read at most 4097 bytes even for chunked bodies; no raw request is logged.
            var buffer = new byte[4097];
            var length = 0;
            while (length < buffer.Length)
            {
                var count = await http.Request.Body.ReadAsync(buffer.AsMemory(length), http.RequestAborted);
                if (count == 0) break;
                length += count;
            }
            if (length == buffer.Length) return Results.StatusCode(StatusCodes.Status413PayloadTooLarge);
            try
            {
                using var document = JsonDocument.Parse(buffer.AsMemory(0, length));
                if (document.RootElement.ValueKind != JsonValueKind.Object) return Results.BadRequest();
                var seen = new HashSet<string>(StringComparer.Ordinal);
                Guid eventId = Guid.Empty, executionId = Guid.Empty, attemptId = Guid.Empty;
                foreach (var property in document.RootElement.EnumerateObject())
                {
                    if (!seen.Add(property.Name) || property.Value.ValueKind != JsonValueKind.String) return Results.BadRequest();
                    if (property.Name == "eventId" && property.Value.TryGetGuid(out var e)) eventId = e;
                    else if (property.Name == "executionId" && property.Value.TryGetGuid(out var x)) executionId = x;
                    else if (requireAttempt && property.Name == "attemptId" && property.Value.TryGetGuid(out var a)) attemptId = a;
                    else return Results.BadRequest();
                }
                if (seen.Count != (requireAttempt ? 3 : 2) || eventId == Guid.Empty || executionId == Guid.Empty || (requireAttempt && attemptId == Guid.Empty)) return Results.BadRequest();
                var service = new WorkerClaimService(db);
                var result = requireAttempt
                    ? await service.ClaimForAttemptAsync(eventId, executionId, attemptId, http.RequestAborted)
                    : await service.ClaimAsync(eventId, executionId, http.RequestAborted);
                return result switch
                {
                    WorkerClaimResult.Created => Results.Ok(new { status = "created" }),
                    WorkerClaimResult.Existing => Results.Ok(new { status = "existing" }),
                    _ => Results.Conflict()
                };
            }
            catch (JsonException) { return Results.BadRequest(); }
        });
    }
}
