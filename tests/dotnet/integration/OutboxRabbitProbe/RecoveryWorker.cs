using System.Text.Json;
using Microsoft.EntityFrameworkCore;
using RabbitMQ.Client;
using Synapsia.Infrastructure.Admission;

static class RecoveryWorker
{
    public static async Task<int> Run(string queue, Guid eventId)
    {
        try
        {
            using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(60));
            var dbConnection = Environment.GetEnvironmentVariable("SYNAPSIA_PROBE_DATABASE") ?? throw new InvalidOperationException("Base absente");
            var broker = Environment.GetEnvironmentVariable("SYNAPSIA_PROBE_BROKER") ?? throw new InvalidOperationException("Broker absent");
            var options = new DbContextOptionsBuilder<AdmissionContext>().UseNpgsql(dbConnection).Options;
            var factory = new ConnectionFactory { Uri = new Uri(broker), AutomaticRecoveryEnabled = false };
            await using var connection = await factory.CreateConnectionAsync(timeout.Token);
            await using var channel = await connection.CreateChannelAsync(cancellationToken: timeout.Token);
            var delivery = await channel.BasicGetAsync(queue, autoAck: false, cancellationToken: timeout.Token);
            if (delivery is null || delivery.BasicProperties.MessageId != eventId.ToString()) throw new InvalidOperationException("Message attendu absent");
            using (var body = JsonDocument.Parse(delivery.Body))
                if (body.RootElement.GetProperty("eventId").GetGuid() != eventId) throw new InvalidOperationException("Contenu incorrect");
            await using var db = new AdmissionContext(options);
            await using (var transaction = await db.Database.BeginTransactionAsync(timeout.Token))
            {
                await db.Database.ExecuteSqlInterpolatedAsync($"INSERT INTO synapsia_admission_experiment.recovery_inbox(event_id) VALUES ({eventId})", timeout.Token);
                await db.Database.ExecuteSqlInterpolatedAsync($"INSERT INTO synapsia_admission_experiment.recovery_work(event_id, state, generation, owner) VALUES ({eventId}, 'claimed', 1, 'worker')", timeout.Token);
                await transaction.CommitAsync(timeout.Token);
            }
            await channel.BasicAckAsync(delivery.DeliveryTag, multiple: false, cancellationToken: timeout.Token);
            // A subsequent synchronous broker RPC confirms processing of the earlier ack on this channel.
            await channel.QueueDeclarePassiveAsync(queue, timeout.Token);
            Console.WriteLine("CLAIM_COMMITTED_ACK_PROCESSED");
            await Console.Out.FlushAsync();
            await Task.Delay(Timeout.Infinite, timeout.Token);
            return 1;
        }
        catch (Exception error)
        {
            Console.Error.WriteLine($"WORKER ÉCHEC : {error.GetType().Name} : {error.Message}");
            return 1;
        }
    }
}
