# ADR 0007 — Lecture CSV de référence et traitement borné

**Statut :** Accepté  
**Date de décision :** 2026-12-02 — principe retenu ; qualification technique distincte.
**Date :** 2026-12-02  
**Références :** AR-07, TS-02/06, MP-01–03, ENF-017.

**Qualification :** Non testé  
**ADR liés :** [0005](0005-contrats-interservices.md), [0006](0006-fichiers-rapports-et-purge.md), [0010](0010-compatibilite-du-moteur.md).

## Contexte

La simulation et l'exécution doivent interpréter le même fichier de façon identique ; toutes les occurrences de clés transformées dupliquées doivent être détectées avant insertion, sans supposer que le fichier entier tient en mémoire.

## Décision proposée

Le worker Python est l'autorité de lecture et validation CSV ; le module standard `csv` est le premier candidat à qualifier. NestJS gère la réception, les limites de transport, l'empreinte et le cycle de vie. Utiliser une préparation globale des clés et doublons, suivie d'un traitement ordonné par lots ; les résultats nécessaires sont reconstruisibles ou conservés dans des artefacts bornés et protégés.

Polars est utilisé pour les opérations dont la sémantique et les ressources sont vérifiées ; une implémentation Python de référence est possible si nécessaire. Les règles métier, les décimaux et la comparaison Unicode ne sont pas modifiés pour convenir à une bibliothèque. Un index SQLite sur disque reste une option conditionnelle, sans ajout automatique à la stack.

Avant la première insertion, la préparation globale couvre toutes les clés transformables et occurrences dupliquées. Les artefacts réutilisables sont associés à la version et à l'empreinte du fichier, à la révision, aux paramètres de lecture, aux versions sémantiques pertinentes du moteur et à leur propre empreinte. Un artefact partiel, altéré ou incompatible n'est jamais réutilisé comme résultat complet.

## Alternatives et conséquences

Charger tout le fichier en mémoire simplifie le traitement mais ne démontre pas la maîtrise des ressources. Utiliser des parseurs différents à l'import et à l'exécution risque des interprétations divergentes. Deux passes ajoutent des lectures et artefacts, mais rendent les doublons globaux et les reprises plus explicites.

## Qualification et questions ouvertes

Tester les dialectes, champs multilignes, numéros logiques, limites multioctets, décimaux et doublons entre lots ; mesurer mémoire et temps sur D09/D10-R. Appliquer les limites d'expansion ENF-017 validées avec MP-03, sans réduire silencieusement le périmètre.

Compléter D10-R par des cas défavorables : champs longs, clés composites, nombreux doublons et rejets, et transformations expansives. Vérifier la maîtrise des allocations avant leur réalisation, pas seulement la détection après allocation. Les bornes validées de dix opérations, 16 KiB par paramètre textuel et 64 KiB par valeur intermédiaire ou finale sont inscrites au MVP.
