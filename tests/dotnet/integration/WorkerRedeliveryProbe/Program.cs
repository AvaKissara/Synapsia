using System.Diagnostics;
using System.Net.Http.Headers;
using System.Net.Http.Json;
using System.Text.Json;
using Microsoft.AspNetCore.Builder;
using Microsoft.AspNetCore.Hosting;
using Microsoft.AspNetCore.Hosting.Server;
using Microsoft.AspNetCore.Hosting.Server.Features;
using Microsoft.EntityFrameworkCore;
using Microsoft.Extensions.DependencyInjection;
using RabbitMQ.Client;
using Synapsia.Api;
using Synapsia.Application.Admission;
using Synapsia.Infrastructure.Admission;
using Testcontainers.PostgreSql;
using Testcontainers.RabbitMq;

if (args.Length != 2 || !File.Exists(args[0]) || !File.Exists(args[1]))
{
    Console.Error.WriteLine("Usage: WorkerRedeliveryProbe <python> <worker.py>");
    return 2;
}
static void Check(bool condition, string message)
{
    if (!condition) throw new InvalidOperationException(message);
    Console.WriteLine("OK " + message);
}

try
{
    using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(120));
    await using var postgres = new PostgreSqlBuilder().WithImage("postgres:18.4").Build();
    await using var rabbit = new RabbitMqBuilder().WithImage("rabbitmq:4.4.1").Build();
    await postgres.StartAsync(timeout.Token);
    await rabbit.StartAsync(timeout.Token);
    var options = new DbContextOptionsBuilder<AdmissionContext>().UseNpgsql(postgres.GetConnectionString()).Options;
    AdmissionContext Db() => new(options);
    await using (var setup = Db())
    {
        Check(await setup.Database.EnsureCreatedAsync(timeout.Token), "Schéma expérimental initialisé");
        setup.Slots.Add(new GlobalSlot { Id = 1 });
        setup.Approvals.AddRange(
            new Approval { OrganizationId = "org", Id = "approval-before", RevisionId = "revision-before" },
            new Approval { OrganizationId = "org", Id = "approval-after", RevisionId = "revision-after" },
            new Approval { OrganizationId = "org", Id = "approval-response", RevisionId = "revision-response" });
        await setup.SaveChangesAsync(timeout.Token);
    }
    var secret = Convert.ToHexString(System.Security.Cryptography.RandomNumberGenerator.GetBytes(32));
    var builder = WebApplication.CreateSlimBuilder();
    builder.WebHost.UseUrls("http://127.0.0.1:0");
    builder.Services.AddDbContext<AdmissionContext>(db => db.UseNpgsql(postgres.GetConnectionString()));
    await using var api = builder.Build();
    ExperimentalWorkerEndpoint.Map(api, secret);
    await api.StartAsync(timeout.Token);
    var claimUrl = api.Services.GetRequiredService<IServer>().Features.Get<IServerAddressesFeature>()!.Addresses.Single() + "/internal/experimental/v1/claims";
    using var http = new HttpClient { Timeout = TimeSpan.FromSeconds(10) };
    var factory = new ConnectionFactory { Uri = new Uri(rabbit.GetConnectionString()), AutomaticRecoveryEnabled = false };
    await using var connection = await factory.CreateConnectionAsync(timeout.Token);
    await using var channel = await connection.CreateChannelAsync(new CreateChannelOptions(true, true), timeout.Token);
    var queue = "synapsia.redelivery." + Guid.NewGuid().ToString("N");
    await channel.QueueDeclareAsync(queue, durable: true, exclusive: false, autoDelete: false, cancellationToken: timeout.Token);

    foreach (var mode in new[] { "before", "after", "response" })
    {
        var afterClaim = mode != "before";
        var responseLost = mode == "response";
        var suffix = mode;
        Console.WriteLine(responseLost ? "CAS — Réponse HTTP perdue après commit" : afterClaim ? "CAS — Commit confirmé, interruption avant acquittement" : "CAS — Interruption avant commande de prise en charge");
        if (mode != "before")
        {
            await using var reset = Db();
            var slot = await reset.Slots.SingleAsync(timeout.Token);
            slot.ExecutionId = null; // Only the isolated synthetic test database is reset.
            await reset.SaveChangesAsync(timeout.Token);
        }
        AdmissionResult admission;
        await using (var db = Db()) admission = await new PostgresAdmissionService(db).AdmitAsync(new("org", "request-" + suffix, "revision-" + suffix, "approval-" + suffix), timeout.Token);
        Check(admission.Outcome == AdmissionOutcome.Accepted && admission.ExecutionId is not null, "Admission synthétique persistée");
        OutboxEvent entry;
        await using (var db = Db()) entry = await db.Outbox.AsNoTracking().SingleAsync(x => x.ExecutionId == admission.ExecutionId, timeout.Token);
        var body = JsonSerializer.SerializeToUtf8Bytes(new { eventId = entry.Id, executionId = entry.ExecutionId });
        await channel.BasicPublishAsync("", queue, true, new BasicProperties { MessageId = entry.Id.ToString(), Persistent = true }, body, timeout.Token);
        await using var proxy = responseLost ? new HttpResponseLossProxy(new Uri(claimUrl).Port) : null;
        using (var worker = new Process { StartInfo = new ProcessStartInfo(args[0])
        {
            UseShellExecute = false, RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true
        } })
        {
            worker.StartInfo.ArgumentList.Add(args[1]);
            worker.StartInfo.ArgumentList.Add(queue);
            worker.StartInfo.Environment["SYNAPSIA_PROBE_BROKER"] = rabbit.GetConnectionString();
            worker.StartInfo.Environment["SYNAPSIA_PROBE_CLAIM_URL"] = responseLost
                ? new UriBuilder(claimUrl) { Port = proxy!.Port }.Uri.ToString() : claimUrl;
            worker.StartInfo.Environment["SYNAPSIA_PROBE_WORKER_SECRET"] = secret;
            worker.StartInfo.Environment["SYNAPSIA_PROBE_BARRIER"] = responseLost ? "" : afterClaim ? "before_ack" : "before_claim";
            if (!worker.Start()) throw new InvalidOperationException("Démarrage du worker impossible");
            var stderr = worker.StandardError.ReadToEndAsync(timeout.Token);
            try
            {
                var line = await worker.StandardOutput.ReadLineAsync(timeout.Token);
                if (line is null || !line.StartsWith("DELIVERY ", StringComparison.Ordinal)) throw new InvalidOperationException("Livraison Python absente");
                using (var delivery = JsonDocument.Parse(line[9..]))
                    Check(delivery.RootElement.GetProperty("eventId").GetGuid() == entry.Id && delivery.RootElement.GetProperty("executionId").GetGuid() == entry.ExecutionId,
                        "Identités de la livraison vérifiées");
                if (responseLost)
                {
                    await proxy!.Intercepted.WaitAsync(timeout.Token);
                    Check(true, "Réponse HTTP 200 interceptée avant réception par le worker");
                    await worker.WaitForExitAsync(timeout.Token);
                    Check(worker.ExitCode != 0, "Worker terminé sans confirmation ni acquittement");
                    var remaining = await worker.StandardOutput.ReadToEndAsync(timeout.Token);
                    Check(!remaining.Contains("CLAIM_ACCEPTED", StringComparison.Ordinal) && !remaining.Contains("ACK_PROCESSED", StringComparison.Ordinal), "Aucune confirmation ou acquittement signalé");
                }
                else
                {
                    if (afterClaim) Check(await worker.StandardOutput.ReadLineAsync(timeout.Token) == "CLAIM_ACCEPTED", "Commande HTTP confirmée au worker");
                    Check(await worker.StandardOutput.ReadLineAsync(timeout.Token) == (afterClaim ? "READY_BEFORE_ACK" : "READY_BEFORE_CLAIM"), "Barrière du worker atteinte");
                }
                await using (var observer = Db())
                {
                    var inbox = await observer.WorkerInbox.CountAsync(x => x.EventId == entry.Id, timeout.Token);
                    var work = await observer.WorkerClaims.CountAsync(x => x.EventId == entry.Id, timeout.Token);
                    Check(inbox == (afterClaim ? 1 : 0) && work == inbox, "État durable conforme à la frontière observée");
                }
                if (!worker.HasExited) { worker.Kill(entireProcessTree: true); await worker.WaitForExitAsync(timeout.Token); }
                Check(worker.HasExited, "Fin du worker confirmée avant acquittement");
            }
            finally
            {
                if (!worker.HasExited) { worker.Kill(entireProcessTree: true); await worker.WaitForExitAsync(); }
                var error = await stderr;
                if (!string.IsNullOrWhiteSpace(error)) Console.Error.WriteLine("Worker : " + error);
            }
        }
        BasicGetResult? redelivery = null;
        while (redelivery is null)
        {
            timeout.Token.ThrowIfCancellationRequested();
            redelivery = await channel.BasicGetAsync(queue, autoAck: false, cancellationToken: timeout.Token);
            if (redelivery is null) await Task.Delay(50, timeout.Token);
        }
        Check(redelivery.Redelivered && redelivery.BasicProperties.MessageId == entry.Id.ToString(), "Message non acquitté redélivré avec le même identifiant");
        using (var payload = JsonDocument.Parse(redelivery.Body))
            Check(payload.RootElement.GetProperty("eventId").GetGuid() == entry.Id && payload.RootElement.GetProperty("executionId").GetGuid() == entry.ExecutionId,
                "Contenu de la redélivrance conforme");
        using (var claim = new HttpRequestMessage(HttpMethod.Post, claimUrl) { Content = JsonContent.Create(new { eventId = entry.Id, executionId = entry.ExecutionId }) })
        {
            claim.Headers.Authorization = new AuthenticationHeaderValue("Bearer", secret);
            using var response = await http.SendAsync(claim, timeout.Token);
            using var result = JsonDocument.Parse(await response.Content.ReadAsStringAsync(timeout.Token));
            Check(response.IsSuccessStatusCode && result.RootElement.GetProperty("status").GetString() == (afterClaim ? "existing" : "created"),
                "Redélivrance crée ou retrouve la prise en charge selon le commit précédent");
        }
        await channel.BasicAckAsync(redelivery.DeliveryTag, multiple: false, cancellationToken: timeout.Token);
        await channel.QueueDeclarePassiveAsync(queue, timeout.Token);
        await using (var observer = Db())
            Check(await observer.WorkerInbox.CountAsync(x => x.EventId == entry.Id, timeout.Token) == 1
                  && await observer.WorkerClaims.CountAsync(x => x.EventId == entry.Id, timeout.Token) == 1,
                "Une seule entrée inbox et une seule prise en charge persistées");
        Check(await channel.BasicGetAsync(queue, autoAck: false, cancellationToken: timeout.Token) is null, "Aucune livraison supplémentaire");
    }
    await api.StopAsync(timeout.Token);
    Console.WriteLine("Redélivrance expérimentale ; coupure pendant le commit et protocole complet non qualifiés.");
    return 0;
}
catch (Exception error)
{
    Console.Error.WriteLine($"ÉCHEC / NON CONCLUANT : {error.GetType().Name} : {error.Message}");
    return 1;
}
