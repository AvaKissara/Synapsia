using System.Diagnostics;
using System.Net;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using Npgsql;

namespace Synapsia.Api;

// First local slice for synthetic data. This is not a storage security boundary.
public static class LocalCsvImport
{
    private const long MaxFileBytes = 52_428_800;
    private static readonly JsonSerializerOptions JsonOptions = new(JsonSerializerDefaults.Web);
    private sealed record SourceInfo(Guid Id, string Sha256, long SizeBytes, string Delimiter, JsonElement Inspection);
    private sealed record ValueCheckRequest(Guid SourceId, string Schema, string Table, string[] Columns, bool CompareTarget = false, bool CreateReport = false, int? RejectThreshold = null, Guid? RevisionId = null, string[]? Conversions = null, string[]? Transforms = null, bool Preview = false, LocalRevisions.KeySelection? Key = null);
    private sealed record ValueMapping(int Index, string Name, string Type, string Conversion, string Transform);
    private sealed record TargetChecks(bool CanSelect, bool CanInsert, bool RowSecurityEnabled, bool RowSecurityActive,
        bool HasCheckConstraints, bool HasForeignKeys, bool HasAdditionalUniqueConstraints, bool HasUserTriggers, bool HasRewriteRules, bool IsPartition,
        List<string> MissingRequiredColumns, List<string> DefaultsToReview, List<string> GeneratedToReview, List<string> MappedColumnsWithoutInsert,
        bool HasStandaloneUniqueIndexes);
    private sealed record TargetComparison(int Examined, int Excluded, int Absent, int Conforming, int Conflicting, List<object> Examples, TargetChecks TargetChecks, TargetSchemaFingerprint.Signature? TargetSignature);
    private sealed record ReportFinding(string Code, string Message);
    private sealed record ControlCoverage(string Code, string Label, string Status, string Detail);
    private sealed record RejectionDetail(int LogicalNumber, string Code, string? Source, string? Target);
    private sealed record ReportSummary(Guid Id, DateTimeOffset GeneratedAtUtc, Guid SourceId, string Schema, string Table, int BlockingCount, int RejectThreshold, int RejectedDistinct);
    private sealed class InspectorUnavailableException(string reason) : Exception(reason);
    private sealed class RejectionLimitException : Exception;

    public static void Map(WebApplication app)
    {
        var repositoryRoot = FindRepositoryRoot(app.Environment.ContentRootPath) ?? FindRepositoryRoot(Directory.GetCurrentDirectory());
        var defaultRoot = repositoryRoot ?? Directory.GetCurrentDirectory();
        var root = Path.GetFullPath(app.Configuration["CsvImport:StoragePath"] ?? Path.Combine(defaultRoot, ".local", "sources"));
        var python = app.Configuration["CsvImport:Python"] ?? "python3";
        var inspector = Path.GetFullPath(app.Configuration["CsvImport:Inspector"] ?? Path.Combine(defaultRoot, "scripts", "functional", "csv_inspect.py"));
        LocalRevisions.Map(app, root, inspector);

        app.MapGet("/", async (HttpContext http, IWebHostEnvironment env) =>
        {
            if (!IsLocal(http)) return Results.StatusCode(403);
            var file = env.WebRootFileProvider.GetFileInfo("index.html");
            if (!file.Exists) return Results.Problem("Interface locale introuvable.", statusCode: 500);
            using var reader = new StreamReader(file.CreateReadStream(), Encoding.UTF8);
            return Results.Content(await reader.ReadToEndAsync(http.RequestAborted), "text/html; charset=utf-8");
        });

        app.MapGet("/synapsia.css", async (HttpContext http, IWebHostEnvironment env) =>
        {
            if (!IsLocal(http)) return Results.StatusCode(403);
            var file = env.WebRootFileProvider.GetFileInfo("synapsia.css");
            if (!file.Exists) return Results.Problem("Feuille de style locale introuvable.", statusCode: 500);
            using var reader = new StreamReader(file.CreateReadStream(), Encoding.UTF8);
            return Results.Content(await reader.ReadToEndAsync(http.RequestAborted), "text/css; charset=utf-8");
        });

        app.MapGet("/report-utils.js", async (HttpContext http, IWebHostEnvironment env) =>
        {
            if (!IsLocal(http)) return Results.StatusCode(403);
            var file = env.WebRootFileProvider.GetFileInfo("report-utils.js");
            if (!file.Exists) return Results.Problem("Script local introuvable.", statusCode: 500);
            using var reader = new StreamReader(file.CreateReadStream(), Encoding.UTF8);
            return Results.Content(await reader.ReadToEndAsync(http.RequestAborted), "text/javascript; charset=utf-8");
        });

        app.MapGet("/mapping-utils.js", async (HttpContext http, IWebHostEnvironment env) =>
        {
            if (!IsLocal(http)) return Results.StatusCode(403);
            var file = env.WebRootFileProvider.GetFileInfo("mapping-utils.js");
            if (!file.Exists) return Results.Problem("Script local introuvable.", statusCode: 500);
            using var reader = new StreamReader(file.CreateReadStream(), Encoding.UTF8);
            return Results.Content(await reader.ReadToEndAsync(http.RequestAborted), "text/javascript; charset=utf-8");
        });

        app.MapGet("/local-api.js", async (HttpContext http, IWebHostEnvironment env) =>
        {
            if (!IsLocal(http)) return Results.StatusCode(403);
            var file = env.WebRootFileProvider.GetFileInfo("local-api.js");
            if (!file.Exists) return Results.Problem("Script local introuvable.", statusCode: 500);
            using var reader = new StreamReader(file.CreateReadStream(), Encoding.UTF8);
            return Results.Content(await reader.ReadToEndAsync(http.RequestAborted), "text/javascript; charset=utf-8");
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

        app.MapGet("/api/local/reports", async (HttpContext http) =>
        {
            if (!IsLocal(http)) return Results.StatusCode(403);
            var reportsRoot = Path.Combine(root, "reports");
            if (!Directory.Exists(reportsRoot)) return Results.Ok(new { reports = Array.Empty<ReportSummary>(), unreadable = 0, truncated = false });
            var reports = new List<ReportSummary>(); var unreadable = 0; var scanned = 0; var truncated = false;
            try
            {
                foreach (var directory in Directory.EnumerateDirectories(reportsRoot))
                {
                    if (!Guid.TryParseExact(Path.GetFileName(directory), "N", out var id)) continue;
                    if (++scanned > 1000) { truncated = true; break; }
                    try
                    {
                        await using var file = new FileStream(Path.Combine(directory, "report.json"), FileMode.Open, FileAccess.Read, FileShare.Read, 65536, FileOptions.Asynchronous);
                        using var document = await JsonDocument.ParseAsync(file, cancellationToken: http.RequestAborted);
                        var report = document.RootElement;
                        if (report.GetProperty("id").GetGuid() != id || report.GetProperty("status").GetString() != "partial") throw new JsonException("Invalid report identity");
                        var source = report.GetProperty("source"); var target = report.GetProperty("target"); var threshold = report.GetProperty("rejectionThreshold");
                        var schema = target.GetProperty("schema").GetString(); var table = target.GetProperty("table").GetString();
                        if (schema is null || table is null) throw new JsonException("Missing target");
                        reports.Add(new ReportSummary(id, report.GetProperty("generatedAtUtc").GetDateTimeOffset(), source.GetProperty("id").GetGuid(), schema, table,
                            report.GetProperty("findings").GetProperty("blocking").GetArrayLength(), threshold.GetProperty("limit").GetInt32(), threshold.GetProperty("detectedDistinct").GetInt32()));
                    }
                    catch (Exception error) when (error is IOException or UnauthorizedAccessException or JsonException or InvalidOperationException or FormatException or KeyNotFoundException)
                    {
                        unreadable++;
                    }
                }
                if (reports.Count > 200) truncated = true;
                return Results.Ok(new { reports = reports.OrderByDescending(item => item.GeneratedAtUtc).ThenBy(item => item.Id).Take(200).ToArray(), unreadable, truncated });
            }
            catch (Exception error) when (error is IOException or UnauthorizedAccessException)
            {
                app.Logger.LogWarning("Local reports unavailable: {ErrorType}", error.GetType().Name);
                return Results.Json(new { error = "reports_unavailable" }, statusCode: 503);
            }
        });

        app.MapGet("/api/local/reports/{id:guid}", async (Guid id, HttpContext http) =>
        {
            if (!IsLocal(http)) return Results.StatusCode(403);
            var path = Path.Combine(root, "reports", id.ToString("N"), "report.json");
            try
            {
                if (!File.Exists(path)) return Results.NotFound(new { error = "report_not_found" });
                using var document = JsonDocument.Parse(await File.ReadAllTextAsync(path, http.RequestAborted));
                if (!document.RootElement.TryGetProperty("id", out var identifier) || !identifier.TryGetGuid(out var found) || found != id)
                    return Results.Conflict(new { error = "report_unavailable" });
                return Results.Ok(document.RootElement.Clone());
            }
            catch (Exception error) when (error is IOException or UnauthorizedAccessException or JsonException or InvalidOperationException)
            {
                app.Logger.LogWarning("Local report unavailable: {ErrorType}", error.GetType().Name);
                return Results.Conflict(new { error = "report_unavailable" });
            }
        });

        app.MapGet("/api/local/reports/{id:guid}/rejections", async (Guid id, HttpContext http) =>
        {
            if (!IsLocal(http)) return Results.StatusCode(403);
            var directory = Path.Combine(root, "reports", id.ToString("N"));
            try
            {
                var reportPath = Path.Combine(directory, "report.json");
                if (!File.Exists(reportPath)) return Results.NotFound(new { error = "report_not_found" });
                using var report = JsonDocument.Parse(await File.ReadAllTextAsync(reportPath, http.RequestAborted));
                if (report.RootElement.GetProperty("id").GetGuid() != id) return Results.Conflict(new { error = "report_unavailable" });
                var (detailStatus, bytes) = await ReadRejectionDetails(report.RootElement, directory, http.RequestAborted);
                if (detailStatus == "not_available") return Results.NotFound(new { error = "rejection_details_unavailable" });
                if (detailStatus != "intact" || bytes is null) return Results.Conflict(new { error = "rejection_details_unavailable" });
                return Results.File(bytes, "application/json; charset=utf-8");
            }
            catch (Exception error) when (error is IOException or UnauthorizedAccessException or JsonException or InvalidOperationException or FormatException or KeyNotFoundException)
            {
                app.Logger.LogWarning("Rejection details unavailable: {ErrorType}", error.GetType().Name);
                return Results.Conflict(new { error = "rejection_details_unavailable" });
            }
        });

        app.MapGet("/api/local/reports/{id:guid}/observations", async (Guid id, HttpContext http) =>
        {
            if (!IsLocal(http)) return Results.StatusCode(403);
            var directory = Path.Combine(root, "reports", id.ToString("N"));
            try
            {
                var reportPath = Path.Combine(directory, "report.json"); var observationsPath = Path.Combine(directory, "observations.json");
                if (!File.Exists(reportPath)) return Results.NotFound(new { error = "report_not_found" });
                using var report = JsonDocument.Parse(await File.ReadAllTextAsync(reportPath, http.RequestAborted));
                if (report.RootElement.GetProperty("id").GetGuid() != id) return Results.Conflict(new { error = "report_unavailable" });
                if (!report.RootElement.TryGetProperty("observations", out var metadata)) return Results.NotFound(new { error = "observations_unavailable" });
                if (!File.Exists(observationsPath)) return Results.Conflict(new { error = "observations_unavailable" });
                var size = new FileInfo(observationsPath).Length;
                if (size > 5000000 || metadata.GetProperty("version").GetInt32() != 1) return Results.Conflict(new { error = "observations_unavailable" });
                var bytes = await File.ReadAllBytesAsync(observationsPath, http.RequestAborted);
                if (bytes.Length != size || !string.Equals(Convert.ToHexStringLower(SHA256.HashData(bytes)), metadata.GetProperty("sha256").GetString(), StringComparison.Ordinal)) return Results.Conflict(new { error = "observations_unavailable" });
                using var document = JsonDocument.Parse(bytes);
                if (document.RootElement.ValueKind != JsonValueKind.Array || document.RootElement.GetArrayLength() != metadata.GetProperty("count").GetInt32() || document.RootElement.GetArrayLength() != report.RootElement.GetProperty("source").GetProperty("recordCount").GetInt32()
                    || document.RootElement.EnumerateArray().Any(item => item.ValueKind != JsonValueKind.String || item.GetString() is not ("source_rejected" or "absent" or "conforming" or "conflicting"))) return Results.Conflict(new { error = "observations_unavailable" });
                return Results.File(bytes, "application/json; charset=utf-8");
            }
            catch (Exception error) when (error is IOException or UnauthorizedAccessException or JsonException or InvalidOperationException or FormatException or KeyNotFoundException)
            {
                app.Logger.LogWarning("Report observations unavailable: {ErrorType}", error.GetType().Name);
                return Results.Conflict(new { error = "observations_unavailable" });
            }
        });

        app.MapPost("/api/local/reports/{id:guid}/check-target", async (Guid id, HttpContext http) =>
        {
            if (!IsLocal(http)) return Results.StatusCode(403);
            var path = Path.Combine(root, "reports", id.ToString("N"), "report.json");
            try
            {
                if (!File.Exists(path)) return Results.NotFound(new { error = "report_not_found" });
                using var document = JsonDocument.Parse(await File.ReadAllTextAsync(path, http.RequestAborted));
                var report = document.RootElement;
                if (report.GetProperty("id").GetGuid() != id) return Results.Conflict(new { error = "report_unavailable" });
                var targetStatus = await CheckTarget(report, app.Configuration["LocalTarget:ConnectionString"], http.RequestAborted);
                if (targetStatus == "not_configured") return Results.Json(new { error = "target_not_configured" }, statusCode: 503);
                if (targetStatus == "connection_unavailable") return Results.Json(new { error = "target_unavailable" }, statusCode: 503);
                return Results.Ok(new { status = targetStatus, checkedAtUtc = DateTimeOffset.UtcNow });
            }
            catch (Exception error) when (error is JsonException or InvalidOperationException or FormatException or KeyNotFoundException or IOException or UnauthorizedAccessException)
            {
                app.Logger.LogWarning("Target signature check unavailable: {ErrorType}", error.GetType().Name);
                return Results.Conflict(new { error = "report_unavailable" });
            }
            catch (Exception error) when (error is NpgsqlException or ArgumentException or TimeoutException)
            {
                app.Logger.LogWarning("Target signature connection unavailable: {ErrorType}", error.GetType().Name);
                return Results.Json(new { error = "target_unavailable" }, statusCode: 503);
            }
        });

        app.MapPost("/api/local/reports/{id:guid}/check-preconditions", async (Guid id, HttpContext http) =>
        {
            if (!IsLocal(http)) return Results.StatusCode(403);
            var path = Path.Combine(root, "reports", id.ToString("N"), "report.json");
            try
            {
                if (!File.Exists(path)) return Results.NotFound(new { error = "report_not_found" });
                using var document = JsonDocument.Parse(await File.ReadAllTextAsync(path, http.RequestAborted));
                var report = document.RootElement;
                if (report.GetProperty("id").GetGuid() != id) return Results.Conflict(new { error = "report_unavailable" });
                var sourceStatus = await CheckReportSource(root, report, http.RequestAborted);
                var targetStatus = await CheckTarget(report, app.Configuration["LocalTarget:ConnectionString"], http.RequestAborted);
                var privilegeStatus = await CheckReportPrivileges(report, app.Configuration["LocalTarget:ConnectionString"], http.RequestAborted);
                var (rejectionsStatus, _) = await ReadRejectionDetails(report, Path.GetDirectoryName(path)!, http.RequestAborted);
                var engineStatus = "not_available"; var runtimeStatus = "not_available";
                if (report.TryGetProperty("engine", out var engineJson) && engineJson.ValueKind == JsonValueKind.Object)
                {
                    try
                    {
                        var recordedEngine = engineJson.Deserialize<LocalRevisions.EngineIdentity>(JsonOptions);
                        var currentEngine = await LocalRevisions.ReadEngine(python, Path.Combine(Path.GetDirectoryName(inspector)!, "csv_value_check.py"), http.RequestAborted);
                        engineStatus = recordedEngine == currentEngine ? "unchanged" : "changed";
                        if (report.TryGetProperty("runtime", out var runtimeJson) && runtimeJson.ValueKind == JsonValueKind.Object)
                        {
                            var recordedRuntime = runtimeJson.Deserialize<LocalRevisions.RuntimeIdentity>(JsonOptions);
                            var currentRuntime = await LocalRevisions.ReadRuntime(python, http.RequestAborted);
                            runtimeStatus = recordedRuntime == currentRuntime ? "unchanged" : "changed";
                        }
                    }
                    catch (Exception error) when (error is IOException or UnauthorizedAccessException or JsonException or InvalidOperationException or System.ComponentModel.Win32Exception)
                    {
                        app.Logger.LogWarning("Report engine check unavailable: {ErrorType}", error.GetType().Name);
                        if (engineStatus == "not_available") engineStatus = "unavailable";
                        else runtimeStatus = "unavailable";
                    }
                }
                var refreshRequired = sourceStatus is "changed" or "missing" || targetStatus is "changed" or "not_available" or "unsupported_version" || privilegeStatus is "changed" or "not_available" || engineStatus is "changed" or "not_available" || runtimeStatus is "changed" or "not_available" || rejectionsStatus is "changed" or "missing" or "not_available" or "unsupported_version";
                var overall = refreshRequired ? "new_report_required" : sourceStatus == "intact" && targetStatus == "unchanged" && privilegeStatus == "unchanged" && engineStatus == "unchanged" && rejectionsStatus == "intact" && runtimeStatus == "unchanged" ? "no_change_detected" : "inconclusive";
                return Results.Ok(new { source = sourceStatus, target = targetStatus, privileges = privilegeStatus, engine = engineStatus, runtime = runtimeStatus, rejections = rejectionsStatus, overall, checkedAtUtc = DateTimeOffset.UtcNow });
            }
            catch (Exception error) when (error is JsonException or InvalidOperationException or FormatException or KeyNotFoundException or IOException or UnauthorizedAccessException)
            {
                app.Logger.LogWarning("Report preconditions unavailable: {ErrorType}", error.GetType().Name);
                return Results.Conflict(new { error = "report_unavailable" });
            }
        });

        app.MapPost("/api/local/target/check-values", async (HttpContext http) =>
        {
            if (!IsLocal(http)) return Results.StatusCode(403);
            if (http.Request.ContentLength is null or > 32768) return Results.BadRequest(new { error = "invalid_mapping" });
            ValueCheckRequest? request;
            try { request = await JsonSerializer.DeserializeAsync<ValueCheckRequest>(http.Request.Body, JsonOptions, http.RequestAborted); }
            catch (JsonException) { return Results.BadRequest(new { error = "invalid_mapping" }); }
            if (request is null || request.SourceId == Guid.Empty || string.IsNullOrEmpty(request.Schema) || string.IsNullOrEmpty(request.Table) || request.Columns is null || request.Columns.Length > 50 || request.Columns.Any(c => c is null || c.Length > 255))
                return Results.BadRequest(new { error = "invalid_mapping" });
            if (request.Preview && (request.CompareTarget || request.CreateReport)) return Results.BadRequest(new { error = "invalid_mapping" });
            var selected = request.Columns.Where(c => c.Length > 0).ToArray();
            if (selected.Length == 0 || selected.Distinct(StringComparer.Ordinal).Count() != selected.Length)
                return Results.BadRequest(new { error = "invalid_mapping" });
            var conversions = LocalRevisions.NormalizeConversions(request.Columns, request.Conversions);
            var transforms = LocalRevisions.NormalizeTransforms(request.Columns, request.Transforms);
            if (conversions is null || transforms is null) return Results.BadRequest(new { error = "invalid_mapping" });
            if (request.Key is not null && !LocalRevisions.ValidKey(request.Key, request.Columns)) return Results.BadRequest(new { error = "invalid_revision_key" });
            var connectionString = app.Configuration["LocalTarget:ConnectionString"];
            if (string.IsNullOrWhiteSpace(connectionString)) return Results.Json(new { error = "target_not_configured" }, statusCode: 503);
            var directory = Path.Combine(root, request.SourceId.ToString("N"));
            var path = Path.Combine(directory, "source.csv");
            var metadata = Path.Combine(directory, "metadata.json");
            try
            {
                if (!File.Exists(path) || !File.Exists(metadata)) return Results.NotFound(new { error = "source_unavailable" });
                var info = JsonSerializer.Deserialize<SourceInfo>(await File.ReadAllTextAsync(metadata, http.RequestAborted), JsonOptions);
                if (info is null || info.Id != request.SourceId) return Results.Conflict(new { error = "source_integrity_failed" });
                var headers = info.Inspection.GetProperty("headers").EnumerateArray().Select(e => e.GetString() ?? "").ToArray();
                if (headers.Length != request.Columns.Length) return Results.BadRequest(new { error = "invalid_mapping" });
                if (request.CreateReport && (request.RejectThreshold is null || request.RejectThreshold < 0 || request.RejectThreshold > info.Inspection.GetProperty("recordCount").GetInt32()))
                    return Results.UnprocessableEntity(new { error = "invalid_reject_threshold" });
                LocalRevisions.RuntimeIdentity? expectedRuntime = null;
                LocalRevisions.EngineIdentity? expectedEngine = null;
                if (request.RevisionId is not null)
                {
                    if (!request.CreateReport || request.RevisionId == Guid.Empty) return Results.BadRequest(new { error = "invalid_revision" });
                    var revision = await LocalRevisions.Load(root, request.RevisionId.Value, http.RequestAborted);
                    if (revision is null) return Results.NotFound(new { error = "revision_not_found" });
                    if (revision.Configuration.Key is null) return Results.Conflict(new { error = "revision_key_missing" });
                    if (revision.Source.Id != info.Id || !string.Equals(revision.Source.Sha256, info.Sha256, StringComparison.OrdinalIgnoreCase)
                        || revision.Source.Delimiter != info.Delimiter || revision.Source.RecordCount != info.Inspection.GetProperty("recordCount").GetInt32()
                        || revision.Target.Schema != request.Schema || revision.Target.Table != request.Table
                        || !string.Equals(revision.Target.ConnectionIdentity, LocalRevisions.ConnectionIdentity(connectionString), StringComparison.Ordinal)
                        || revision.Configuration.RejectThreshold != request.RejectThreshold || !revision.Configuration.Columns.SequenceEqual(request.Columns, StringComparer.Ordinal)
                        || !LocalRevisions.NormalizeConversions(revision.Configuration.Columns, revision.Configuration.Conversions)!.SequenceEqual(conversions, StringComparer.Ordinal)
                        || !LocalRevisions.NormalizeTransforms(revision.Configuration.Columns, revision.Configuration.Transforms)!.SequenceEqual(transforms, StringComparer.Ordinal)
                        || !LocalRevisions.SameKey(revision.Configuration.Key, request.Key))
                        return Results.Conflict(new { error = "revision_mismatch" });
                    if (revision.Runtime is null)
                        return Results.Conflict(new { error = "revision_runtime_missing" });
                    expectedRuntime = revision.Runtime;
                    if (revision.Engine is null) return Results.Conflict(new { error = "revision_engine_missing" });
                    expectedEngine = revision.Engine;
                }
                var target = new Dictionary<string, (string Type, bool Generated, int PrimaryPosition, bool TextKeyCompatible, bool Nullable)>(StringComparer.Ordinal);
                string? keyKind = null; long selectedConstraintOid = 0;
                await using (var connection = new NpgsqlConnection(connectionString))
                {
                    await connection.OpenAsync(http.RequestAborted);
                    const string query = """
                        SELECT a.attname, pg_catalog.format_type(a.atttypid, a.atttypmod), a.attgenerated <> '' OR a.attidentity <> '',
                               COALESCE((SELECT k.position::integer FROM pg_catalog.unnest(chosen.conkey) WITH ORDINALITY AS k(attnum, position)
                                       WHERE k.attnum = a.attnum), 0),
                               EXISTS (SELECT 1 FROM pg_catalog.unnest(chosen.conkey) WITH ORDINALITY AS k(attnum, position)
                                       JOIN pg_catalog.pg_collation col ON col.oid = chosen.indcollation[(k.position - 1)::integer]
                                       JOIN pg_catalog.pg_namespace cn ON cn.oid = col.collnamespace
                                       WHERE k.attnum = a.attnum
                                         AND a.attcollation = col.oid AND cn.nspname = 'pg_catalog' AND col.collname = 'C'
                                         AND col.collisdeterministic AND pg_catalog.current_setting('server_encoding') = 'UTF8'), NOT a.attnotnull,
                               chosen.contype::text, chosen.oid::bigint
                        FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
                        JOIN pg_catalog.pg_attribute a ON a.attrelid = c.oid
                        LEFT JOIN LATERAL (
                            SELECT p.oid, p.contype, p.conkey, i.indcollation
                            FROM pg_catalog.pg_constraint p JOIN pg_catalog.pg_index i ON i.indexrelid = p.conindid
                            WHERE p.conrelid = c.oid AND p.contype IN ('p', 'u') AND NOT p.condeferrable AND p.convalidated
                              AND i.indisvalid AND i.indisready AND i.indisunique
                              AND NOT EXISTS (SELECT 1 FROM pg_catalog.unnest(p.conkey) AS k(attnum)
                                              JOIN pg_catalog.pg_attribute ka ON ka.attrelid = c.oid AND ka.attnum = k.attnum WHERE NOT ka.attnotnull)
                              AND ((@keyName IS NOT NULL AND p.conname = @keyName AND p.contype::text = @keyKind)
                                   OR (@keyName IS NULL AND (p.contype = 'p' OR (NOT EXISTS (SELECT 1 FROM pg_catalog.pg_constraint pk WHERE pk.conrelid = c.oid AND pk.contype = 'p')
                                       AND (SELECT count(*) FROM pg_catalog.pg_constraint uq WHERE uq.conrelid = c.oid AND uq.contype = 'u') = 1))))
                            LIMIT 1
                        ) chosen ON true
                        WHERE n.nspname = @schema AND c.relname = @table AND c.relkind = 'r'
                          AND a.attnum > 0 AND NOT a.attisdropped
                          AND pg_catalog.has_schema_privilege(n.oid, 'USAGE') AND pg_catalog.has_table_privilege(c.oid, 'SELECT')
                        """;
                    await using var command = new NpgsqlCommand(query, connection) { CommandTimeout = 10 };
                    command.Parameters.AddWithValue("schema", request.Schema); command.Parameters.AddWithValue("table", request.Table);
                    command.Parameters.Add("keyName", NpgsqlTypes.NpgsqlDbType.Text).Value = (object?)request.Key?.Name ?? DBNull.Value;
                    command.Parameters.Add("keyKind", NpgsqlTypes.NpgsqlDbType.Text).Value = request.Key is null ? DBNull.Value : request.Key.Kind == "primary" ? "p" : "u";
                    await using var reader = await command.ExecuteReaderAsync(http.RequestAborted);
                    while (await reader.ReadAsync(http.RequestAborted))
                    {
                        target[reader.GetString(0)] = (reader.GetString(1), reader.GetBoolean(2), reader.GetInt32(3), reader.GetBoolean(4), reader.GetBoolean(5));
                        if (!reader.IsDBNull(6)) { keyKind = reader.GetString(6) == "p" ? "primary" : "unique"; selectedConstraintOid = reader.GetInt64(7); }
                    }
                }
                var mappings = new List<ValueMapping>();
                for (var index = 0; index < request.Columns.Length; index++)
                {
                    var name = request.Columns[index]; if (name.Length == 0) continue;
                    if (!target.TryGetValue(name, out var column) || column.Generated || !IsSupportedValueType(column.Type))
                        return Results.UnprocessableEntity(new { error = "mapping_type_unavailable" });
                    if (transforms[index] is "empty_to_null" or "trim_empty_to_null" && (!IsTextValueType(column.Type) || !column.Nullable))
                        return Results.UnprocessableEntity(new { error = "null_transform_incompatible" });
                    if (transforms[index] is "lower" or "upper" or "trim_lower" or "trim_upper" && !IsTextValueType(column.Type))
                        return Results.UnprocessableEntity(new { error = "case_transform_incompatible" });
                    var expectedConversion = column.Type == "date" ? "date_yyyy_mm_dd" : column.Type == "boolean" ? "bool_true_false" : "none";
                    if (IsNumericValueType(column.Type) ? conversions[index] is not ("decimal_dot" or "decimal_comma") : conversions[index] != expectedConversion)
                        return Results.UnprocessableEntity(new { error = "mapping_conversion_mismatch" });
                    mappings.Add(new ValueMapping(index, name, column.Type, conversions[index], transforms[index]));
                }
                var primary = target.Where(pair => pair.Value.PrimaryPosition > 0).OrderBy(pair => pair.Value.PrimaryPosition).Select(pair => pair.Key).ToArray();
                if (request.Key is not null && (keyKind != request.Key.Kind || !primary.SequenceEqual(request.Key.Columns, StringComparer.Ordinal)))
                    return Results.UnprocessableEntity(new { error = "selected_key_unavailable" });
                var keyIndices = primary.Select(name => Array.IndexOf(request.Columns, name)).ToArray();
                var keyStatus = primary.Length == 0 || primary.Length > 32 || primary.Any(name => !(target[name].Type is "integer" or "bigint" || IsTextValueType(target[name].Type))) ? "unsupported_primary_key"
                    : primary.Any(name => IsTextValueType(target[name].Type) && !target[name].TextKeyCompatible) ? "unsupported_text_collation"
                    : keyIndices.Any(index => index < 0) ? "primary_key_unmapped" : "checked";
                var compareTarget = request.CompareTarget || request.CreateReport;
                if (compareTarget && keyStatus != "checked") return Results.UnprocessableEntity(new { error = keyStatus });
                var script = Path.Combine(Path.GetDirectoryName(inspector)!, "csv_value_check.py");
                if (!File.Exists(script)) return Results.Json(new { error = "csv_inspector_unavailable" }, statusCode: 503);
                using var process = new Process { StartInfo = new ProcessStartInfo(python) { UseShellExecute = false, RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true, StandardOutputEncoding = Encoding.UTF8, StandardErrorEncoding = Encoding.UTF8 } };
                process.StartInfo.ArgumentList.Add(script); process.StartInfo.ArgumentList.Add(path);
                if (!process.Start()) throw new InvalidOperationException("Value checker did not start");
                try
                {
                    var output = process.StandardOutput.ReadToEndAsync(http.RequestAborted);
                    var stderr = process.StandardError.ReadToEndAsync(http.RequestAborted);
                    await JsonSerializer.SerializeAsync(process.StandardInput.BaseStream, new { sha256 = info.Sha256, delimiter = info.Delimiter, headers, columns = mappings, keyStatus, keyIndices, compareTarget, preview = request.Preview, fullDetails = request.CreateReport, expectedRuntime, expectedEngine }, JsonOptions, http.RequestAborted);
                    process.StandardInput.Close();
                    await process.WaitForExitAsync(http.RequestAborted);
                    var text = await output; await stderr;
                    if (process.ExitCode != 0) return Results.Json(new { error = "csv_inspector_unavailable" }, statusCode: 503);
                    using var result = JsonDocument.Parse(text);
                    if (!result.RootElement.GetProperty("ok").GetBoolean())
                    {
                        var errorCode = result.RootElement.GetProperty("error").GetString();
                        return errorCode == "reject_detail_limit_exceeded" ? Results.UnprocessableEntity(new { error = errorCode }) : Results.Conflict(new { error = errorCode });
                    }
                    if (compareTarget)
                    {
                        var (comparison, targetRejections, targetObservations) = await CompareTarget(connectionString, request.Schema, request.Table, primary, selectedConstraintOid, mappings, result.RootElement, request.CreateReport, http.RequestAborted);
                        if (request.CreateReport)
                        {
                            var sourceRejects = result.RootElement.GetProperty("keyCheck").GetProperty("sourceRejectedRows").GetInt32();
                            if (comparison.Excluded != sourceRejects) throw new InvalidOperationException("Inconsistent rejected row accounting");
                            var rejected = sourceRejects + comparison.Conflicting;
                            var exceeded = rejected > request.RejectThreshold!.Value;
                            var rejectionDetails = new List<RejectionDetail>();
                            foreach (var row in result.RootElement.GetProperty("allErrors").EnumerateArray())
                                foreach (var reason in row.GetProperty("reasons").EnumerateArray())
                                    rejectionDetails.Add(new(row.GetProperty("logicalNumber").GetInt32(), reason.GetProperty("reason").GetString()!, reason.GetProperty("source").GetString(), reason.GetProperty("target").GetString()));
                            foreach (var number in result.RootElement.GetProperty("duplicateNumbers").EnumerateArray())
                                rejectionDetails.Add(new(number.GetInt32(), "duplicate_key", null, null));
                            rejectionDetails.AddRange(targetRejections);
                            if (rejectionDetails.Count > 100000) return Results.UnprocessableEntity(new { error = "reject_detail_limit_exceeded" });
                            rejectionDetails.Sort((a, b) => a.LogicalNumber.CompareTo(b.LogicalNumber));
                            if (rejectionDetails.Select(item => item.LogicalNumber).Distinct().Count() != rejected) throw new InvalidOperationException("Inconsistent rejection details");
                            var rejectionBytes = JsonSerializer.SerializeToUtf8Bytes(rejectionDetails, JsonOptions);
                            if (rejectionBytes.Length > 67108864) return Results.UnprocessableEntity(new { error = "reject_detail_limit_exceeded" });
                            var rejectionDigest = Convert.ToHexStringLower(SHA256.HashData(rejectionBytes));
                            var observedRows = new string?[result.RootElement.GetProperty("recordCount").GetInt32()];
                            foreach (var detail in rejectionDetails.Where(item => item.Code != "target_conflict"))
                            {
                                if (detail.LogicalNumber < 1 || detail.LogicalNumber > observedRows.Length) throw new InvalidOperationException("Invalid rejection row");
                                observedRows[detail.LogicalNumber - 1] = "source_rejected";
                            }
                            foreach (var observation in targetObservations)
                            {
                                if (observation.Key < 1 || observation.Key > observedRows.Length || observedRows[observation.Key - 1] is not null) throw new InvalidOperationException("Invalid target observation");
                                observedRows[observation.Key - 1] = observation.Value;
                            }
                            if (observedRows.Any(status => status is null)) throw new InvalidOperationException("Incomplete target observations");
                            var observationBytes = JsonSerializer.SerializeToUtf8Bytes(observedRows, JsonOptions);
                            var observationDigest = Convert.ToHexStringLower(SHA256.HashData(observationBytes));
                            var reportId = Guid.NewGuid();
                            var report = new {
                                id = reportId, version = 1, generatedAtUtc = DateTimeOffset.UtcNow, status = "partial", revisionId = request.RevisionId, runtime = expectedRuntime, engine = expectedEngine,
                                source = new { id = info.Id, sha256 = info.Sha256, delimiter = info.Delimiter, recordCount = result.RootElement.GetProperty("recordCount").GetInt32() },
                                target = new { schema = request.Schema, table = request.Table, primaryKey = string.Join(" + ", primary), primaryKeys = primary, keyColumns = primary, keyKind },
                                configuration = new { columns = request.Columns, rejectThreshold = request.RejectThreshold.Value, conversions, transforms, key = request.Key },
                                mapping = mappings.Select(m => new { source = headers[m.Index], target = m.Name, type = m.Type, conversion = m.Conversion, transform = m.Transform }).ToArray(),
                                values = new { invalidRows = result.RootElement.GetProperty("invalidRows").GetInt32(), errors = result.RootElement.GetProperty("errors").Clone() },
                                key = result.RootElement.GetProperty("keyCheck").Clone(), comparison, targetChecks = comparison.TargetChecks, targetSignature = comparison.TargetSignature,
                                rejectionThreshold = new { limit = request.RejectThreshold.Value, detectedDistinct = rejected, sourceRejected = sourceRejects, targetConflicts = comparison.Conflicting, exceeded },
                                rejectionDetails = new { version = 1, count = rejectionDetails.Count, rejectedRows = rejected, sha256 = rejectionDigest },
                                observations = new { version = 1, count = observedRows.Length, sha256 = observationDigest },
                                findings = ClassifyFindings(comparison, result.RootElement, exceeded),
                                controlCoverage = BuildControlCoverage(request.RevisionId is not null, expectedEngine is not null, expectedRuntime is not null),
                                limitations = new[] { "integer_and_decimal_conversion_feasibility_only", "date_iso_boolean_literals_only", "text_nul_and_varchar_length_only", "comparison_key_integer_or_c_text_only", "target_visibility_depends_on_account", "target_comparison_is_point_in_time", "constraints_defaults_and_schema_compatibility_not_validated", "insert_grants_do_not_establish_full_authorization", "no_approval_or_migration" }
                            };
                            var reportsRoot = Path.Combine(root, "reports");
                            var staging = Path.Combine(reportsRoot, reportId.ToString("N") + ".pending");
                            var published = Path.Combine(reportsRoot, reportId.ToString("N"));
                            try
                            {
                                Directory.CreateDirectory(staging);
                                await File.WriteAllBytesAsync(Path.Combine(staging, "rejections.json"), rejectionBytes, http.RequestAborted);
                                await File.WriteAllBytesAsync(Path.Combine(staging, "observations.json"), observationBytes, http.RequestAborted);
                                await using (var file = new FileStream(Path.Combine(staging, "report.json"), FileMode.CreateNew, FileAccess.Write, FileShare.None, 65536, FileOptions.Asynchronous))
                                {
                                    await JsonSerializer.SerializeAsync(file, report, JsonOptions, http.RequestAborted);
                                    await file.FlushAsync(http.RequestAborted);
                                }
                                Directory.Move(staging, published);
                            }
                            finally { if (Directory.Exists(staging)) Directory.Delete(staging, recursive: true); }
                            return Results.Ok(new { report });
                        }
                        return Results.Ok(new { comparison });
                    }
                    return Results.Ok(result.RootElement.Clone());
                }
                finally { if (!process.HasExited) { process.Kill(entireProcessTree: true); await process.WaitForExitAsync(); } }
            }
            catch (RejectionLimitException) { return Results.UnprocessableEntity(new { error = "reject_detail_limit_exceeded" }); }
            catch (Exception error) when (error is IOException or UnauthorizedAccessException or JsonException or NpgsqlException or System.ComponentModel.Win32Exception or InvalidOperationException or ArgumentException or TimeoutException)
            {
                app.Logger.LogWarning("CSV value check unavailable: {ErrorType}", error.GetType().Name);
                return Results.Json(new { error = "value_check_unavailable" }, statusCode: 503);
            }
        });
    }

    private static async Task<(string Status, byte[]? Bytes)> ReadRejectionDetails(JsonElement report, string directory, CancellationToken token)
    {
        if (!report.TryGetProperty("rejectionDetails", out var details) || details.ValueKind == JsonValueKind.Null) return ("not_available", null);
        try
        {
            if (details.GetProperty("version").GetInt32() != 1) return ("unsupported_version", null);
            var digest = details.GetProperty("sha256").GetString();
            if (digest is null || digest.Length != 64 || !digest.All(Uri.IsHexDigit)) return ("not_available", null);
            var detailPath = Path.Combine(directory, "rejections.json");
            if (!File.Exists(detailPath)) return ("missing", null);
            var size = new FileInfo(detailPath).Length;
            if (size > 67108864) return ("changed", null);
            var bytes = await File.ReadAllBytesAsync(detailPath, token);
            if (bytes.Length != size || !string.Equals(Convert.ToHexStringLower(SHA256.HashData(bytes)), digest, StringComparison.OrdinalIgnoreCase)) return ("changed", null);
            return ("intact", bytes);
        }
        catch (Exception error) when (error is JsonException or InvalidOperationException or FormatException or KeyNotFoundException)
        { return ("not_available", null); }
        catch (Exception error) when (error is IOException or UnauthorizedAccessException)
        { return ("unavailable", null); }
    }

    private static async Task<string> CheckTarget(JsonElement report, string? connectionString, CancellationToken token)
    {
        if (!report.TryGetProperty("targetSignature", out var signature) || signature.ValueKind == JsonValueKind.Null) return "not_available";
        if (signature.GetProperty("version").GetInt32() != 1 || signature.GetProperty("algorithm").GetString() != "sha256") return "unsupported_version";
        var expected = signature.GetProperty("sha256").GetString();
        if (expected is null || expected.Length != 64 || !expected.All(Uri.IsHexDigit)) throw new JsonException("Invalid signature");
        var target = report.GetProperty("target");
        var schema = target.GetProperty("schema").GetString(); var table = target.GetProperty("table").GetString();
        if (string.IsNullOrEmpty(schema) || string.IsNullOrEmpty(table)) throw new JsonException("Invalid target");
        if (string.IsNullOrWhiteSpace(connectionString)) return "not_configured";
        try
        {
            await using var connection = new NpgsqlConnection(connectionString);
            await connection.OpenAsync(token);
            await using var transaction = await connection.BeginTransactionAsync(System.Data.IsolationLevel.RepeatableRead, token);
            await using (var readOnly = new NpgsqlCommand("SET TRANSACTION READ ONLY", connection, transaction)) await readOnly.ExecuteNonQueryAsync(token);
            var current = await TargetSchemaFingerprint.Capture(connection, transaction, schema, table, token);
            if (current is null) return "target_unavailable";
            return string.Equals(expected, current.Sha256, StringComparison.OrdinalIgnoreCase) ? "unchanged" : "changed";
        }
        catch (Exception error) when (error is NpgsqlException or IOException or ArgumentException or TimeoutException or InvalidOperationException)
        {
            return "connection_unavailable";
        }
    }

    private static async Task<string> CheckReportPrivileges(JsonElement report, string? connectionString, CancellationToken token)
    {
        if (!report.TryGetProperty("targetChecks", out var checks) || checks.ValueKind != JsonValueKind.Object
            || !report.TryGetProperty("mapping", out var mapping) || mapping.ValueKind != JsonValueKind.Array) return "not_available";
        try
        {
            var targets = mapping.EnumerateArray().Select(item => item.GetProperty("target").GetString() ?? "").ToArray();
            if (targets.Length is < 1 or > 50 || targets.Any(string.IsNullOrEmpty) || targets.Distinct(StringComparer.Ordinal).Count() != targets.Length) return "not_available";
            var previousSelect = checks.GetProperty("canSelect").GetBoolean();
            var previousInsert = checks.GetProperty("canInsert").GetBoolean();
            var previousDenied = checks.GetProperty("mappedColumnsWithoutInsert").EnumerateArray().Select(item => item.GetString() ?? "").ToHashSet(StringComparer.Ordinal);
            if (previousDenied.Any(name => !targets.Contains(name, StringComparer.Ordinal))) return "not_available";
            var target = report.GetProperty("target");
            var schema = target.GetProperty("schema").GetString(); var table = target.GetProperty("table").GetString();
            if (string.IsNullOrWhiteSpace(schema) || string.IsNullOrWhiteSpace(table)) return "not_available";
            if (string.IsNullOrWhiteSpace(connectionString)) return "unavailable";
            await using var connection = new NpgsqlConnection(connectionString);
            await connection.OpenAsync(token);
            const string sql = """
                SELECT pg_catalog.has_schema_privilege(n.oid, 'USAGE'), pg_catalog.has_table_privilege(c.oid, 'SELECT'),
                       pg_catalog.has_table_privilege(c.oid, 'INSERT'), a.attname,
                       pg_catalog.has_column_privilege(c.oid, a.attnum, 'INSERT')
                FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
                JOIN pg_catalog.pg_attribute a ON a.attrelid = c.oid
                WHERE n.nspname = @schema AND c.relname = @table AND c.relkind = 'r'
                  AND a.attnum > 0 AND NOT a.attisdropped AND a.attname = ANY(@columns)
                """;
            await using var command = new NpgsqlCommand(sql, connection) { CommandTimeout = 10 };
            command.Parameters.AddWithValue("schema", schema); command.Parameters.AddWithValue("table", table); command.Parameters.AddWithValue("columns", targets);
            await using var reader = await command.ExecuteReaderAsync(token);
            var found = new HashSet<string>(StringComparer.Ordinal); var denied = new HashSet<string>(StringComparer.Ordinal);
            bool? usage = null, select = null, insert = null;
            while (await reader.ReadAsync(token))
            {
                usage = reader.GetBoolean(0); select = reader.GetBoolean(1); insert = reader.GetBoolean(2);
                var name = reader.GetString(3); found.Add(name); if (!reader.GetBoolean(4)) denied.Add(name);
            }
            if (found.Count != targets.Length || usage is null || select is null || insert is null) return "target_unavailable";
            return usage.Value && select.Value == previousSelect && insert.Value == previousInsert && denied.SetEquals(previousDenied) ? "unchanged" : "changed";
        }
        catch (Exception error) when (error is JsonException or InvalidOperationException or FormatException or KeyNotFoundException)
        { return "not_available"; }
        catch (Exception error) when (error is NpgsqlException or IOException or ArgumentException or TimeoutException)
        { return "unavailable"; }
    }

    private static async Task<string> CheckReportSource(string root, JsonElement report, CancellationToken token)
    {
        var source = report.GetProperty("source");
        var sourceId = source.GetProperty("id").GetGuid();
        var expected = source.GetProperty("sha256").GetString();
        var delimiter = source.GetProperty("delimiter").GetString();
        var recordCount = source.GetProperty("recordCount").GetInt32();
        if (sourceId == Guid.Empty || expected is null || expected.Length != 64 || !expected.All(Uri.IsHexDigit) || delimiter is not ("," or ";") || recordCount < 0)
            throw new JsonException("Invalid source reference");
        var directory = Path.Combine(root, sourceId.ToString("N"));
        var path = Path.Combine(directory, "source.csv"); var metadata = Path.Combine(directory, "metadata.json");
        try
        {
            var info = JsonSerializer.Deserialize<SourceInfo>(await File.ReadAllTextAsync(metadata, token), JsonOptions);
            if (info is null || info.Id != sourceId || !string.Equals(info.Sha256, expected, StringComparison.OrdinalIgnoreCase)
                || info.Delimiter != delimiter || info.Inspection.GetProperty("recordCount").GetInt32() != recordCount) return "changed";
            await using var stream = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read, 65536, FileOptions.Asynchronous);
            if (stream.Length != info.SizeBytes || stream.Length > MaxFileBytes) return "changed";
            var digest = Convert.ToHexStringLower(await SHA256.HashDataAsync(stream, token));
            return stream.Length == info.SizeBytes && string.Equals(digest, expected, StringComparison.OrdinalIgnoreCase) ? "intact" : "changed";
        }
        catch (FileNotFoundException) { return "missing"; }
        catch (DirectoryNotFoundException) { return "missing"; }
        catch (Exception error) when (error is IOException or UnauthorizedAccessException or JsonException or InvalidOperationException or FormatException or KeyNotFoundException)
        {
            return "unavailable";
        }
    }

    private static bool IsTextValueType(string type)
    {
        if (type == "text") return true;
        const string prefix = "character varying(";
        return type.StartsWith(prefix, StringComparison.Ordinal) && type.EndsWith(')')
            && int.TryParse(type.AsSpan(prefix.Length, type.Length - prefix.Length - 1), System.Globalization.NumberStyles.None, System.Globalization.CultureInfo.InvariantCulture, out var length)
            && length is > 0 and <= 10_485_760;
    }

    private static bool IsNumericValueType(string type)
    {
        var match = System.Text.RegularExpressions.Regex.Match(type, @"\Anumeric\(([0-9]+),([0-9]+)\)\z", System.Text.RegularExpressions.RegexOptions.CultureInvariant);
        return match.Success && int.TryParse(match.Groups[1].Value, out var precision) && int.TryParse(match.Groups[2].Value, out var scale)
            && precision is >= 1 and <= 18 && scale is >= 0 and <= 6 && scale <= precision;
    }

    private static bool IsSupportedValueType(string type) => type is "integer" or "bigint" or "date" or "boolean" || IsTextValueType(type) || IsNumericValueType(type);

    private static async Task<(TargetComparison Comparison, List<RejectionDetail> Rejections, Dictionary<int, string> Observations)> CompareTarget(string connectionString, string schema, string table, string[] keys, long selectedConstraintOid, List<ValueMapping> mappings, JsonElement result, bool captureSignature, CancellationToken token)
    {
        var candidates = result.GetProperty("candidates").EnumerateArray().Select(e => e.Clone()).ToArray();
        var keyPositions = keys.Select(key => mappings.FindIndex(mapping => mapping.Name == key)).ToArray();
        if (keyPositions.Any(position => position < 0)) throw new InvalidOperationException("Primary key mapping missing");
        var textKeys = keyPositions.Select(position => IsTextValueType(mappings[position].Type)).ToArray();
        JsonElement Part(JsonElement row, int index) => keys.Length == 1 ? row.GetProperty("key") : row.GetProperty("key")[index];
        string SourceKey(JsonElement row) => JsonSerializer.Serialize(keys.Select((_, index) => textKeys[index] ? (object)Part(row, index).GetString()! : Part(row, index).GetInt64()).ToArray(), JsonOptions);
        var quote = new NpgsqlCommandBuilder();
        // Text preserves PostgreSQL special values such as date infinity and numeric NaN.
        var fields = string.Join(", ", mappings.Select(mapping => "t." + quote.QuoteIdentifier(mapping.Name) + (mapping.Type == "date" || IsNumericValueType(mapping.Type) ? "::text" : "")));
        var parameters = string.Join(", ", keys.Select((_, index) => $"@key{index}"));
        var aliases = string.Join(", ", keys.Select((_, index) => $"k{index}"));
        var predicates = string.Join(" AND ", keys.Select((key, index) => $"t.{quote.QuoteIdentifier(key)} = incoming.k{index}"));
        var sql = $"SELECT {fields} FROM {quote.QuoteIdentifier(schema)}.{quote.QuoteIdentifier(table)} AS t JOIN unnest({parameters}) AS incoming({aliases}) ON {predicates}";
        var absent = 0; var conforming = 0; var conflicting = 0;
        var examples = new List<object>();
        var targetRejections = new List<RejectionDetail>();
        var targetObservations = new Dictionary<int, string>();
        await using var connection = new NpgsqlConnection(connectionString);
        await connection.OpenAsync(token);
        await using var transaction = await connection.BeginTransactionAsync(System.Data.IsolationLevel.RepeatableRead, token);
        await using (var readOnly = new NpgsqlCommand("SET TRANSACTION READ ONLY", connection, transaction)) await readOnly.ExecuteNonQueryAsync(token);
        var targetChecks = await InspectTarget(connection, transaction, schema, table, selectedConstraintOid, mappings, token);
        var targetSignature = captureSignature ? await TargetSchemaFingerprint.Capture(connection, transaction, schema, table, token) : null;
        if (captureSignature && targetSignature is null) throw new InvalidOperationException("Target signature unavailable");
        await using (var dateStyle = new NpgsqlCommand("SET LOCAL DateStyle TO 'ISO, YMD'", connection, transaction)) await dateStyle.ExecuteNonQueryAsync(token);
        foreach (var batch in candidates.Chunk(500))
        {
            var found = new Dictionary<string, object?[]>(StringComparer.Ordinal);
            await using (var command = new NpgsqlCommand(sql, connection, transaction) { CommandTimeout = 30 })
            {
                for (var index = 0; index < keys.Length; index++)
                {
                    var component = index;
                    command.Parameters.AddWithValue($"key{index}", textKeys[index]
                        ? (object)batch.Select(row => Part(row, component).GetString()!).ToArray()
                        : batch.Select(row => Part(row, component).GetInt64()).ToArray());
                }
                await using var reader = await command.ExecuteReaderAsync(token);
                while (await reader.ReadAsync(token))
                {
                    var values = new object?[mappings.Count];
                    for (var index = 0; index < values.Length; index++) values[index] = reader.IsDBNull(index) ? null : reader.GetValue(index);
                    var targetKey = JsonSerializer.Serialize(keyPositions.Select((position, index) => textKeys[index] ? values[position]! : (object)Convert.ToInt64(values[position])).ToArray(), JsonOptions);
                    found.Add(targetKey, values);
                }
            }
            foreach (var row in batch)
            {
                var number = row.GetProperty("logicalNumber").GetInt32();
                string status;
                var differingColumns = new List<string>();
                var sourceKey = SourceKey(row);
                if (!found.TryGetValue(sourceKey, out var actual)) { absent++; status = "absent"; }
                else
                {
                    var expected = row.GetProperty("values");
                    for (var index = 0; index < mappings.Count; index++)
                    {
                        if (actual[index] is null || expected[index].ValueKind == JsonValueKind.Null)
                        {
                            if (actual[index] is not null || expected[index].ValueKind != JsonValueKind.Null) differingColumns.Add(mappings[index].Name);
                            continue;
                        }
                        var matches = mappings[index].Type switch {
                            "date" => string.Equals((string)actual[index]!, expected[index].GetString(), StringComparison.Ordinal),
                            "boolean" => (bool)actual[index]! == expected[index].GetBoolean(),
                            _ when IsNumericValueType(mappings[index].Type) => decimal.TryParse((string)actual[index]!, System.Globalization.NumberStyles.AllowLeadingSign | System.Globalization.NumberStyles.AllowDecimalPoint, System.Globalization.CultureInfo.InvariantCulture, out var actualDecimal)
                                && decimal.TryParse(expected[index].GetString(), System.Globalization.NumberStyles.AllowLeadingSign | System.Globalization.NumberStyles.AllowDecimalPoint, System.Globalization.CultureInfo.InvariantCulture, out var expectedDecimal) && actualDecimal == expectedDecimal,
                            _ when IsTextValueType(mappings[index].Type) => string.Equals((string)actual[index]!, expected[index].GetString(), StringComparison.Ordinal),
                            _ => Convert.ToInt64(actual[index]) == expected[index].GetInt64()
                        };
                        if (!matches) differingColumns.Add(mappings[index].Name);
                    }
                    if (differingColumns.Count == 0) { conforming++; status = "conforming"; } else { conflicting++; status = "conflicting"; if (captureSignature) foreach (var column in differingColumns) { if (targetRejections.Count >= 100000) throw new RejectionLimitException(); targetRejections.Add(new(number, "target_conflict", null, column)); } }
                }
                if (examples.Count < 50) examples.Add(new { logicalNumber = number, status, differingColumns });
                if (captureSignature && !targetObservations.TryAdd(number, status)) throw new InvalidOperationException("Duplicate target observation");
            }
        }
        return (new TargetComparison(candidates.Length, result.GetProperty("recordCount").GetInt32() - candidates.Length, absent, conforming, conflicting, examples, targetChecks, targetSignature), targetRejections, targetObservations);
    }

    private static async Task<TargetChecks> InspectTarget(NpgsqlConnection connection, NpgsqlTransaction transaction, string schema, string table, long selectedConstraintOid, List<ValueMapping> mappings, CancellationToken token)
    {
        const string query = """
            SELECT pg_catalog.has_table_privilege(c.oid, 'SELECT'), pg_catalog.has_table_privilege(c.oid, 'INSERT'),
                   c.relrowsecurity, pg_catalog.row_security_active(c.oid), c.relispartition,
                   EXISTS (SELECT 1 FROM pg_catalog.pg_constraint x WHERE x.conrelid = c.oid AND x.contype = 'c'),
                   EXISTS (SELECT 1 FROM pg_catalog.pg_constraint x WHERE x.conrelid = c.oid AND x.contype = 'f'),
                   EXISTS (SELECT 1 FROM pg_catalog.pg_constraint x WHERE x.conrelid = c.oid AND x.contype IN ('p', 'u') AND x.oid::bigint <> @selectedConstraintOid),
                   EXISTS (SELECT 1 FROM pg_catalog.pg_trigger x WHERE x.tgrelid = c.oid AND NOT x.tgisinternal),
                   EXISTS (SELECT 1 FROM pg_catalog.pg_rewrite x WHERE x.ev_class = c.oid AND x.rulename <> '_RETURN'),
                   a.attname, a.attnotnull, a.atthasdef, a.attgenerated <> '' OR a.attidentity <> '',
                   pg_catalog.has_column_privilege(c.oid, a.attnum, 'INSERT'),
                   EXISTS (SELECT 1 FROM pg_catalog.pg_index i WHERE i.indrelid = c.oid AND i.indisunique AND NOT i.indisprimary
                           AND NOT EXISTS (SELECT 1 FROM pg_catalog.pg_constraint x WHERE x.conindid = i.indexrelid AND x.contype IN ('p', 'u')))
            FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
            JOIN pg_catalog.pg_attribute a ON a.attrelid = c.oid
            WHERE n.nspname = @schema AND c.relname = @table AND c.relkind = 'r'
              AND a.attnum > 0 AND NOT a.attisdropped
              AND pg_catalog.has_schema_privilege(n.oid, 'USAGE') AND pg_catalog.has_table_privilege(c.oid, 'SELECT')
            ORDER BY a.attnum
            """;
        await using var command = new NpgsqlCommand(query, connection, transaction) { CommandTimeout = 10 };
        command.Parameters.AddWithValue("schema", schema); command.Parameters.AddWithValue("table", table);
        command.Parameters.AddWithValue("selectedConstraintOid", selectedConstraintOid);
        await using var reader = await command.ExecuteReaderAsync(token);
        bool? select = null; bool insert = false, rowSecurity = false, rowSecurityActive = false, partition = false;
        bool checks = false, foreignKeys = false, unique = false, triggers = false, rules = false, standaloneUniqueIndexes = false;
        var missing = new List<string>(); var defaults = new List<string>(); var generated = new List<string>(); var noInsert = new List<string>();
        while (await reader.ReadAsync(token))
        {
            select = reader.GetBoolean(0); insert = reader.GetBoolean(1); rowSecurity = reader.GetBoolean(2); rowSecurityActive = reader.GetBoolean(3); partition = reader.GetBoolean(4);
            checks = reader.GetBoolean(5); foreignKeys = reader.GetBoolean(6); unique = reader.GetBoolean(7); triggers = reader.GetBoolean(8); rules = reader.GetBoolean(9);
            standaloneUniqueIndexes = reader.GetBoolean(15);
            var name = reader.GetString(10); var notNull = reader.GetBoolean(11); var hasDefault = reader.GetBoolean(12); var isGenerated = reader.GetBoolean(13);
            if (mappings.Any(mapping => string.Equals(mapping.Name, name, StringComparison.Ordinal)))
            {
                if (!reader.GetBoolean(14)) noInsert.Add(name);
                continue;
            }
            if (isGenerated) generated.Add(name);
            else if (hasDefault) defaults.Add(name);
            else if (notNull) missing.Add(name);
        }
        if (select is null) throw new InvalidOperationException("Target metadata unavailable");
        return new TargetChecks(select.Value, insert, rowSecurity, rowSecurityActive, checks, foreignKeys, unique, triggers, rules, partition, missing, defaults, generated, noInsert, standaloneUniqueIndexes);
    }

    private static object BuildControlCoverage(bool linkedRevision, bool engineRecorded, bool runtimeRecorded)
    {
        var controls = new List<ControlCoverage>
        {
            new("source_integrity", "Source et lecture", "performed", "Empreinte de la source vérifiée et fichier lu pour les contrôles de cette simulation."),
            new("revision", "Révision associée", linkedRevision ? "performed" : "not_established", linkedRevision ? "La configuration correspond à la révision indiquée." : "Ce rapport n'est pas lié à une révision enregistrée."),
            new("engine", "Fichiers du moteur Python", engineRecorded ? "performed" : "not_established", engineRecorded ? "Empreintes des fichiers vérifiées pour cette simulation." : "Empreintes non associées à une révision pour ce rapport."),
            new("runtime", "Versions Python et Unicode", runtimeRecorded ? "performed" : "not_established", runtimeRecorded ? "Versions contrôlées pour la lecture et les règles de simulation." : "Versions nécessaires non établies."),
            new("values_and_keys", "Valeurs, clés et doublons", "partial", "Contrôles effectués pour les types et règles pris en charge ; les autres règles et types ne sont pas qualifiés."),
            new("target_comparison", "Comparaison avec la cible", "partial", "Lecture ponctuelle des colonnes mappées, limitée à la visibilité du compte et aux clés prises en charge."),
            new("rejects_and_threshold", "Rejets constatés et seuil", "partial", "Détails et seuil établis pour les seuls contrôles effectués ; d'autres rejets peuvent apparaître."),
            new("target_structure", "Structure et droits de la cible", "partial", "Métadonnées, certains droits et empreinte partielle examinés ; droits complets, stabilité et signature pertinente ne sont pas établis."),
            new("constraints", "Contraintes et effets de la cible", "not_established", "Les effets des contraintes, défauts, politiques et autres mécanismes ne sont pas tous validés."),
            new("execution_preconditions", "Conditions d'exécution et approbation", "not_established", "Le protocole d'exécution, la réservation et les contrôles nécessaires à l'approbation ne sont pas intégrés à ce parcours.")
        };
        return new { version = 1, approvalEligibility = "not_established", controls };
    }

    private static object ClassifyFindings(TargetComparison comparison, JsonElement values, bool thresholdExceeded)
    {
        var checks = comparison.TargetChecks;
        var blocking = new List<ReportFinding>(); var review = new List<ReportFinding>();
        if (thresholdExceeded) blocking.Add(new("reject_threshold_exceeded", "Les rejets distincts constatés dépassent le seuil configuré."));
        foreach (var name in checks.MissingRequiredColumns) blocking.Add(new("required_column_unmapped", $"La colonne obligatoire « {name} » n’est pas mappée et n’a pas de défaut."));
        foreach (var name in checks.MappedColumnsWithoutInsert) blocking.Add(new("mapped_column_insert_denied", $"Le compte ne dispose pas du droit INSERT sur la colonne mappée « {name} »."));
        if (checks.HasForeignKeys) blocking.Add(new("foreign_keys_out_of_scope", "La table possède des clés étrangères, exclues du périmètre MVP."));
        if (checks.HasUserTriggers) blocking.Add(new("user_triggers_out_of_scope", "La table possède des déclencheurs utilisateur, exclus du périmètre MVP."));
        if (checks.HasRewriteRules) blocking.Add(new("rewrite_rules_out_of_scope", "La table possède des règles de réécriture, exclues du périmètre MVP."));
        if (checks.IsPartition) blocking.Add(new("partition_out_of_scope", "La table est une partition, exclue du périmètre MVP."));
        foreach (var name in checks.DefaultsToReview) review.Add(new("default_unverified", $"Le défaut de la colonne non mappée « {name} » doit être examiné."));
        foreach (var name in checks.GeneratedToReview) review.Add(new("generation_unverified", $"La génération ou l’identité de « {name} » doit être examinée."));
        if (checks.HasCheckConstraints) review.Add(new("check_constraints_unverified", "Les contraintes CHECK présentes ne sont pas évaluées."));
        if (checks.HasAdditionalUniqueConstraints) review.Add(new("unique_constraints_unverified", "Les contraintes d’unicité supplémentaires ne sont pas évaluées."));
        if (checks.HasStandaloneUniqueIndexes) review.Add(new("unique_indexes_unverified", "Des index uniques supplémentaires existent ; leurs effets, y compris les index partiels ou d’expression, ne sont pas évalués."));
        if (checks.RowSecurityEnabled) review.Add(new("row_security_unverified", "La sécurité des lignes et ses effets sur la visibilité et l’insertion doivent être examinés."));
        if (values.GetProperty("invalidRows").GetInt32() > 0) review.Add(new("invalid_values", "Des valeurs sont invalides dans les contrôles effectués."));
        if (values.GetProperty("keyCheck").GetProperty("duplicateRows").GetInt32() > 0) review.Add(new("duplicate_keys", "Des clés sont dupliquées dans la source."));
        if (comparison.Conflicting > 0) review.Add(new("target_conflicts", "Des lignes divergent de la cible visible."));
        review.Add(new("simulation_incomplete", "La signature de la cible, les autres contraintes et les règles de migration ne sont pas validées ; d’autres rejets peuvent apparaître."));
        return new { blocking, review };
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
