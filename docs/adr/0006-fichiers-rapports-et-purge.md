# ADR 0006 — Fichiers immuables, rapports et purge

**Statut :** Accepté  
**Date de décision :** 2026-12-02 — principe retenu ; qualification technique distincte.
**Date :** 2026-12-02  
**Références :** AR-06, EF-011/080–082/101, ENF-030–032/065.

**Qualification :** Non testé  
**ADR liés :** [0004](0004-preuves-et-commits-incertains.md), [0007](0007-traitement-csv-et-memoire.md).

## Contexte

Le stockage des fichiers et la base interne ne partagent pas de transaction atomique. Une interruption peut laisser un contenu partiel, orphelin ou une référence indisponible. Un export de consultation ne doit pas déterminer la réussite d'une migration.

## Décision proposée

Conserver le CSV source dans un volume local non public sous référence opaque ; toute modification crée une version et l'intégrité est vérifiée par empreinte. Gérer explicitement réception temporaire, validation, publication, récupération des fichiers partiels et nettoyage des orphelins. Coordonner purge et protection d'usage, avec historique conservé et indisponibilité explicite après suppression.

Le rapport métier consolidé et ses faits sont durables dans PostgreSQL interne. Les exports JSON et CSV sont générés depuis le rapport figé ou les faits historiques, jamais depuis l'état courant de la cible. Leur échec est distinct de la clôture et permet une régénération sans relancer la migration ; le rapport initial reste immuable.

Le cycle de vie conceptuel distingue réception temporaire (`UPLOADING`), validation (`VALIDATING`), contenu immuable disponible (`AVAILABLE`), purge engagée (`PURGE_PENDING`) et contenu supprimé avec historique conservé (`PURGED`), avec états ou motifs explicites pour les échecs. Une protection d'usage ne peut être acquise que sur une version disponible ; la transition vers la purge interdit toute nouvelle utilisation incompatible et se coordonne avec les protections déjà acquises.

La régénération d'un export n'est garantie que pendant la conservation des informations nécessaires ; après leur purge, seules les métadonnées et conclusions effectivement conservées restent disponibles. La publication temporaire et les contrôles d'intégrité traitent les interruptions de processus ; la perte du disque relève d'une récupération distincte par sauvegarde et restauration qualifiées.

## Alternatives et conséquences

Un stockage uniquement en base simplifie certaines transactions mais peut alourdir la gestion des fichiers. Utiliser uniquement des fichiers de rapport imposerait de coordonner leur publication avec la clôture. La proposition exige des procédures de cohérence, purge, sauvegarde et récupération distinctes pour base et volume.

## Qualification et questions ouvertes

Tester panne pendant import, publication, purge et clôture ; régénération d'un export ; sauvegarde cohérente hors exécution et restauration isolée. Définir les états d'artefacts, protections d'usage, limites et nettoyage. La conservation suit MP-08 et ENF-065 ; les copies déjà exportées ne sont pas contrôlées par le service.
