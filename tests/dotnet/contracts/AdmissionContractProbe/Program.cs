using System.Text.Json;
using Json.Schema;

if (args.Length != 2)
{
    Console.Error.WriteLine("Usage: AdmissionContractProbe <schema.json> <cases.json>");
    return 2;
}

try
{
    var schema = JsonSchema.FromText(File.ReadAllText(args[0]));
    using var cases = JsonDocument.Parse(File.ReadAllText(args[1]));
    var failures = 0;
    var count = 0;
    foreach (var testCase in cases.RootElement.EnumerateArray())
    {
        count++;
        var name = testCase.GetProperty("name").GetString();
        var expected = testCase.GetProperty("valid").GetBoolean();
        var actual = schema.Evaluate(testCase.GetProperty("value")).IsValid;
        if (actual != expected)
        {
            failures++;
            Console.Error.WriteLine($"DIVERGENCE {name} : attendu={expected}, observé={actual}");
        }
        else
        {
            Console.WriteLine($"OK {name}");
        }
    }

    // Test the actual values after parsing and evaluation, not only the schema verdict.
    var composed = "\u00e9";
    var decomposed = "e\u0301";
    using var unicode = JsonDocument.Parse("{\"a\":\"\\u00e9\",\"b\":\"e\\u0301\"}");
    var left = unicode.RootElement.GetProperty("a").GetString();
    var right = unicode.RootElement.GetProperty("b").GetString();
    if (left != composed || right != decomposed || left == right)
    {
        Console.Error.WriteLine("DIVERGENCE : formes Unicode après lecture");
        return 1;
    }
    Console.WriteLine("OK formes Unicode distinctes après lecture JSON");

    if (count == 0)
    {
        Console.Error.WriteLine("ÉCHEC : aucun cas fourni.");
        return 2;
    }

    Console.WriteLine($"{count - failures}/{count} cas conformes aux verdicts attendus.");
    Console.WriteLine("Essai structurel expérimental ; contrats interlangages non qualifiés.");
    return failures == 0 ? 0 : 1;
}
catch (Exception error) when (error is IOException or UnauthorizedAccessException or JsonException or InvalidOperationException or KeyNotFoundException or ArgumentException)
{
    Console.Error.WriteLine($"ÉCHEC / NON CONCLUANT : {error.Message}");
    return 2;
}
