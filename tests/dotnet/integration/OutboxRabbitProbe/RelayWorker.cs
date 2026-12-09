using System.Text.Json;
using RabbitMQ.Client;
using RabbitMQ.Client.Exceptions;

// Test-only publisher: the parent creates and verifies the reservation.
static class RelayWorker
{
    public static async Task<int> Run(string queue, Guid eventId)
    {
        try
        {
            using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(60));
            var broker = new Uri(Environment.GetEnvironmentVariable("SYNAPSIA_PROBE_BROKER") ?? throw new InvalidOperationException("Broker absent"));
            await using var proxy = new ConfirmProxy(broker.Host, broker.Port);
            var proxied = new UriBuilder(broker) { Host = "127.0.0.1", Port = proxy.Port }.Uri;
            var factory = new ConnectionFactory { Uri = proxied, AutomaticRecoveryEnabled = false };
            await using var connection = await factory.CreateConnectionAsync(timeout.Token);
            var options = new CreateChannelOptions(publisherConfirmationsEnabled: true, publisherConfirmationTrackingEnabled: true);
            await using var channel = await connection.CreateChannelAsync(options, timeout.Token);
            var body = JsonSerializer.SerializeToUtf8Bytes(new { eventId });
            var failed = false;
            try
            {
                await channel.BasicPublishAsync("", queue, true,
                    new BasicProperties { MessageId = eventId.ToString(), Persistent = true }, body, timeout.Token);
            }
            catch (Exception error) when (!timeout.IsCancellationRequested && error is RabbitMQClientException or IOException or OperationCanceledException)
            { failed = true; }
            if (!failed) throw new InvalidOperationException("Confirmation reçue de manière inattendue");
            await proxy.Intercepted.WaitAsync(timeout.Token);
            Console.WriteLine("RELAY_CONFIRM_INTERCEPTED");
            await Console.Out.FlushAsync();
            await Task.Delay(Timeout.Infinite, timeout.Token);
            return 1;
        }
        catch (Exception error)
        {
            Console.Error.WriteLine($"RELAY ÉCHEC : {error.GetType().Name} : {error.Message}");
            return 1;
        }
    }
}
