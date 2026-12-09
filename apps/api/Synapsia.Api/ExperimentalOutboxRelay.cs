using System.Text.Json;
using Microsoft.EntityFrameworkCore;
using RabbitMQ.Client;
using Synapsia.Infrastructure.Admission;

namespace Synapsia.Api;

public sealed record ExperimentalRelaySettings(string Broker, string Queue);

// Experimental only: no automatic reclamation, topology management, or product recovery.
public sealed class ExperimentalOutboxRelay(
    IServiceScopeFactory scopes, ExperimentalRelaySettings settings, ILogger<ExperimentalOutboxRelay> logger) : BackgroundService
{
    private readonly string owner = "relay-" + Guid.NewGuid().ToString("N");

    protected override async Task ExecuteAsync(CancellationToken stoppingToken)
    {
        while (!stoppingToken.IsCancellationRequested)
        {
            try
            {
                Guid? eventId;
                await using (var scope = scopes.CreateAsyncScope())
                {
                    var db = scope.ServiceProvider.GetRequiredService<AdmissionContext>();
                    eventId = await db.Outbox.AsNoTracking().Where(x => x.Status == "pending" && x.EventType == "admission.accepted")
                        .OrderBy(x => x.Id).Select(x => (Guid?)x.Id).FirstOrDefaultAsync(stoppingToken);
                }
                if (eventId is null)
                {
                    await Task.Delay(TimeSpan.FromSeconds(1), stoppingToken);
                    continue;
                }
                OutboxReservation? reservation;
                await using (var scope = scopes.CreateAsyncScope())
                    reservation = await new OutboxReservations(scope.ServiceProvider.GetRequiredService<AdmissionContext>())
                        .TryReserveAsync(eventId.Value, owner, stoppingToken);
                if (reservation is null) continue;

                // A failed or uncertain publication leaves the reservation in flight for explicit recovery.
                var factory = new ConnectionFactory { Uri = new Uri(settings.Broker), AutomaticRecoveryEnabled = false };
                await using var connection = await factory.CreateConnectionAsync(stoppingToken);
                await using var channel = await connection.CreateChannelAsync(new CreateChannelOptions(true, true), stoppingToken);
                var body = JsonSerializer.SerializeToUtf8Bytes(new { eventId = reservation.EventId, executionId = reservation.ExecutionId });
                await channel.BasicPublishAsync("", settings.Queue, true,
                    new BasicProperties { MessageId = reservation.EventId.ToString(), Persistent = true, ContentType = "application/json" },
                    body, stoppingToken);
                await using (var scope = scopes.CreateAsyncScope())
                {
                    var confirmed = await new OutboxReservations(scope.ServiceProvider.GetRequiredService<AdmissionContext>())
                        .MarkConfirmedAsync(reservation, stoppingToken);
                    if (!confirmed) logger.LogWarning("Experimental relay confirmation rejected for event {EventId}", reservation.EventId);
                }
            }
            catch (OperationCanceledException) when (stoppingToken.IsCancellationRequested) { break; }
            catch (Exception error)
            {
                // Avoid writing connection strings or other sensitive exception details to logs.
                logger.LogWarning("Experimental relay iteration failed: {ErrorType}", error.GetType().Name);
                try { await Task.Delay(TimeSpan.FromSeconds(1), stoppingToken); }
                catch (OperationCanceledException) when (stoppingToken.IsCancellationRequested) { break; }
            }
        }
    }
}
