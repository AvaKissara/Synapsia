# Contrats expérimentaux

Le schéma `schemas/experimental/admission-command-v1.schema.json` est un candidat Draft 2020-12 pour une **commande logique**, pas une requête HTTP publiée. Son `$id` est un identifiant local fictif, non une adresse à télécharger. L'organisation doit provenir d'un contexte authentifié et autorisé ; le schéma ne démontre ni authentification ni autorisation.

Les chaînes opaques non vides et le rejet des propriétés inconnues sont des choix expérimentaux à arbitrer. Les limites de taille, les espaces seuls, la forme des identifiants, la représentation HTTP et la compatibilité des versions ne sont pas définis par ce candidat. Aucun nettoyage, changement de casse ou normalisation Unicode implicite n'est autorisé pour les comparaisons. L'idempotence, l'unicité et l'atomicité sont des règles d'état qui ne peuvent pas être prouvées par JSON Schema.

`examples/experimental/admission-command-v1-cases.json` contient des données synthétiques et un verdict structurel attendu, pas des commandes réelles. Chaque futur validateur C#, Python et TypeScript doit exécuter les mêmes cas en Draft 2020-12, sans coercition, puis comparer ses résultats. Vérifier séparément la conservation des octets et les comparaisons Unicode ; un verdict de schéma ne la prouve pas. Les nombres exacts, dates et champs optionnels ne sont pas présents dans cette commande et demanderont leurs propres jeux de conformité lorsqu'un contrat les utilisera.

Le contrat reste proposé et non qualifié. Un essai C# isolé utilise JsonSchema.Net 9.7.0 comme candidat, sans l'intégrer à l'API ; sa licence et ses conditions d'utilisation doivent être examinées avant adoption. Les références distantes ne doivent pas être résolues implicitement. Voir [le protocole d'admission](../docs/WALKING_SKELETON_ADMISSION.md).

Depuis la racine du dépôt, avec le SDK .NET 10 et un accès NuGet :

```bash
dotnet run --project tests/dotnet/contracts/AdmissionContractProbe/AdmissionContractProbe.csproj -- contracts/schemas/experimental/admission-command-v1.schema.json contracts/examples/experimental/admission-command-v1-cases.json
```

Le code 0 signifie uniquement que les verdicts de ces exemples correspondent ; le code 1 signale une divergence et le code 2 une entrée invalide ou un problème d'exécution. Cet essai ne valide ni la sécurité, ni les comparaisons Unicode, ni l'équivalence avec Python ou TypeScript, ni l'admission de l'API.

## Comparaison expérimentale entre langages

Les trois programmes lisent les mêmes schémas et cas. Chacun vérifie aussi séparément que la lecture JSON conserve et distingue `é` et `e` suivi de l'accent combinant. Ce contrôle ne qualifie ni l'identité des octets sérialisés ni les comparaisons en base. Les sorties doivent être revues ensemble : un succès isolé ne démontre pas la conformité globale. Les schémas et exemples de cet essai ne référencent aucune ressource distante.

Depuis la racine du dépôt sous Ubuntu, avec Node.js 24 et un accès aux registres, créer des environnements locaux expérimentaux :

```bash
python3 -m venv .local/contract-python
.local/contract-python/bin/python -m pip install 'jsonschema==4.25.0'
npm install --prefix .local/contract-node --no-save --no-package-lock ajv@8.20.0
```

Si `venv` échoue faute de `ensurepip`, installer le paquet Ubuntu `python3-venv` adapté à la version de Python avant de recommencer. Les dépendances transitives ne sont pas verrouillées ; relever leurs versions avant de considérer les résultats comme reproductibles.

```bash
.local/contract-python/bin/python tests/experimental/admission_contract_python.py
NODE_PATH="$PWD/.local/contract-node/node_modules" node tests/experimental/admission_contract_typescript.cts
dotnet run --project tests/dotnet/contracts/AdmissionContractProbe/AdmissionContractProbe.csproj -- contracts/schemas/experimental/admission-command-v1.schema.json contracts/examples/experimental/admission-command-v1-cases.json
```

Les trois commandes doivent afficher huit verdicts conformes et le contrôle Unicode ; un échec ou une erreur est non concluant. Le programme TypeScript expérimental utilise l'exécution native des types de Node.js 24 ; il ne représente pas encore un client TypeScript du produit. Ces tests vérifient les lectures JSON individuelles, sans simuler un échange réseau entre services.
