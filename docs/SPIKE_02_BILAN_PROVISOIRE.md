# SPIKE-02 — Bilan provisoire des expériences

**Date du bilan :** 2026-12-03

**Statut :** en cours ; critères de qualification complets non établis.

**Origine :** sorties communiquées par l'utilisatrice dans la conversation de travail. Cette synthèse ne remplace pas des journaux complets, horodatés et rattachés aux images et commits effectivement exécutés.

## Observations communiquées

| Périmètre | Résultats rapportés | Limites |
| --- | --- | --- |
| Admission, créneau global et idempotence | Des demandes concurrentes et une répétition ont produit une seule admission ; une clé incompatible a été refusée. | Modèle PostgreSQL synthétique sans API NestJS ni permissions du produit. |
| Admission et outbox | Rollback et répétition concurrente ont conservé l'atomicité dans les cas testés ; les coupures avant commit et après interception de sa réponse ont été exercées. | Aucun contrat HTTP réel, aucune collision entre organisations ni panne complète de la base. |
| Confirmations et routage | Publication confirmée, retour d'un message `mandatory` sans route et cas de mauvaise file observés. | Une confirmation ne prouve pas l'arrivée dans la file attendue ; la validation de topologie en exploitation reste à concevoir. |
| Confirmation perdue et relais | Confirmation interceptée, republication du même identifiant et déduplication observées ; réservations concurrentes et génération de relais testées. | Fin du relais explicitement confirmée ; pas de service de détection autonome. |
| Prise en charge et récupération | Crash après acquittement, redélivrance avant ou après commit, déduplication et récupération depuis PostgreSQL observés. | Récupérateur piloté par le test, sans service durable ni planification réelle. |
| Coordination avec la cible | Une suspicion de panne n'a pas transféré le travail tant que le worker détenait le verrou ; une reprise après fin confirmée a produit une écriture. | Modèle commun expérimental avec SPIKE-01 ; pas de protocole métier complet ni qualification de production. |
| Révocation et messages tardifs | Une exécution annulée a été retrouvée par la même demande et deux messages tardifs n'ont créé aucun travail. | Scénario séquentiel ; pas de clôture complète du créneau ni de course intégrée avec engagement. |
| Broker indisponible ou redémarré | Tentatives de connexion échouées sans consommation de tentative métier, puis publication après redémarrage ; deux messages confirmés retrouvés après arrêt gracieux. | Les deux essais d'arrêt sont séparés ; pas de crash brutal du broker, panne disque ou réplication. |

Les sorties ont été examinées dans la conversation ; elles ne sont pas toutes archivées comme preuves brutes dans le dépôt. Les versions des scripts et des images peuvent différer entre essais. Les tables et files expérimentales sont normalement supprimées par les scripts ; des ressources peuvent rester après interruption. Utiliser uniquement des données et secrets synthétiques.

## Points restant à qualifier

- Définir et tester la validation de la topologie attendue : confirmation et `mandatory` seuls ne prouvent pas la destination exacte.
- Remplacer les transitions pilotées par les scripts par les composants du produit et qualifier leur authentification, leurs permissions et leurs contrats.
- Qualifier la détection et la récupération autonome d'un relais ou worker abandonné, sans transférer l'autorité sur une simple suspicion.
- Relier les scénarios de révocation, reprise et clôture sûre, ainsi que l'exclusion cible non qualifiée de SPIKE-01.
- Revoir les critères détaillés de [SPIKES.md](SPIKES.md), les journaux et les scénarios non couverts avant toute conclusion globale.

Le statut de SPIKE-02 reste **non concluant dans son ensemble** tant que ses critères et preuves ne sont pas satisfaits. Les tests de produit intégré sont distincts des expériences.

## Campagne de collecte proposée

Sur le portable Ubuntu, après synchronisation et construction des trois images expérimentales :

```bash
docker compose build spike02-admission spike02-messaging spike02-coordination
python3 scripts/experimental/spike02_campaign.py
```

La campagne rejoue quatorze scénarios sélectionnés et conserve leurs sorties et des informations d'environnement sous `.local/qualification/spike02/`, ignoré par Git. Elle ne redémarre pas RabbitMQ : les essais d'indisponibilité et de persistance après arrêt restent séparés. Elle s'arrête au premier échec ou délai dépassé ; un état Git non propre est signalé comme non concluant. Ne pas l'exécuter sur des données réelles ou en parallèle d'autres expériences. Elle crée et supprime des ressources de test et peut laisser des lignes cibles synthétiques ou, après interruption, des ressources temporaires.

Un code zéro n'est pas une qualification : examiner les journaux, les images effectivement utilisées, les versions et les critères. Les noms et identifiants aléatoires ne sont pas des fixtures strictement déterministes. Les fichiers ne contiennent pas intentionnellement de secrets ; vérifier leur contenu avant partage et ne jamais ajouter `.local/` au dépôt.
