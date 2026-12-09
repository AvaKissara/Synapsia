# ADR 0011 — Orientation .NET du Control Plane

**Statut :** Proposé

**Qualification :** Non testé sur le socle .NET

**Date de décision :** non renseignée ; orientation retenue sous réserve de validation technique.

## Contexte et motivations

Le MVP sépare le Control Plane, propriétaire de l'état interne, du Data Plane Python. NestJS et Prisma étaient le socle retenu ; aucune implémentation applicative complète ne doit être présumée. La porteuse souhaite consolider son expérience professionnelle en C#/.NET et apprendre l'architecture distribuée tout en construisant un produit maintenable. Son expérience TypeScript reste un atout ; l'intérêt professionnel de .NET ne démontre ni sa supériorité technique ni la commercialisabilité du produit.

## Alternatives étudiées

1. Maintenir NestJS/Prisma et Python : continuité documentaire et deux runtimes backend.
2. Adopter ASP.NET Core/.NET pour le Control Plane et conserver Python : expérience C# valorisée et expériences de traitement conservées, au prix de contrats interlangages et d'un nouveau socle à qualifier.
3. Adopter .NET pour le Control Plane et le moteur : homogénéité potentielle, mais réévaluation et qualification du CSV, des transformations, de la mémoire et des connecteurs ; aucun gain de performance n'est présumé.

## Orientation proposée

Retenir l'alternative 2 sous réserve des preuves de la première tranche intégrée. Candidats : C#, ASP.NET Core sur .NET 10 LTS, EF Core et Npgsql pour la base interne, SQL PostgreSQL explicite pour les opérations critiques, RabbitMQ.Client et JSON Schema. Les versions exactes, la matrice de compatibilité et les bibliothèques restent à choisir et qualifier. React/TypeScript, PostgreSQL, RabbitMQ, Docker Compose et OpenTelemetry restent prévus. Python et ses expérimentations sont conservés au MVP ; Polars et les autres bibliothèques restent soumis aux qualifications déjà prévues.

Un monolithe modulaire sépare domaine, application, infrastructure et HTTP. Outbox Publisher et Recovery Service sont envisagés initialement comme BackgroundService dans le processus API, sous réserve de qualification. Ne pas imposer MediatR, CQRS complet, Event Sourcing, repositories génériques ou microservices. Les abstractions servent les cas d'utilisation et les frontières effectives.

## Conséquences, risques et limites

L'orientation remplace à terme les références d'implémentation NestJS/Prisma si elle est validée ; elle ne remplace pas les principes des ADR 0001 à 0008 et 0010. Leur historique et leurs statuts sont conservés. Les propositions DM, AR et TS ouvertes restent ouvertes. Les expériences Python documentent des comportements observés sur leurs propres périmètres et ne qualifient pas l'implémentation .NET.

Les risques principaux sont les commits incertains, retries non idempotents, concurrence des contextes EF, confirmations RabbitMQ, divergence de contrats, hausse de complexité opérationnelle et épuisement des ressources. Les contraintes SQL, les relectures durables, les scopes séparés, les tests de panne et les jeux de contrats partagés sont indispensables. Le verrou cible reste sous la responsabilité du worker Python ; aucune génération seule ne remplace l'exclusion de session.

## Conditions de validation et réexamen

Le Walking Skeleton décrit dans la roadmap doit démontrer les critères d'admission, outbox, redélivrance, récupération, autorité, contrats et reproductibilité, avec preuves conservées et revues. La qualification globale reste distincte et exige notamment ER-01, la sécurité, les restaurations et les scénarios produit. Réexaminer l'orientation si les essais révèlent une incompatibilité non résolue, une charge d'exploitation disproportionnée, une impossibilité de respecter les invariants ou une stratégie d'équipe incompatible. Une comparaison mesurée peut ultérieurement motiver une étude du moteur .NET sans changement implicite de sémantique.
