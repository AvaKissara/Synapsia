using System.Security.Cryptography;
using System.Text;
using Npgsql;

namespace Synapsia.Api;

// Versioned experimental fingerprint. This is not a DDL lock or migration authorization.
public static class TargetSchemaFingerprint
{
    public sealed record Signature(int Version, string Algorithm, string Sha256);

    public static async Task<Signature?> Capture(NpgsqlConnection connection, NpgsqlTransaction transaction, string schema, string table, CancellationToken token)
    {
        // Deparsing expressions must not depend on the caller's search_path.
        await using (var setup = new NpgsqlCommand("SET LOCAL search_path TO pg_catalog", connection, transaction))
            await setup.ExecuteNonQueryAsync(token);
        const string sql = """
            SELECT pg_catalog.jsonb_build_object(
              'database', pg_catalog.current_database(), 'database_oid', (SELECT d.oid::bigint FROM pg_catalog.pg_database d WHERE d.datname = pg_catalog.current_database()),
              'role', current_user, 'schema', n.nspname, 'table', c.relname, 'table_oid', c.oid::bigint,
              'kind', c.relkind, 'partition', c.relispartition, 'row_security', c.relrowsecurity, 'force_row_security', c.relforcerowsecurity,
              'columns', COALESCE((SELECT pg_catalog.jsonb_agg(pg_catalog.jsonb_build_array(
                  a.attnum, a.attname, pg_catalog.format_type(a.atttypid, a.atttypmod), a.attnotnull, a.attidentity, a.attgenerated,
                  pg_catalog.pg_get_expr(d.adbin, d.adrelid), cn.nspname, coll.collname, coll.collprovider, coll.collisdeterministic, coll.collversion
                ) ORDER BY a.attnum)
                FROM pg_catalog.pg_attribute a LEFT JOIN pg_catalog.pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum
                LEFT JOIN pg_catalog.pg_collation coll ON coll.oid = a.attcollation LEFT JOIN pg_catalog.pg_namespace cn ON cn.oid = coll.collnamespace
                WHERE a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped), '[]'::jsonb),
              'constraints', COALESCE((SELECT pg_catalog.jsonb_agg(pg_catalog.jsonb_build_array(x.conname, x.contype, x.condeferrable, x.condeferred, x.convalidated, pg_catalog.pg_get_constraintdef(x.oid, false)) ORDER BY x.conname COLLATE "C", x.oid)
                FROM pg_catalog.pg_constraint x WHERE x.conrelid = c.oid), '[]'::jsonb),
              'indexes', COALESCE((SELECT pg_catalog.jsonb_agg(pg_catalog.jsonb_build_array(i.relname, x.indisunique, x.indisprimary, x.indisvalid, pg_catalog.pg_get_indexdef(x.indexrelid)) ORDER BY i.relname COLLATE "C", i.oid)
                FROM pg_catalog.pg_index x JOIN pg_catalog.pg_class i ON i.oid = x.indexrelid WHERE x.indrelid = c.oid), '[]'::jsonb),
              'triggers', COALESCE((SELECT pg_catalog.jsonb_agg(pg_catalog.jsonb_build_array(t.tgname, t.tgenabled, pg_catalog.pg_get_triggerdef(t.oid, false)) ORDER BY t.tgname COLLATE "C", t.oid)
                FROM pg_catalog.pg_trigger t WHERE t.tgrelid = c.oid AND NOT t.tgisinternal), '[]'::jsonb),
              'rules', COALESCE((SELECT pg_catalog.jsonb_agg(pg_catalog.jsonb_build_array(r.rulename, r.ev_enabled, pg_catalog.pg_get_ruledef(r.oid, false)) ORDER BY r.rulename COLLATE "C", r.oid)
                FROM pg_catalog.pg_rewrite r WHERE r.ev_class = c.oid), '[]'::jsonb),
              'policies', COALESCE((SELECT pg_catalog.jsonb_agg(pg_catalog.jsonb_build_array(p.polname, p.polcmd, p.polpermissive, p.polroles::text,
                  pg_catalog.pg_get_expr(p.polqual, p.polrelid), pg_catalog.pg_get_expr(p.polwithcheck, p.polrelid)) ORDER BY p.polname COLLATE "C", p.oid)
                FROM pg_catalog.pg_policy p WHERE p.polrelid = c.oid), '[]'::jsonb)
            )::text
            FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = @schema AND c.relname = @table AND c.relkind = 'r'
              AND pg_catalog.has_schema_privilege(n.oid, 'USAGE') AND pg_catalog.has_table_privilege(c.oid, 'SELECT')
            """;
        await using var command = new NpgsqlCommand(sql, connection, transaction) { CommandTimeout = 10 };
        command.Parameters.AddWithValue("schema", schema); command.Parameters.AddWithValue("table", table);
        var metadata = (string?)await command.ExecuteScalarAsync(token);
        if (metadata is null) return null;
        var builder = new NpgsqlConnectionStringBuilder(connection.ConnectionString);
        // Only non-secret connection identity is included; passwords and connection strings never leave the server.
        var payload = System.Text.Json.JsonSerializer.Serialize(new { version = 1, host = builder.Host, port = builder.Port, metadata });
        return new Signature(1, "sha256", Convert.ToHexStringLower(SHA256.HashData(Encoding.UTF8.GetBytes(payload))));
    }
}
