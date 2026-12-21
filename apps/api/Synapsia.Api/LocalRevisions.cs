using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Diagnostics;
using Npgsql;

namespace Synapsia.Api;

// Local immutable configuration snapshots, not approved migration plans.
public static class LocalRevisions
{
    private static readonly JsonSerializerOptions JsonOptions = new(JsonSerializerDefaults.Web);
    private sealed record SourceInfo(Guid Id, string Sha256, long SizeBytes, string Delimiter, JsonElement Inspection);
    private sealed record CreateRequest(Guid SourceId, string SourceSha256, string Schema, string Table, string[] Columns, int RejectThreshold, string[]? Conversions = null, string[]? Transforms = null, KeySelection? Key = null);
    public sealed record RevisionSource(Guid Id, string Sha256, string Delimiter, int RecordCount);
    public sealed record RevisionTarget(string Schema, string Table, string ConnectionIdentity);
    public sealed record KeySelection(string Name, string Kind, string[] Columns);
    public sealed record RevisionConfiguration(string[] Columns, int RejectThreshold, string[]? Conversions = null, string[]? Transforms = null, KeySelection? Key = null);
    public sealed record RuntimeIdentity(string Implementation, string Python, string Unicode);
    public sealed record EngineIdentity(string ValueCheck, string CsvInspect, string CsvCandidate, string NumericCandidate);
    public sealed record Revision(Guid Id, int Version, DateTimeOffset CreatedAtUtc, string Status, RevisionSource Source, RevisionTarget Target, RevisionConfiguration Configuration, RuntimeIdentity? Runtime = null, EngineIdentity? Engine = null);

    public static void Map(WebApplication app, string root, string inspector)
    {
        app.MapPost("/api/local/revisions", async (HttpContext http) =>
        {
            if (!LocalCsvImport.IsLocal(http)) return Results.StatusCode(403);
            if (http.Request.ContentLength is null or > 32768) return Results.BadRequest(new { error = "invalid_revision" });
            CreateRequest? request;
            try { request = await JsonSerializer.DeserializeAsync<CreateRequest>(http.Request.Body, JsonOptions, http.RequestAborted); }
            catch (JsonException) { return Results.BadRequest(new { error = "invalid_revision" }); }
            if (request is null || request.SourceId == Guid.Empty || request.SourceSha256 is null || request.SourceSha256.Length != 64 || !request.SourceSha256.All(Uri.IsHexDigit)
                || string.IsNullOrWhiteSpace(request.Schema) || request.Schema.Length > 255 || string.IsNullOrWhiteSpace(request.Table) || request.Table.Length > 255
                || request.Columns is null || request.Columns.Length > 50 || request.Columns.Any(c => c is null || c.Length > 255))
                return Results.BadRequest(new { error = "invalid_revision" });
            var selected = request.Columns.Where(c => c.Length > 0).ToArray();
            if (selected.Length == 0 || selected.Distinct(StringComparer.Ordinal).Count() != selected.Length) return Results.BadRequest(new { error = "invalid_revision" });
            var conversions = NormalizeConversions(request.Columns, request.Conversions);
            var transforms = NormalizeTransforms(request.Columns, request.Transforms);
            if (conversions is null || transforms is null) return Results.BadRequest(new { error = "invalid_revision" });
            if (!ValidKey(request.Key, request.Columns)) return Results.BadRequest(new { error = "invalid_revision_key" });
            var targetIdentity = ConnectionIdentity(app.Configuration["LocalTarget:ConnectionString"]);
            if (targetIdentity is null) return Results.Json(new { error = "target_not_configured" }, statusCode: 503);
            var directory = Path.Combine(root, request.SourceId.ToString("N"));
            try
            {
                var sourcePath = Path.Combine(directory, "source.csv"); var metadata = Path.Combine(directory, "metadata.json");
                if (!File.Exists(sourcePath) || !File.Exists(metadata)) return Results.NotFound(new { error = "source_unavailable" });
                var source = JsonSerializer.Deserialize<SourceInfo>(await File.ReadAllTextAsync(metadata, http.RequestAborted), JsonOptions);
                if (source is null || source.Id != request.SourceId || !string.Equals(source.Sha256, request.SourceSha256, StringComparison.OrdinalIgnoreCase))
                    return Results.Conflict(new { error = "source_integrity_failed" });
                var headers = source.Inspection.GetProperty("headers").GetArrayLength(); var count = source.Inspection.GetProperty("recordCount").GetInt32();
                if (source.Delimiter is not ("," or ";") || headers < 1 || count is < 0 or > 100_000 || headers != request.Columns.Length || request.RejectThreshold < 0 || request.RejectThreshold > count)
                    return Results.BadRequest(new { error = "invalid_revision" });
                await using (var file = new FileStream(sourcePath, FileMode.Open, FileAccess.Read, FileShare.Read, 65536, FileOptions.Asynchronous))
                {
                    if (file.Length != source.SizeBytes || file.Length > 52_428_800) return Results.Conflict(new { error = "source_integrity_failed" });
                    var hash = Convert.ToHexStringLower(await SHA256.HashDataAsync(file, http.RequestAborted));
                    if (file.Length != source.SizeBytes || !string.Equals(hash, source.Sha256, StringComparison.OrdinalIgnoreCase)) return Results.Conflict(new { error = "source_integrity_failed" });
                }
                var runtime = await ReadRuntime(app.Configuration["CsvImport:Python"] ?? "python3", http.RequestAborted);
                var engine = await ReadEngine(app.Configuration["CsvImport:Python"] ?? "python3", Path.Combine(Path.GetDirectoryName(inspector)!, "csv_value_check.py"), http.RequestAborted);
                var revision = new Revision(Guid.NewGuid(), 1, DateTimeOffset.UtcNow, "draft", new RevisionSource(source.Id, source.Sha256, source.Delimiter, count),
                    new RevisionTarget(request.Schema, request.Table, targetIdentity), new RevisionConfiguration(request.Columns, request.RejectThreshold, conversions, transforms, request.Key), runtime, engine);
                var revisions = Path.Combine(root, "revisions"); var staging = Path.Combine(revisions, revision.Id.ToString("N") + ".pending"); var final = Path.Combine(revisions, revision.Id.ToString("N"));
                try
                {
                    Directory.CreateDirectory(staging);
                    await using (var file = new FileStream(Path.Combine(staging, "revision.json"), FileMode.CreateNew, FileAccess.Write, FileShare.None, 65536, FileOptions.Asynchronous))
                    { await JsonSerializer.SerializeAsync(file, revision, JsonOptions, http.RequestAborted); await file.FlushAsync(http.RequestAborted); }
                    Directory.Move(staging, final);
                }
                finally { if (Directory.Exists(staging)) Directory.Delete(staging, recursive: true); }
                return Results.Created($"/api/local/revisions/{revision.Id:D}", revision);
            }
            catch (Exception error) when (error is IOException or UnauthorizedAccessException or JsonException or InvalidOperationException or KeyNotFoundException or System.ComponentModel.Win32Exception)
            {
                app.Logger.LogWarning("Local revision unavailable: {ErrorType}", error.GetType().Name);
                return Results.Json(new { error = "revision_unavailable" }, statusCode: 503);
            }
        });

        app.MapGet("/api/local/revisions/{id:guid}", async (Guid id, HttpContext http) =>
        {
            if (!LocalCsvImport.IsLocal(http)) return Results.StatusCode(403);
            try { var revision = await Load(root, id, http.RequestAborted); return revision is null ? Results.NotFound(new { error = "revision_not_found" }) : Results.Ok(revision); }
            catch (Exception error) when (error is IOException or UnauthorizedAccessException or JsonException or InvalidOperationException)
            { app.Logger.LogWarning("Local revision unavailable: {ErrorType}", error.GetType().Name); return Results.Conflict(new { error = "revision_unavailable" }); }
        });

        app.MapGet("/api/local/revisions", async (HttpContext http) =>
        {
            if (!LocalCsvImport.IsLocal(http)) return Results.StatusCode(403);
            var directory = Path.Combine(root, "revisions"); var revisions = new List<Revision>(); var unreadable = 0; var scanned = 0; var truncated = false;
            if (!Directory.Exists(directory)) return Results.Ok(new { revisions, unreadable, truncated });
            try
            {
                foreach (var item in Directory.EnumerateDirectories(directory))
                {
                    if (!Guid.TryParseExact(Path.GetFileName(item), "N", out var id)) continue;
                    if (++scanned > 1000) { truncated = true; break; }
                    try { var revision = await Load(root, id, http.RequestAborted); if (revision is null) unreadable++; else revisions.Add(revision); }
                    catch (Exception error) when (error is IOException or UnauthorizedAccessException or JsonException or InvalidOperationException) { unreadable++; }
                }
                if (revisions.Count > 200) truncated = true;
                return Results.Ok(new { revisions = revisions.OrderByDescending(r => r.CreatedAtUtc).ThenBy(r => r.Id).Take(200).ToArray(), unreadable, truncated });
            }
            catch (Exception error) when (error is IOException or UnauthorizedAccessException)
            { app.Logger.LogWarning("Local revisions unavailable: {ErrorType}", error.GetType().Name); return Results.Json(new { error = "revisions_unavailable" }, statusCode: 503); }
        });
    }

    public static async Task<Revision?> Load(string root, Guid id, CancellationToken token)
    {
        var path = Path.Combine(root, "revisions", id.ToString("N"), "revision.json");
        if (!File.Exists(path)) return null;
        var revision = JsonSerializer.Deserialize<Revision>(await File.ReadAllTextAsync(path, token), JsonOptions);
        if (revision is null || revision.Id != id || revision.Version != 1 || revision.Status != "draft" || revision.Source is null || revision.Target is null || revision.Configuration?.Columns is null
            || revision.Source.Id == Guid.Empty || revision.Source.Sha256 is null || revision.Source.Sha256.Length != 64 || !revision.Source.Sha256.All(Uri.IsHexDigit)
            || revision.Source.Delimiter is not ("," or ";") || revision.Source.RecordCount is < 0 or > 100_000
            || string.IsNullOrWhiteSpace(revision.Target.Schema) || string.IsNullOrWhiteSpace(revision.Target.Table)
            || revision.Target.ConnectionIdentity is null || revision.Target.ConnectionIdentity.Length != 64 || !revision.Target.ConnectionIdentity.All(Uri.IsHexDigit)
            || revision.Configuration.Columns.Length is < 1 or > 50 || revision.Configuration.Columns.Any(c => c is null || c.Length > 255)
            || revision.Configuration.RejectThreshold < 0 || revision.Configuration.RejectThreshold > revision.Source.RecordCount
            || NormalizeConversions(revision.Configuration.Columns, revision.Configuration.Conversions) is null
            || NormalizeTransforms(revision.Configuration.Columns, revision.Configuration.Transforms) is null
            || (revision.Configuration.Key is not null && !ValidKey(revision.Configuration.Key, revision.Configuration.Columns)))
            throw new JsonException("Invalid revision");
        return revision;
    }

    public static string[]? NormalizeConversions(string[] columns, string[]? conversions)
    {
        var result = conversions ?? Enumerable.Repeat("none", columns.Length).ToArray();
        if (result.Length != columns.Length) return null;
        for (var index = 0; index < result.Length; index++)
            if (result[index] is not ("none" or "date_yyyy_mm_dd" or "bool_true_false" or "decimal_dot" or "decimal_comma") || (columns[index].Length == 0 && result[index] != "none")) return null;
        return result;
    }

    public static string[]? NormalizeTransforms(string[] columns, string[]? transforms)
    {
        var result = transforms ?? Enumerable.Repeat("none", columns.Length).ToArray();
        if (result.Length != columns.Length) return null;
        for (var index = 0; index < result.Length; index++)
            if (result[index] is not ("none" or "trim" or "empty_to_null" or "trim_empty_to_null" or "lower" or "upper" or "trim_lower" or "trim_upper") || (columns[index].Length == 0 && result[index] != "none")) return null;
        return result;
    }

    public static bool ValidKey(KeySelection? key, string[] columns) => key is not null && !string.IsNullOrWhiteSpace(key.Name) && key.Name.Length <= 255
        && key.Kind is "primary" or "unique" && key.Columns is { Length: >= 1 and <= 32 }
        && key.Columns.All(name => !string.IsNullOrEmpty(name) && name.Length <= 255 && columns.Contains(name, StringComparer.Ordinal))
        && key.Columns.Distinct(StringComparer.Ordinal).Count() == key.Columns.Length;

    public static bool SameKey(KeySelection? first, KeySelection? second) => first is not null && second is not null
        && first.Name == second.Name && first.Kind == second.Kind && first.Columns.SequenceEqual(second.Columns, StringComparer.Ordinal);

    public static async Task<EngineIdentity> ReadEngine(string python, string script, CancellationToken token)
    {
        using var process = new Process { StartInfo = new ProcessStartInfo(python) { UseShellExecute = false, RedirectStandardOutput = true, RedirectStandardError = true } };
        process.StartInfo.ArgumentList.Add(script); process.StartInfo.ArgumentList.Add("--identity");
        if (!process.Start()) throw new InvalidOperationException("Python unavailable");
        try
        {
            var output = process.StandardOutput.ReadToEndAsync(token);
            var errors = process.StandardError.ReadToEndAsync(token);
            await process.WaitForExitAsync(token);
            var text = await output; await errors;
            if (process.ExitCode != 0 || text.Length > 1024) throw new InvalidOperationException("Engine identity unavailable");
            var engine = JsonSerializer.Deserialize<EngineIdentity>(text, JsonOptions);
            if (engine is null || new[] { engine.ValueCheck, engine.CsvInspect, engine.CsvCandidate, engine.NumericCandidate }.Any(value => value is null || value.Length != 64 || !value.All(Uri.IsHexDigit))) throw new JsonException("Invalid engine identity");
            return engine;
        }
        finally { if (!process.HasExited) { process.Kill(entireProcessTree: true); await process.WaitForExitAsync(); } }
    }

    public static async Task<RuntimeIdentity> ReadRuntime(string python, CancellationToken token)
    {
        using var process = new Process { StartInfo = new ProcessStartInfo(python) { UseShellExecute = false, RedirectStandardOutput = true, RedirectStandardError = true } };
        process.StartInfo.ArgumentList.Add("-c");
        process.StartInfo.ArgumentList.Add("import json,sys,unicodedata; print(json.dumps({'implementation':sys.implementation.name,'python':'.'.join(map(str,sys.version_info[:3])),'unicode':unicodedata.unidata_version}))");
        if (!process.Start()) throw new InvalidOperationException("Python unavailable");
        try
        {
            var output = process.StandardOutput.ReadToEndAsync(token);
            var errors = process.StandardError.ReadToEndAsync(token);
            await process.WaitForExitAsync(token);
            var text = await output; await errors;
            if (process.ExitCode != 0 || text.Length > 1024) throw new InvalidOperationException("Python runtime unavailable");
            var runtime = JsonSerializer.Deserialize<RuntimeIdentity>(text, JsonOptions);
            if (runtime is null || string.IsNullOrWhiteSpace(runtime.Implementation) || string.IsNullOrWhiteSpace(runtime.Python) || string.IsNullOrWhiteSpace(runtime.Unicode)) throw new JsonException("Invalid Python runtime");
            return runtime;
        }
        finally { if (!process.HasExited) { process.Kill(entireProcessTree: true); await process.WaitForExitAsync(); } }
    }

    public static string? ConnectionIdentity(string? connectionString)
    {
        if (string.IsNullOrWhiteSpace(connectionString)) return null;
        try
        {
            var builder = new NpgsqlConnectionStringBuilder(connectionString);
            if (string.IsNullOrWhiteSpace(builder.Host) || string.IsNullOrWhiteSpace(builder.Database) || string.IsNullOrWhiteSpace(builder.Username)) return null;
            var identity = JsonSerializer.Serialize(new { version = 1, builder.Host, builder.Port, builder.Database, builder.Username });
            return Convert.ToHexStringLower(SHA256.HashData(Encoding.UTF8.GetBytes(identity)));
        }
        catch (ArgumentException) { return null; }
    }
}
