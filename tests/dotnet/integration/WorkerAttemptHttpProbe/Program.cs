using System.Diagnostics;
using System.Net;
using System.Net.Http.Headers;
using System.Net.Http.Json;
using System.Text.Json;
using Microsoft.AspNetCore.Builder;
using Microsoft.AspNetCore.Hosting;
using Microsoft.AspNetCore.Hosting.Server;
using Microsoft.AspNetCore.Hosting.Server.Features;
using Microsoft.EntityFrameworkCore;
using Microsoft.Extensions.DependencyInjection;
using Npgsql;
using RabbitMQ.Client;
using Synapsia.Api;
using Synapsia.Application.Admission;
using Synapsia.Infrastructure.Admission;
using Testcontainers.PostgreSql;
using Testcontainers.RabbitMq;

if (args.Length != 2 || !File.Exists(args[0]) || !File.Exists(args[1]))
{
    Console.Error.WriteLine("Usage: WorkerAttemptHttpProbe <python> <worker.py>");
    return 2;
}
static void Check(bool condition, string message)
{
    if (!condition) throw new InvalidOperationException(message);
    Console.WriteLine("OK " + message);
}
static Process Worker(string python, string script, string queue, string broker, string url, string secret, Guid attempt, bool beforeAck)
{
    var worker = new Process { StartInfo = new ProcessStartInfo(python)
    {
        UseShellExecute = false, RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true
    } };
    worker.StartInfo.ArgumentList.Add(script);
    worker.StartInfo.ArgumentList.Add(queue);
    worker.StartInfo.Environment["SYNAPSIA_PROBE_BROKER"] = broker;
    worker.StartInfo.Environment["SYNAPSIA_PROBE_CLAIM_URL"] = url;
    worker.StartInfo.Environment["SYNAPSIA_PROBE_WORKER_SECRET"] = secret;
    worker.StartInfo.Environment["SYNAPSIA_PROBE_ATTEMPT_ID"] = attempt.ToString();
    worker.StartInfo.Environment["SYNAPSIA_PROBE_BARRIER"] = beforeAck ? "before_ack" : "";
    worker.StartInfo.Environment["SYNAPSIA_PROBE_DELIVERY_DETAILS"] = "1";
    return worker;
}
try
{
    using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(120));
    await using var postgres = new PostgreSqlBuilder("postgres:18.4").Build();
    await using var rabbit = new RabbitMqBuilder("rabbitmq:4.4.1").Build();
    await postgres.StartAsync(timeout.Token);
    await rabbit.StartAsync(timeout.Token);
    var direct = new NpgsqlConnectionStringBuilder(postgres.GetConnectionString()) { Pooling = false, Timeout = 10, CommandTimeout = 10 };
    var options = new DbContextOptionsBuilder<AdmissionContext>().UseNpgsql(direct.ConnectionString).Options;
    AdmissionContext Db() => new(options);
    await using (var setup = Db())
    {
        Check(await setup.Database.EnsureCreatedAsync(timeout.Token), "Schéma expérimental initialisé");
        setup.Slots.Add(new GlobalSlot { Id = 1 });
        setup.Approvals.Add(new Approval { OrganizationId = "org", Id = "approval", RevisionId = "revision" });
        await setup.SaveChangesAsync(timeout.Token);
    }
    Guid executionId, eventId;
    await using (var db = Db())
    {
        var admission = await new PostgresAdmissionService(db).AdmitAsync(new("org", "request", "revision", "approval"), timeout.Token);
        Check(admission.Outcome == AdmissionOutcome.Accepted && admission.ExecutionId.HasValue, "Admission synthétique persistée");
        executionId = admission.ExecutionId!.Value;
        eventId = await db.Outbox.AsNoTracking().Where(x => x.ExecutionId == executionId).Select(x => x.Id).SingleAsync(timeout.Token);
    }
    var attemptA = Guid.NewGuid();
    var attemptB = Guid.NewGuid();
    var attemptC = Guid.NewGuid();
    var secret = Convert.ToHexString(System.Security.Cryptography.RandomNumberGenerator.GetBytes(32));
    var builder = WebApplication.CreateSlimBuilder();
    builder.WebHost.UseUrls("http://127.0.0.1:0");
    builder.Services.AddDbContext<AdmissionContext>(db => db.UseNpgsql(direct.ConnectionString));
    await using var api = builder.Build();
    ExperimentalWorkerEndpoint.Map(api, secret);
    await api.StartAsync(timeout.Token);
    var address = api.Services.GetRequiredService<IServer>().Features.Get<IServerAddressesFeature>()!.Addresses.Single();
    var url = address + "/internal/experimental/v2/claims";
    using var http = new HttpClient { Timeout = TimeSpan.FromSeconds(10) };
    async Task<(HttpStatusCode status, string body)> Claim(string target, object payload)
    {
        using var request = new HttpRequestMessage(HttpMethod.Post, target) { Content = JsonContent.Create(payload) };
        request.Headers.Authorization = new AuthenticationHeaderValue("Bearer", secret);
        using var response = await http.SendAsync(request, timeout.Token);
        return (response.StatusCode, await response.Content.ReadAsStringAsync(timeout.Token));
    }
    var factory = new ConnectionFactory { Uri = new Uri(rabbit.GetConnectionString()), AutomaticRecoveryEnabled = false };
    await using var connection = await factory.CreateConnectionAsync(timeout.Token);
    await using var channel = await connection.CreateChannelAsync(new CreateChannelOptions(true, true), timeout.Token);
    var queue = "synapsia.attempt." + Guid.NewGuid().ToString("N");
    await channel.QueueDeclareAsync(queue, durable: true, exclusive: false, autoDelete: false, cancellationToken: timeout.Token);
    var body = JsonSerializer.SerializeToUtf8Bytes(new { eventId, executionId });
    await channel.BasicPublishAsync("", queue, true, new BasicProperties { MessageId = eventId.ToString(), Persistent = true }, body, timeout.Token);

    using (var first = Worker(args[0], args[1], queue, rabbit.GetConnectionString(), url, secret, attemptA, true))
    {
        if (!first.Start()) throw new InvalidOperationException("Démarrage du worker initial impossible");
        var stderr = first.StandardError.ReadToEndAsync(timeout.Token);
        try
        {
            var delivered = await first.StandardOutput.ReadLineAsync(timeout.Token);
            Check(delivered is not null && delivered.StartsWith("DELIVERY ", StringComparison.Ordinal), "Le premier worker reçoit la livraison");
            using (var payload = JsonDocument.Parse(delivered![9..]))
                Check(payload.RootElement.GetProperty("eventId").GetGuid() == eventId && payload.RootElement.GetProperty("executionId").GetGuid() == executionId, "Identités de la livraison vérifiées");
            Check(await first.StandardOutput.ReadLineAsync(timeout.Token) == "REDELIVERED false", "La première livraison n'est pas une redélivrance");
            Check(await first.StandardOutput.ReadLineAsync(timeout.Token) == "CLAIM_ACCEPTED", "La commande v2 est confirmée au premier worker");
            Check(await first.StandardOutput.ReadLineAsync(timeout.Token) == "CLAIM_STATUS created", "La tentative initiale crée la prise en charge");
            Check(await first.StandardOutput.ReadLineAsync(timeout.Token) == "READY_BEFORE_ACK", "Le premier worker attend avant acquittement");
            await using (var observer = Db())
                Check(await observer.WorkerClaims.CountAsync(x => x.EventId == eventId && x.ExecutionId == executionId && x.OwnerAttemptId == attemptA && x.State == "claimed" && x.Generation == 1, timeout.Token) == 1,
                    "L'identité de tentative est persistée indépendamment");
            await using var supervisionDb = Db();
            var supervised = new ExperimentalSupervisedRecovery(new ExperimentalWorkerRecovery(supervisionDb));
            var ticket = supervised.RegisterLiveOwner(eventId, executionId, 1, attemptA, first);
            Check(await supervised.TransferAfterObservedExitAsync(ticket, eventId, executionId, 1, attemptC, timeout.Token) == WorkerRecoveryResult.Rejected,
                "Le transfert est refusé tant que le premier worker est vivant");
            var same = await Claim(url, new { eventId, executionId, attemptId = attemptA });
            using (var result = JsonDocument.Parse(same.body))
                Check(same.status == HttpStatusCode.OK && result.RootElement.GetProperty("status").GetString() == "existing", "La répétition de la même tentative retrouve la prise en charge");
            Check((await Claim(url, new { eventId, executionId, attemptId = attemptB })).status == HttpStatusCode.Conflict, "Une tentative différente reçoit un conflit");
            Check((await Claim(url, new { eventId, executionId })).status == HttpStatusCode.BadRequest, "L'identité de tentative est obligatoire en v2");
            Check((await Claim(address + "/internal/experimental/v1/claims", new { eventId, executionId })).status == HttpStatusCode.Conflict, "La route v1 ne reconnaît pas une prise en charge liée à une tentative");
            first.Kill(entireProcessTree: true);
            await first.WaitForExitAsync(timeout.Token);
            Check(first.HasExited, "Fin du premier worker confirmée avant acquittement");
            Check(await supervised.TransferAfterObservedExitAsync(ticket, eventId, executionId, 1, attemptA, timeout.Token) == WorkerRecoveryResult.Rejected,
                "Le transfert vers l'ancienne tentative est refusé");
            Check(await supervised.TransferAfterObservedExitAsync(Guid.NewGuid(), eventId, executionId, 1, attemptC, timeout.Token) == WorkerRecoveryResult.Rejected,
                "Un ticket inconnu ne permet pas le transfert");
            Check(await supervised.TransferAfterObservedExitAsync(ticket, eventId, executionId, 1, attemptC, timeout.Token) == WorkerRecoveryResult.Recovered,
                "Le superviseur transfère le travail à une nouvelle tentative après fin observée");
            Check(await supervised.TransferAfterObservedExitAsync(ticket, eventId, executionId, 1, attemptC, timeout.Token) == WorkerRecoveryResult.AlreadyRecovering,
                "La répétition du même transfert ne crée pas de nouvelle génération");
            Check(await supervised.TransferAfterObservedExitAsync(ticket, eventId, executionId, 1, attemptB, timeout.Token) == WorkerRecoveryResult.Rejected,
                "Une répétition vers une autre tentative est refusée");
            Check((await Claim(url, new { eventId, executionId, attemptId = attemptA })).status == HttpStatusCode.Conflict,
                "L'ancienne tentative ne retrouve plus la prise en charge après transfert");
        }
        finally
        {
            if (!first.HasExited) { first.Kill(entireProcessTree: true); await first.WaitForExitAsync(); }
            var error = await stderr;
            if (!string.IsNullOrWhiteSpace(error)) Console.Error.WriteLine("Premier worker : " + error);
        }
    }
    while ((await channel.QueueDeclarePassiveAsync(queue, timeout.Token)).MessageCount == 0)
        await Task.Delay(50, timeout.Token);
    using (var second = Worker(args[0], args[1], queue, rabbit.GetConnectionString(), url, secret, attemptB, false))
    {
        if (!second.Start()) throw new InvalidOperationException("Démarrage du second worker impossible");
        var stderr = second.StandardError.ReadToEndAsync(timeout.Token);
        try
        {
            var delivered = await second.StandardOutput.ReadLineAsync(timeout.Token);
            Check(delivered is not null && delivered.StartsWith("DELIVERY ", StringComparison.Ordinal), "Le second worker reçoit une livraison");
            using (var payload = JsonDocument.Parse(delivered![9..]))
                Check(payload.RootElement.GetProperty("eventId").GetGuid() == eventId && payload.RootElement.GetProperty("executionId").GetGuid() == executionId, "Les identités de la redélivrance sont inchangées");
            Check(await second.StandardOutput.ReadLineAsync(timeout.Token) == "REDELIVERED true", "RabbitMQ signale la redélivrance");
            await second.WaitForExitAsync(timeout.Token);
            var remaining = await second.StandardOutput.ReadToEndAsync(timeout.Token);
            Check(second.ExitCode != 0 && !remaining.Contains("CLAIM_ACCEPTED", StringComparison.Ordinal) && !remaining.Contains("ACK_PROCESSED", StringComparison.Ordinal),
                "La tentative différente se termine sans confirmation ni acquittement");
            var error = await stderr;
            Check(error.Contains("WORKER ÉCHEC : HTTPError", StringComparison.Ordinal), "La commande HTTP refusée est observée par le second worker");
        }
        finally
        {
            if (!second.HasExited) { second.Kill(entireProcessTree: true); await second.WaitForExitAsync(); }
            await stderr;
        }
    }
    while ((await channel.QueueDeclarePassiveAsync(queue, timeout.Token)).MessageCount == 0)
        await Task.Delay(50, timeout.Token);
    using (var third = Worker(args[0], args[1], queue, rabbit.GetConnectionString(), url, secret, attemptC, false))
    {
        if (!third.Start()) throw new InvalidOperationException("Démarrage du worker de reprise impossible");
        var stderr = third.StandardError.ReadToEndAsync(timeout.Token);
        try
        {
            var delivered = await third.StandardOutput.ReadLineAsync(timeout.Token);
            Check(delivered is not null && delivered.StartsWith("DELIVERY ", StringComparison.Ordinal), "Le worker de reprise reçoit la livraison");
            using (var payload = JsonDocument.Parse(delivered![9..]))
                Check(payload.RootElement.GetProperty("eventId").GetGuid() == eventId && payload.RootElement.GetProperty("executionId").GetGuid() == executionId,
                    "Les identités de la livraison de reprise sont inchangées");
            Check(await third.StandardOutput.ReadLineAsync(timeout.Token) == "REDELIVERED true", "Le message refusé est redélivré au worker de reprise");
            Check(await third.StandardOutput.ReadLineAsync(timeout.Token) == "CLAIM_ACCEPTED", "La nouvelle tentative reçoit une confirmation de prise en charge");
            Check(await third.StandardOutput.ReadLineAsync(timeout.Token) == "CLAIM_STATUS existing", "La nouvelle tentative retrouve le travail transféré");
            Check(await third.StandardOutput.ReadLineAsync(timeout.Token) == "ACK_PROCESSED", "Le worker de reprise acquitte le message");
        }
        finally
        {
            if (!third.HasExited) { third.Kill(entireProcessTree: true); await third.WaitForExitAsync(); }
            var error = await stderr;
            if (!string.IsNullOrWhiteSpace(error)) Console.Error.WriteLine("Worker de reprise : " + error);
        }
    }
    await using (var observer = Db())
        Check(await observer.WorkerInbox.CountAsync(x => x.EventId == eventId && x.ExecutionId == executionId, timeout.Token) == 1
              && await observer.WorkerClaims.CountAsync(x => x.EventId == eventId && x.ExecutionId == executionId && x.OwnerAttemptId == attemptC && x.PriorOwnerAttemptId == attemptA && x.State == "recovering" && x.Generation == 2, timeout.Token) == 1
              && await observer.WorkerClaims.CountAsync(x => x.EventId == eventId, timeout.Token) == 1,
            "Une seule prise en charge transférée à la nouvelle tentative est persistée");
    await channel.QueueDeclarePassiveAsync(queue, timeout.Token);
    Check(await channel.BasicGetAsync(queue, autoAck: false, cancellationToken: timeout.Token) is null, "Aucune nouvelle livraison après l'acquittement du worker de reprise");
    await api.StopAsync(timeout.Token);
    Console.WriteLine("Transfert supervisé expérimental ; identité du processus, reprise produit et autorité cible non qualifiées.");
    return 0;
}
catch (Exception error)
{
    Console.Error.WriteLine($"ÉCHEC / NON CONCLUANT : {error.GetType().Name} : {error.Message}");
    return 1;
}
