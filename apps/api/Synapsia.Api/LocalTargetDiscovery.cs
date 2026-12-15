using Npgsql;

namespace Synapsia.Api;

// Metadata discovery for the explicitly configured local synthetic target.
public static class LocalTargetDiscovery
{
    private sealed record Column(string Name, string Type, bool Nullable, bool Generated, bool HasDefault);
    private sealed record Table(string Schema, string Name, List<Column> Columns);

    public static void Map(WebApplication app)
    {
        app.MapGet("/api/local/target/tables", async (HttpContext http) =>
        {
            if (!LocalCsvImport.IsLocal(http)) return Results.StatusCode(403);
            var connectionString = app.Configuration["LocalTarget:ConnectionString"];
            if (string.IsNullOrWhiteSpace(connectionString))
                return Results.Json(new { error = "target_not_configured" }, statusCode: 503);
            try
            {
                await using var connection = new NpgsqlConnection(connectionString);
                await connection.OpenAsync(http.RequestAborted);
                await using var transaction = await connection.BeginTransactionAsync(http.RequestAborted);
                await using (var readOnly = new NpgsqlCommand("SET TRANSACTION READ ONLY", connection, transaction))
                    await readOnly.ExecuteNonQueryAsync(http.RequestAborted);
                const string sql = """
                    SELECT n.nspname, c.relname, a.attname,
                           pg_catalog.format_type(a.atttypid, a.atttypmod),
                           NOT a.attnotnull, a.attgenerated <> '' OR a.attidentity <> '', a.atthasdef
                    FROM pg_catalog.pg_class c
                    JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
                    JOIN pg_catalog.pg_attribute a ON a.attrelid = c.oid
                    WHERE c.relkind = 'r' AND a.attnum > 0 AND NOT a.attisdropped
                      AND n.nspname <> 'information_schema' AND n.nspname !~ '^pg_'
                      AND pg_catalog.has_schema_privilege(n.oid, 'USAGE')
                      AND pg_catalog.has_table_privilege(c.oid, 'SELECT')
                    ORDER BY n.nspname, c.relname, a.attnum
                    LIMIT 5001
                    """;
                var tables = new List<Table>();
                await using var command = new NpgsqlCommand(sql, connection, transaction);
                command.CommandTimeout = 10;
                await using var reader = await command.ExecuteReaderAsync(http.RequestAborted);
                var count = 0;
                while (await reader.ReadAsync(http.RequestAborted))
                {
                    if (++count > 5000) return Results.Json(new { error = "target_schema_too_large" }, statusCode: 422);
                    var schema = reader.GetString(0); var name = reader.GetString(1);
                    if (tables.Count == 0 || tables[^1].Schema != schema || tables[^1].Name != name)
                        tables.Add(new Table(schema, name, []));
                    tables[^1].Columns.Add(new Column(reader.GetString(2), reader.GetString(3), reader.GetBoolean(4), reader.GetBoolean(5), reader.GetBoolean(6)));
                }
                return Results.Ok(new { tables });
            }
            catch (Exception error) when (error is NpgsqlException or System.IO.IOException or ArgumentException or TimeoutException)
            {
                app.Logger.LogWarning("Target metadata unavailable: {ErrorType}", error.GetType().Name);
                return Results.Json(new { error = "target_unavailable" }, statusCode: 503);
            }
        });
    }
}
