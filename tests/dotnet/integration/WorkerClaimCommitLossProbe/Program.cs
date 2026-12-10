using System.Data.Common;
using System.Diagnostics;
using System.Net.Http.Headers;
using System.Net.Http.Json;
using System.Text.Json;
using Microsoft.AspNetCore.Builder;
using Microsoft.AspNetCore.Hosting;
using Microsoft.AspNetCore.Hosting.Server;
using Microsoft.AspNetCore.Hosting.Server.Features;
using Microsoft.EntityFrameworkCore;
using Microsoft.EntityFrameworkCore.Diagnostics;
using Microsoft.Extensions.DependencyInjection;
using Npgsql;
using Synapsia.Api;
using Synapsia.Application.Admission;
using Synapsia.Infrastructure.Admission;
using Testcontainers.PostgreSql;

if (args.Length != 1 || !File.Exists(args[0]))
{
    Console.Error.WriteLine("Usage: WorkerClaimCommitLossProbe <chemin-vers-spike02_proxy_control.py>");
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
    await postgres.StartAsync(timeout.Token);
    var direct = new NpgsqlConnectionStringBuilder(postgres.GetConnectionString()) { Pooling = false, Timeout = 10, CommandTimeout = 10 };
    var options = new DbContextOptionsBuilder<AdmissionContext>().UseNpgsql(direct.ConnectionString).Options;
    AdmissionContext Db() => new(options);
    await using (var setup = Db())
    {
        Check(await setup.Database.EnsureCreatedAsync(timeout.Token), "Schéma expérimental initialisé");
        setup.Slots.Add(new GlobalSlot { Id = 1 });
        setup.Approvals.AddRange(
            new Approval { OrganizationId = "org", Id = "approval-before", RevisionId = "revision-before" },
            new Approval { OrganizationId = "org", Id = "approval-after", RevisionId = "revision-after" });
        await setup.SaveChangesAsync(timeout.Token);
    }
    var secret = Convert.ToHexString(System.Security.Cryptography.RandomNumberGenerator.GetBytes(32));
    using var http = new HttpClient { Timeout = TimeSpan.FromSeconds(30) };

    foreach (var afterCommit in new[] { false, true })
    {
        var suffix = afterCommit ? "after" : "before";
        Console.WriteLine(afterCommit ? "CAS — Réponse COMMIT PostgreSQL interceptée" : "CAS — Coupure PostgreSQL avant COMMIT");
        if (afterCommit)
        {
            await using var reset = Db();
            (await reset.Slots.SingleAsync(timeout.Token)).ExecutionId = null; // Only the disposable test DB.
            await reset.SaveChangesAsync(timeout.Token);
        }
        AdmissionResult admission;
        await using (var db = Db()) admission = await new PostgresAdmissionService(db).AdmitAsync(new("org", "request-" + suffix, "revision-" + suffix, "approval-" + suffix), timeout.Token);
        Check(admission.Outcome == AdmissionOutcome.Accepted && admission.ExecutionId is not null, "Admission synthétique persistée");
        OutboxEvent entry;
        await using (var db = Db()) entry = await db.Outbox.AsNoTracking().SingleAsync(x => x.ExecutionId == admission.ExecutionId, timeout.Token);

        using var proxy = new Process { StartInfo = new ProcessStartInfo("python3")
        {
            UseShellExecute = false, RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true
        } };
        proxy.StartInfo.ArgumentList.Add(args[0]);
        proxy.StartInfo.ArgumentList.Add("--host"); proxy.StartInfo.ArgumentList.Add(direct.Host ?? throw new InvalidOperationException("Hôte PostgreSQL absent"));
        proxy.StartInfo.ArgumentList.Add("--port"); proxy.StartInfo.ArgumentList.Add(direct.Port.ToString());
        if (!proxy.Start()) throw new InvalidOperationException("Démarrage du proxy impossible");
        var stderr = proxy.StandardError.ReadToEndAsync(timeout.Token);
        try
        {
            var ready = await proxy.StandardOutput.ReadLineAsync(timeout.Token);
            if (ready is null || !ready.StartsWith("READY ", StringComparison.Ordinal) || !int.TryParse(ready[6..], out var proxyPort))
                throw new InvalidOperationException("Proxy non prêt : " + ready);
            async Task<string?> Command(string command)
            {
                await proxy.StandardInput.WriteLineAsync(command.AsMemory(), timeout.Token);
                await proxy.StandardInput.FlushAsync(timeout.Token);
                return await proxy.StandardOutput.ReadLineAsync(timeout.Token);
            }
            var reached = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
            var release = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
            var proxied = new NpgsqlConnectionStringBuilder(direct.ConnectionString) { Host = "127.0.0.1", Port = proxyPort, SslMode = SslMode.Disable, Pooling = false };
            var builder = WebApplication.CreateSlimBuilder();
            builder.WebHost.UseUrls("http://127.0.0.1:0");
            builder.Services.AddDbContext<AdmissionContext>(db => db.UseNpgsql(proxied.ConnectionString).AddInterceptors(new ClaimCommitBarrier(reached, release)));
            await using var api = builder.Build();
            ExperimentalWorkerEndpoint.Map(api, secret);
            await api.StartAsync(timeout.Token);
            var url = api.Services.GetRequiredService<IServer>().Features.Get<IServerAddressesFeature>()!.Addresses.Single() + "/internal/experimental/v1/claims";
            using var request = new HttpRequestMessage(HttpMethod.Post, url) { Content = JsonContent.Create(new { eventId = entry.Id, executionId = entry.ExecutionId }) };
            request.Headers.Authorization = new AuthenticationHeaderValue("Bearer", secret);
            var pending = http.SendAsync(request, timeout.Token);
            await reached.Task.WaitAsync(timeout.Token);
            await using (var observer = Db())
                Check(await observer.WorkerInbox.CountAsync(x => x.EventId == entry.Id, timeout.Token) == 0
                      && await observer.WorkerClaims.CountAsync(x => x.EventId == entry.Id, timeout.Token) == 0,
                    "Prise en charge préparée mais invisible avant commit");
            Check(await Command(afterCommit ? "ARM" : "CLOSE") == (afterCommit ? "ARMED" : "CLOSED"), "Coupure préparée à la frontière de commit");
            release.TrySetResult();
            using (var response = await pending.WaitAsync(timeout.Token))
                Check(!response.IsSuccessStatusCode, "La commande HTTP ne reçoit pas de confirmation de prise en charge");
            if (afterCommit)
                Check(await Command("WAIT") == "COMMIT_RESPONSE_INTERCEPTED", "Réponse COMMIT PostgreSQL interceptée");
            else Console.WriteLine("OK Canal fermé avant l'envoi du commit");
            await api.StopAsync(timeout.Token);

            await using (var observer = Db())
            {
                var inbox = await observer.WorkerInbox.CountAsync(x => x.EventId == entry.Id, timeout.Token);
                var work = await observer.WorkerClaims.CountAsync(x => x.EventId == entry.Id, timeout.Token);
                Check(inbox == (afterCommit ? 1 : 0) && work == inbox, "État durable relu sur une connexion indépendante");
            }

            var retryBuilder = WebApplication.CreateSlimBuilder();
            retryBuilder.WebHost.UseUrls("http://127.0.0.1:0");
            retryBuilder.Services.AddDbContext<AdmissionContext>(db => db.UseNpgsql(direct.ConnectionString));
            await using var retryApi = retryBuilder.Build();
            ExperimentalWorkerEndpoint.Map(retryApi, secret);
            await retryApi.StartAsync(timeout.Token);
            var retryUrl = retryApi.Services.GetRequiredService<IServer>().Features.Get<IServerAddressesFeature>()!.Addresses.Single() + "/internal/experimental/v1/claims";
            using var retry = new HttpRequestMessage(HttpMethod.Post, retryUrl) { Content = JsonContent.Create(new { eventId = entry.Id, executionId = entry.ExecutionId }) };
            retry.Headers.Authorization = new AuthenticationHeaderValue("Bearer", secret);
            using var retryResponse = await http.SendAsync(retry, timeout.Token);
            using var result = JsonDocument.Parse(await retryResponse.Content.ReadAsStringAsync(timeout.Token));
            Check(retryResponse.IsSuccessStatusCode && result.RootElement.GetProperty("status").GetString() == (afterCommit ? "existing" : "created"),
                "La répétition retrouve ou crée la prise en charge selon le commit durable");
            await retryApi.StopAsync(timeout.Token);
            await using (var observer = Db())
                Check(await observer.WorkerInbox.CountAsync(x => x.EventId == entry.Id && x.ExecutionId == entry.ExecutionId, timeout.Token) == 1
                      && await observer.WorkerClaims.CountAsync(x => x.EventId == entry.Id && x.ExecutionId == entry.ExecutionId, timeout.Token) == 1,
                    "Une seule entrée inbox et une seule prise en charge persistées");
        }
        finally
        {
            if (!proxy.HasExited) { proxy.Kill(entireProcessTree: true); await proxy.WaitForExitAsync(); }
            var error = await stderr;
            if (!string.IsNullOrWhiteSpace(error)) Console.Error.WriteLine("Proxy : " + error);
        }
    }
    Console.WriteLine("Commit de prise en charge expérimental ; redélivrance broker et protocole complet non qualifiés.");
    return 0;
}
catch (Exception error)
{
    Console.Error.WriteLine($"ÉCHEC / NON CONCLUANT : {error.GetType().Name} : {error.Message}");
    return 1;
}

sealed class ClaimCommitBarrier(TaskCompletionSource reached, TaskCompletionSource release) : DbTransactionInterceptor
{
    public override async ValueTask<InterceptionResult> TransactionCommittingAsync(
        DbTransaction transaction, TransactionEventData eventData, InterceptionResult result, CancellationToken cancellationToken = default)
    {
        reached.TrySetResult();
        await release.Task.WaitAsync(cancellationToken);
        return result;
    }
}
