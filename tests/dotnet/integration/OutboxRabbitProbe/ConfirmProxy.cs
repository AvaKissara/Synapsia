using System.Buffers.Binary;
using System.Net;
using System.Net.Sockets;

// Test-only AMQP 0-9-1 proxy: one publisher, no TLS, one intercepted basic.ack.
sealed class ConfirmProxy : IAsyncDisposable
{
    private readonly TcpListener listener = new(IPAddress.Loopback, 0);
    private readonly CancellationTokenSource stop = new();
    private readonly TaskCompletionSource intercepted = new(TaskCreationOptions.RunContinuationsAsynchronously);
    private readonly Task worker;
    public int Port => ((IPEndPoint)listener.LocalEndpoint).Port;
    public Task Intercepted => intercepted.Task;

    public ConfirmProxy(string host, int port)
    {
        listener.Start();
        worker = Run(host, port);
    }

    private async Task Run(string host, int port)
    {
        try
        {
            using var client = await listener.AcceptTcpClientAsync(stop.Token);
            using var server = new TcpClient();
            await server.ConnectAsync(host, port, stop.Token);
            using var clientStream = client.GetStream();
            using var serverStream = server.GetStream();
            var forward = clientStream.CopyToAsync(serverStream, stop.Token);
            try
            {
                var header = new byte[7];
                while (true)
                {
                    await serverStream.ReadExactlyAsync(header, stop.Token);
                    var size = BinaryPrimitives.ReadUInt32BigEndian(header.AsSpan(3, 4));
                    if (size > 16 * 1024 * 1024) throw new InvalidDataException("Trame AMQP trop grande");
                    var payload = new byte[checked((int)size + 1)];
                    await serverStream.ReadExactlyAsync(payload, stop.Token);
                    if (payload[^1] != 0xCE) throw new InvalidDataException("Fin de trame AMQP invalide");
                    if (header[0] == 1 && size >= 4 && payload[0] == 0 && payload[1] == 60 && payload[2] == 0 && payload[3] == 80)
                    {
                        intercepted.TrySetResult();
                        return;
                    }
                    await clientStream.WriteAsync(header, stop.Token);
                    await clientStream.WriteAsync(payload, stop.Token);
                }
            }
            finally
            {
                stop.Cancel();
                client.Close();
                server.Close();
                try { await forward; } catch (Exception e) when (e is IOException or OperationCanceledException or ObjectDisposedException) { }
            }
        }
        catch (Exception error) when (error is IOException or SocketException or OperationCanceledException or ObjectDisposedException)
        {
            intercepted.TrySetException(error);
        }
        catch (Exception error)
        {
            intercepted.TrySetException(error);
            throw;
        }
    }

    public async ValueTask DisposeAsync()
    {
        stop.Cancel();
        listener.Stop();
        try { await worker; } catch (Exception e) when (e is OperationCanceledException or SocketException or ObjectDisposedException) { }
        stop.Dispose();
    }
}
