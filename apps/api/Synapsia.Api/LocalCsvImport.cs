using System.Diagnostics;
using System.Net;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;

namespace Synapsia.Api;

// First local slice for synthetic data. This is not a storage security boundary.
public static class LocalCsvImport
{
    private const long MaxFileBytes = 52_428_800;
    private static readonly JsonSerializerOptions JsonOptions = new(JsonSerializerDefaults.Web);
    private sealed record SourceInfo(Guid Id, string Sha256, long SizeBytes, string Delimiter, JsonElement Inspection);
    private sealed class InspectorUnavailableException(string reason) : Exception(reason);

    public static void Map(WebApplication app)
    {
        var repositoryRoot = FindRepositoryRoot(app.Environment.ContentRootPath) ?? FindRepositoryRoot(Directory.GetCurrentDirectory());
        var defaultRoot = repositoryRoot ?? Directory.GetCurrentDirectory();
        var root = Path.GetFullPath(app.Configuration["CsvImport:StoragePath"] ?? Path.Combine(defaultRoot, ".local", "sources"));
        var python = app.Configuration["CsvImport:Python"] ?? "python3";
        var inspector = Path.GetFullPath(app.Configuration["CsvImport:Inspector"] ?? Path.Combine(defaultRoot, "scripts", "functional", "csv_inspect.py"));

        app.MapGet("/", async (HttpContext http, IWebHostEnvironment env) =>
        {
            if (!IsLocal(http)) return Results.StatusCode(403);
            var file = env.WebRootFileProvider.GetFileInfo("index.html");
            if (!file.Exists) return Results.Problem("Interface locale introuvable.", statusCode: 500);
            using var reader = new StreamReader(file.CreateReadStream(), Encoding.UTF8);
            return Results.Content(await reader.ReadToEndAsync(http.RequestAborted), "text/html; charset=utf-8");
        });

        app.MapPost("/api/local/sources", async (HttpContext http) =>
        {
            if (!IsLocal(http)) return Results.StatusCode(403);
            if (!http.Request.HasFormContentType) return Results.BadRequest(new { error = "multipart_required" });
            IFormCollection form;
            try { form = await http.Request.ReadFormAsync(http.RequestAborted); }
            catch (InvalidDataException) { return Results.BadRequest(new { error = "invalid_form" }); }
            catch (BadHttpRequestException error) when (error.StatusCode == 413) { return Results.StatusCode(413); }
            if (form.Files.Count != 1 || form.Files[0].Name != "file" || form["delimiter"].Count != 1)
                return Results.BadRequest(new { error = "file_and_delimiter_required" });
            var delimiter = form["delimiter"].ToString();
            if (delimiter is not ("," or ";")) return Results.BadRequest(new { error = "unsupported_delimiter" });
            var file = form.Files[0];
            if (file.Length > MaxFileBytes) return Results.StatusCode(413);
            var id = Guid.NewGuid();
            var staging = Path.Combine(root, id.ToString("N") + ".pending");
            var published = Path.Combine(root, id.ToString("N"));
            try
            {
                Directory.CreateDirectory(root);
                Directory.CreateDirectory(staging);
                var path = Path.Combine(staging, "source.csv");
                long size = 0;
                using var hash = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
                await using (var input = file.OpenReadStream())
                await using (var output = new FileStream(path, FileMode.CreateNew, FileAccess.Write, FileShare.None, 65536, FileOptions.Asynchronous))
                {
                    var buffer = new byte[65536];
                    int count;
                    while ((count = await input.ReadAsync(buffer, http.RequestAborted)) != 0)
                    {
                        size += count;
                        if (size > MaxFileBytes) return Results.StatusCode(413);
                        hash.AppendData(buffer, 0, count);
                        await output.WriteAsync(buffer.AsMemory(0, count), http.RequestAborted);
                    }
                    await output.FlushAsync(http.RequestAborted);
                }
                var digest = Convert.ToHexStringLower(hash.GetHashAndReset());
                using var inspection = await Inspect(python, inspector, path, delimiter, http.RequestAborted);
                if (!inspection.RootElement.GetProperty("ok").GetBoolean())
                    return Results.UnprocessableEntity(new { error = inspection.RootElement.GetProperty("error").GetString() });
                await using (var verify = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read, 65536, FileOptions.Asynchronous))
                {
                    var verifiedDigest = Convert.ToHexStringLower(await SHA256.HashDataAsync(verify, http.RequestAborted));
                    if (verify.Length != size || !string.Equals(verifiedDigest, digest, StringComparison.Ordinal))
                        return Results.Conflict(new { error = "source_integrity_failed" });
                }
                var info = new SourceInfo(id, digest, size, delimiter, inspection.RootElement.Clone());
                await File.WriteAllTextAsync(Path.Combine(staging, "metadata.json"), JsonSerializer.Serialize(info, JsonOptions), Encoding.UTF8, http.RequestAborted);
                Directory.Move(staging, published);
                return Results.Created($"/api/local/sources/{id:D}", info);
            }
            catch (OperationCanceledException) when (http.RequestAborted.IsCancellationRequested) { throw; }
            catch (InspectorUnavailableException error)
            {
                app.Logger.LogError("CSV inspector unavailable: {Reason}", error.Message);
                return Results.Json(new { error = "csv_inspector_unavailable" }, statusCode: 503);
            }
            catch (System.ComponentModel.Win32Exception)
            {
                app.Logger.LogError("CSV inspector unavailable: interpreter could not start");
                return Results.Json(new { error = "csv_inspector_unavailable" }, statusCode: 503);
            }
            catch (Exception error) when (error is IOException or UnauthorizedAccessException or InvalidOperationException or JsonException)
            {
                app.Logger.LogError("CSV import failed: {ErrorType}", error.GetType().Name);
                return Results.Problem("Impossible d'importer le fichier.", statusCode: 500);
            }
            finally
            {
                if (Directory.Exists(staging)) Directory.Delete(staging, recursive: true);
            }
        });

        app.MapGet("/api/local/sources/{id:guid}", async (Guid id, HttpContext http) =>
        {
            if (!IsLocal(http)) return Results.StatusCode(403);
            var directory = Path.Combine(root, id.ToString("N"));
            try
            {
                var metadata = Path.Combine(directory, "metadata.json");
                var source = Path.Combine(directory, "source.csv");
                if (!File.Exists(metadata) || !File.Exists(source)) return Results.NotFound();
                var info = JsonSerializer.Deserialize<SourceInfo>(await File.ReadAllTextAsync(metadata, http.RequestAborted), JsonOptions);
                if (info is null || info.Id != id) return Results.Conflict(new { error = "source_integrity_failed" });
                await using var input = new FileStream(source, FileMode.Open, FileAccess.Read, FileShare.Read, 65536, FileOptions.Asynchronous);
                var digest = Convert.ToHexStringLower(await SHA256.HashDataAsync(input, http.RequestAborted));
                if (input.Length != info.SizeBytes || !string.Equals(digest, info.Sha256, StringComparison.Ordinal))
                    return Results.Conflict(new { error = "source_integrity_failed" });
                return Results.Ok(info);
            }
            catch (Exception error) when (error is IOException or UnauthorizedAccessException or JsonException)
            {
                app.Logger.LogWarning("CSV source unavailable: {ErrorType}", error.GetType().Name);
                return Results.Conflict(new { error = "source_unavailable" });
            }
        });
    }

    private static string? FindRepositoryRoot(string start)
    {
        DirectoryInfo? directory = new DirectoryInfo(Path.GetFullPath(start));
        while (directory is not null)
        {
            if (File.Exists(Path.Combine(directory.FullName, "scripts", "functional", "csv_inspect.py"))) return directory.FullName;
            directory = directory.Parent;
        }
        return null;
    }

    internal static bool IsLocal(HttpContext http)
    {
        if (http.Connection.RemoteIpAddress is not IPAddress address || !IPAddress.IsLoopback(address)) return false;
        var host = http.Request.Host.Host;
        if (!string.Equals(host, "localhost", StringComparison.OrdinalIgnoreCase)
            && (!IPAddress.TryParse(host.Trim('[', ']'), out var hostAddress) || !IPAddress.IsLoopback(hostAddress))) return false;
        var origins = http.Request.Headers.Origin;
        if (origins.Count == 0) return true;
        return origins.Count == 1 && Uri.TryCreate(origins[0], UriKind.Absolute, out var origin)
            && Uri.TryCreate($"{http.Request.Scheme}://{http.Request.Host}", UriKind.Absolute, out var expected)
            && origin.Scheme == expected.Scheme && origin.IdnHost == expected.IdnHost && origin.Port == expected.Port;
    }

    private static async Task<JsonDocument> Inspect(string python, string script, string path, string delimiter, CancellationToken token)
    {
        if (!File.Exists(script)) throw new InspectorUnavailableException("script missing");
        using var process = new Process { StartInfo = new ProcessStartInfo(python)
        {
            UseShellExecute = false, RedirectStandardOutput = true, RedirectStandardError = true,
            StandardOutputEncoding = Encoding.UTF8, StandardErrorEncoding = Encoding.UTF8
        } };
        process.StartInfo.ArgumentList.Add(script);
        process.StartInfo.ArgumentList.Add(path);
        process.StartInfo.ArgumentList.Add(delimiter);
        if (!process.Start()) throw new InvalidOperationException("CSV inspector did not start");
        try
        {
            var stdout = process.StandardOutput.ReadToEndAsync(token);
            var stderr = process.StandardError.ReadToEndAsync(token);
            await process.WaitForExitAsync(token);
            var text = await stdout;
            await stderr;
            if (process.ExitCode != 0) throw new InspectorUnavailableException($"exit code {process.ExitCode}");
            return JsonDocument.Parse(text);
        }
        finally
        {
            if (!process.HasExited) { process.Kill(entireProcessTree: true); await process.WaitForExitAsync(); }
        }
    }
}
