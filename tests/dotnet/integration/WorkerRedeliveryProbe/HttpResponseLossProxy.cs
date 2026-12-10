using System.Net;
using System.Net.Sockets;
using System.Text;

// Test-only, one loopback HTTP request. Never logs request headers or credentials.
sealed class HttpResponseLossProxy : IAsyncDisposable
{
    private readonly TcpListener listener = new(IPAddress.Loopback, 0);
    private readonly CancellationTokenSource stop = new();
    private readonly TaskCompletionSource intercepted = new(TaskCreationOptions.RunContinuationsAsynchronously);
    private readonly Task worker;
    public Task Intercepted => intercepted.Task;
    public int Port => ((IPEndPoint)listener.LocalEndpoint).Port;

    public HttpResponseLossProxy(int targetPort)
    {
        listener.Start();
        worker = Run(targetPort);
    }

    private async Task Run(int targetPort)
    {
        try
        {
            using var client = await listener.AcceptTcpClientAsync(stop.Token);
            using var server = new TcpClient();
            await server.ConnectAsync(IPAddress.Loopback, targetPort, stop.Token);
            using var clientStream = client.GetStream();
            using var serverStream = server.GetStream();
            var forward = clientStream.CopyToAsync(serverStream, stop.Token);
            try
            {
                using var headers = new MemoryStream();
                var buffer = new byte[1];
                var matched = 0;
                byte[] terminator = [13, 10, 13, 10];
                while (matched < terminator.Length)
                {
                    await serverStream.ReadExactlyAsync(buffer, stop.Token);
                    headers.WriteByte(buffer[0]);
                    if (headers.Length > 16384) throw new InvalidDataException("En-têtes HTTP trop longs");
                    matched = buffer[0] == terminator[matched] ? matched + 1 : buffer[0] == terminator[0] ? 1 : 0;
                }
                var status = Encoding.ASCII.GetString(headers.ToArray()).Split("\r\n", 2)[0];
                if (!status.StartsWith("HTTP/1.1 200 ", StringComparison.Ordinal))
                    throw new InvalidDataException("Réponse HTTP différente du succès attendu");
                intercepted.TrySetResult();
            }
            finally
            {
                stop.Cancel();
                client.Close();
                server.Close();
                try { await forward; } catch (Exception error) when (error is IOException or OperationCanceledException or ObjectDisposedException) { }
            }
        }
        catch (Exception error)
        {
            intercepted.TrySetException(error);
        }
    }

    public async ValueTask DisposeAsync()
    {
        stop.Cancel();
        listener.Stop();
        await worker;
        stop.Dispose();
    }
}
