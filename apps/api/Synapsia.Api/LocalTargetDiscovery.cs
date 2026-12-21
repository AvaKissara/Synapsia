using Npgsql;

namespace Synapsia.Api;

// Metadata discovery for the explicitly configured local synthetic target.
public static class LocalTargetDiscovery
{
    private sealed record Column(string Name, string Type, bool Nullable, bool Generated, bool HasDefault);
    private sealed record Key(string Name, string Kind, string[] Columns, bool Admissible);
    private sealed record Table(string Schema, string Name, List<Column> Columns, List<Key> Keys);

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
                var count = 0;
                await using (var reader = await command.ExecuteReaderAsync(http.RequestAborted))
                {
                    while (await reader.ReadAsync(http.RequestAborted))
                    {
                        if (++count > 5000) return Results.Json(new { error = "target_schema_too_large" }, statusCode: 422);
                        var schema = reader.GetString(0); var name = reader.GetString(1);
                        if (tables.Count == 0 || tables[^1].Schema != schema || tables[^1].Name != name)
                            tables.Add(new Table(schema, name, [], []));
                        tables[^1].Columns.Add(new Column(reader.GetString(2), reader.GetString(3), reader.GetBoolean(4), reader.GetBoolean(5), reader.GetBoolean(6)));
                    }
                }
                const string keySql = """
                    SELECT n.nspname, c.relname, p.conname, p.contype::text,
                           pg_catalog.array_agg(a.attname::text ORDER BY k.position),
                           NOT p.condeferrable AND p.convalidated AND i.indisvalid AND i.indisready AND i.indisunique
                           AND pg_catalog.count(*) BETWEEN 1 AND 32
                           AND pg_catalog.bool_and(COALESCE(a.attnotnull AND a.attgenerated = '' AND a.attidentity = '' AND
                               (a.atttypid IN ('pg_catalog.int4'::regtype, 'pg_catalog.int8'::regtype) OR
                                ((a.atttypid = 'pg_catalog.text'::regtype OR (a.atttypid = 'pg_catalog.varchar'::regtype AND a.atttypmod BETWEEN 5 AND 10485764))
                                 AND a.attcollation = col.oid AND cn.nspname = 'pg_catalog' AND col.collname = 'C'
                                 AND col.collisdeterministic AND pg_catalog.current_setting('server_encoding') = 'UTF8')), false))
                    FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
                    JOIN pg_catalog.pg_constraint p ON p.conrelid = c.oid AND p.contype IN ('p', 'u')
                    JOIN pg_catalog.pg_index i ON i.indexrelid = p.conindid
                    CROSS JOIN LATERAL pg_catalog.unnest(p.conkey) WITH ORDINALITY AS k(attnum, position)
                    JOIN pg_catalog.pg_attribute a ON a.attrelid = c.oid AND a.attnum = k.attnum
                    LEFT JOIN pg_catalog.pg_collation col ON col.oid = i.indcollation[(k.position - 1)::integer]
                    LEFT JOIN pg_catalog.pg_namespace cn ON cn.oid = col.collnamespace
                    WHERE c.relkind = 'r' AND n.nspname <> 'information_schema' AND n.nspname !~ '^pg_'
                      AND pg_catalog.has_schema_privilege(n.oid, 'USAGE') AND pg_catalog.has_table_privilege(c.oid, 'SELECT')
                    GROUP BY n.nspname, c.relname, p.oid, p.conname, p.contype, p.condeferrable, p.convalidated, i.indisvalid, i.indisready, i.indisunique
                    ORDER BY n.nspname, c.relname, p.conname LIMIT 5001
                    """;
                await using var keyCommand = new NpgsqlCommand(keySql, connection, transaction) { CommandTimeout = 10 };
                await using var keyReader = await keyCommand.ExecuteReaderAsync(http.RequestAborted);
                var byTable = tables.ToDictionary(item => (item.Schema, item.Name)); count = 0;
                while (await keyReader.ReadAsync(http.RequestAborted))
                {
                    if (++count > 5000) return Results.Json(new { error = "target_schema_too_large" }, statusCode: 422);
                    if (byTable.TryGetValue((keyReader.GetString(0), keyReader.GetString(1)), out var table))
                        table.Keys.Add(new Key(keyReader.GetString(2), keyReader.GetString(3) == "p" ? "primary" : "unique", keyReader.GetFieldValue<string[]>(4), keyReader.GetBoolean(5)));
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
