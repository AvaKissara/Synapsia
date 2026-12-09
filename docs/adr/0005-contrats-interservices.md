# ADR 0005 — Contrats interservices et valeurs exactes

> [ADR 0011](0011-orientation-control-plane-dotnet.md) propose une transition conditionnelle vers .NET ; Ajv côté backend est un choix historique dans cette perspective et un validateur .NET reste à qualifier. Les principes et le statut du présent ADR restent inchangés.

**Statut :** Accepté  
**Date de décision :** 2026-12-02 — principe retenu ; qualification technique distincte.
**Date :** 2026-12-02  
**Références :** AR-05, TS-03/11, ENF-003/070.

**Qualification :** Non testé  
**ADR liés :** [0001](0001-api-et-worker.md), [0007](0007-traitement-csv-et-memoire.md), [0010](0010-compatibilite-du-moteur.md).

## Contexte

TypeScript et Python échangent des commandes et résultats. Leurs conversions de nombres, dates et champs optionnels peuvent diverger et modifier le comportement d'une migration.

## Décision proposée

Proposer des JSON Schema versionnés et des exemples communs comme source de vérité ; Ajv Draft 2020-12 côté TypeScript et Pydantic côté Python sont les candidats à qualifier. Les deux frontières valident explicitement les conversions, propriétés inconnues, nulls, formats et versions. Si leur conformité diverge, évaluer une validation JSON Schema supplémentaire en Python.

Représenter de façon typée et exacte les entiers hors plage sûre JavaScript et les décimaux ; définir dates civiles et règles de canonisation. Les messages contiennent des références d'exécution ou de configuration et un identifiant stable, sans données CSV, secret ni référence directe de secret. Les révisions identifient les versions de sémantique nécessaires à la reprise.

Proposition complémentaire à arbitrer : représenter uniformément tous les `bigint` et décimaux métier par des chaînes typées, quelle que soit leur valeur ; les compteurs techniques peuvent rester des nombres JSON lorsque leurs bornes sont garanties. Séparer la validation structurelle du document reçu de la conversion métier explicite. Les modes stricts des validateurs ne suffisent pas à prouver leur équivalence pour les données JSON.

La canonisation des empreintes doit fixer ordre des propriétés, encodage, nulls et propriétés absentes, représentations décimales et absence de normalisation Unicode implicite ; elle ne doit pas modifier la valeur métier d'une clé ou d'une donnée.

## Alternatives et conséquences

Des modèles indépendants sont simples au départ mais peuvent diverger ; une génération automatique peut réduire la duplication sans garantir l'équivalence de toutes les sémantiques. La proposition impose maintenance des schémas, compatibilité versionnée et jeux de conformité partagés.

## Qualification et questions ouvertes

Choisir les outils et règles de génération, les limites et la politique de compatibilité. Tester les mêmes documents valides et invalides dans les deux runtimes, sans coercition non prévue. Une reprise avec moteur incompatible est bloquée jusqu'à disponibilité d'un environnement compatible ou nouvelle migration approuvée.
