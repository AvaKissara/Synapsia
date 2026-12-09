// Exécuter avec Node.js 24 et Ajv 8, sans coercition ou modification des données.
const fs = require("node:fs");
const path = require("node:path");
const Ajv2020 = require("ajv/dist/2020");

try {
  const root: string = path.resolve(__dirname, "../..");
  const schema = JSON.parse(fs.readFileSync(path.join(root, "contracts/schemas/experimental/admission-command-v1.schema.json"), "utf8"));
  const cases: Array<{ name: string; valid: boolean; value: unknown }> = JSON.parse(fs.readFileSync(path.join(root, "contracts/examples/experimental/admission-command-v1-cases.json"), "utf8"));
  if (!Array.isArray(cases) || cases.length === 0) throw new Error("Aucun cas fourni");
  const validate = new Ajv2020({ strict: true, coerceTypes: false, useDefaults: false, removeAdditional: false }).compile(schema);
  let failures = 0;
  for (const testCase of cases) {
    const actual: boolean = validate(testCase.value);
    if (actual !== testCase.valid) {
      console.error(`DIVERGENCE ${testCase.name} : attendu=${testCase.valid} observé=${actual}`);
      failures++;
    } else console.log(`OK ${testCase.name}`);
  }
  const unicode: { a: string; b: string } = JSON.parse('{"a":"\\u00e9","b":"e\\u0301"}');
  if (unicode.a !== "\u00e9" || unicode.b !== "e\u0301" || unicode.a === unicode.b) {
    console.error("DIVERGENCE formes Unicode après lecture JSON");
    failures++;
  } else console.log("OK formes Unicode distinctes après lecture JSON");
  console.log(`${cases.length} cas examinés ; ${failures} divergence(s).`);
  process.exitCode = failures ? 1 : 0;
} catch (error) {
  console.error("ÉCHEC / NON CONCLUANT :", error);
  process.exitCode = 2;
}
