# ADR 0001 — Propriété de l'état et séparation API / worker

> [ADR 0011](0011-orientation-control-plane-dotnet.md) propose une transition conditionnelle vers .NET ; les références NestJS/Prisma ci-dessous sont historiques dans cette perspective. Les principes et le statut du présent ADR restent inchangés.

**Statut :** Accepté  
**Date de décision :** 2026-12-02 — principe retenu ; qualification technique distincte.
**Date :** 2026-12-02  
**Références :** AR-01, TS-09, EF-060, ENF-070.

**Qualification :** Non testé  
**ADR liés :** [0005](0005-contrats-interservices.md), [0008](0008-identite-technique-et-secrets.md).

## Contexte

NestJS pilote le parcours métier ; Python lit et transforme les données. Les admissions, transitions, approbations et preuves doivent rester cohérentes malgré les redélivrances et les échecs.

## Décision proposée

L'API NestJS possède le modèle et les écritures de la base interne PostgreSQL. Prisma est la couche principale ; du SQL PostgreSQL encapsulé et des migrations versionnées sont possibles lorsque les invariants le nécessitent. Le worker Python soumet des commandes internes authentifiées, bornées et idempotentes, conditionnées par son autorité courante ; il ne modifie pas directement les tables internes.

Le worker conserve la responsabilité des calculs et des accès à la cible. Les états, audit et preuves métier durables restent côté API/base interne. Les échanges volumineux peuvent référencer un artefact contrôlé, selon un protocole à définir.

Une commande interne distingue `executionId`, `operationId` stable lors des répétitions et `authorityGeneration`. Une commande déjà traitée avec les mêmes paramètres ne produit aucun effet supplémentaire ; une identité réutilisée avec d'autres paramètres est refusée. La consultation du résultat enregistré reste soumise à l'identité technique et aux permissions applicables. Toute nouvelle mutation exige l'autorité courante. L'enregistrement idempotent et les effets internes correspondants doivent rester cohérents.

## Alternatives et conséquences

Un accès direct du worker à la base réduit les échanges mais partage la responsabilité des invariants et des migrations entre deux runtimes. Un moteur entièrement Python réduit le nombre de langages, mais modifie la stack retenue. La proposition centralise les gardes au prix d'appels et d'une charge supplémentaires ; leur dimensionnement reste à mesurer.

## Qualification et questions ouvertes

Tester concurrence des commandes, tentatives répétées, refus d'autorité obsolète et restauration des états ; mesurer la charge par lot sur ER-01. Définir les contrats, les permissions et l'identité technique dans l'ADR 0008. Les échanges HTTP ou RabbitMQ ne doivent pas prolonger une transaction interne.
