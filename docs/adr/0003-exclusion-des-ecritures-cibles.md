# ADR 0003 — Exclusion des écritures et worker obsolète

**Statut :** Accepté — qualification expérimentale indispensable  
**Date de décision :** 2026-12-02 — principe retenu ; qualification technique distincte.
**Date :** 2026-12-02  
**Références :** AR-03, TS-04, IDM-07–09, ENF-028, CA-06/08/14.

**Qualification :** Partiellement testé sur prototype — non qualifié dans son ensemble

**ADR liés :** [0002](0002-admission-outbox-et-rabbitmq.md), [0004](0004-preuves-et-commits-incertains.md), [0008](0008-identite-technique-et-secrets.md).

## Contexte

Un worker suspendu peut reprendre après expiration de son bail interne. Une génération d'autorité permet de rejeter ses commandes internes mais ne bloque pas, seule, sa session PostgreSQL cible. Le MVP utilise une cible dédiée sans écrivain externe.

## Décision proposée

Conserver un créneau global durable jusqu'à clôture sûre. Pour écrire, un participant Synapsia acquiert un verrou consultatif PostgreSQL exclusif de session sur une connexion physique dédiée, puis vérifie son autorité auprès de l'API ; l'engagement du lot est arbitré atomiquement avec arrêt et révocation. Les écritures et commits utilisent cette même session.

La perte de session invalide les autorisations associées ; une reconnexion ne les rétablit jamais. Un remplaçant attend le verrou, vérifie son autorité et résout le lot engagé avant de poursuivre. Tant que l'ancien worker détient le verrou, il peut encore produire les effets du lot déjà engagé ; si le verrou reste bloqué, signaler une impasse nécessitant une intervention sûre. Aucune libération du créneau n'est fondée sur le seul timeout ou heartbeat.

La connexion verrouillée ne retourne pas à un pool pendant le protocole ; `NullPool` est une option à qualifier. Les lectures qui doivent être exclues, notamment une simulation déjà démarrée, participent à une coordination compatible. Le protocole est coopératif et ne bloque pas les écrivains externes qui l'ignorent.

Chaque autorisation d'engagement concerne une exécution, une tentative, une génération, un lot et la continuité de la session cible qui détient le verrou ; elle ne peut servir à un autre lot ou après perte de session. Pour l'expérimentation, conserver d'abord le verrou pendant une prise en charge continue, y compris entre lots, avec une nouvelle autorisation métier pour chaque engagement, sans transaction SQL ouverte pendant toute la migration. Ce choix reste à mesurer et à arbitrer.

Le runbook prévoit une session indéfiniment bloquée : suspendre la reprise effective, identifier worker et session, interrompre le worker de façon contrôlée et faire intervenir l'administrateur cible si nécessaire, établir la fin de session et acquérir le verrou, examiner les effets du dernier lot, puis n'autoriser la reprise qu'après résolution. Le compte de migration ne reçoit pas pour cela de droits administratifs supplémentaires.

## Alternatives et conséquences

Un bail interne seul est insuffisant face à un worker ancien. Ajouter un marqueur ou des mécanismes dans la cible peut renforcer d'autres garanties, mais modifierait les droits ou structures admis ; cela requiert un arbitrage de périmètre. Le verrou proposé privilégie la sécurité à la disponibilité et peut maintenir une exécution bloquée.

## Qualification et questions ouvertes

Au commit `05507fc`, l'exécution rapportée des onze cas coordonnés a notamment exercé la suspension et le réveil de workers, la terminaison d'une session cible, le refus du chemin normal d'écriture après reconnexion et la libération puis la reprise du verrou. Des essais précédents ont également observé `NullPool`, la fin de session et les limites de droits. La portée, les comptes rendus et leurs limites sont détaillés dans le [bilan provisoire de SPIKE-01](../SPIKE_01_BILAN_PROVISOIRE.md). Ces observations ne qualifient ni tous les chemins du futur worker, ni un protocole API complet ; elles ne suffisent pas à déclarer SPIKE-01 concluant.

Définir clé de verrou, identité de cible, collisions, lecture concurrente et fin des sessions. Tester suspension après autorisation, tentative de reprise, réveil de l'ancien worker après reprise effective, perte/reconnexion, rollback, crash, arrêt et révocation, en vérifiant les effets réels. Vérifier les droits et comportements du pilote et du pool ; aucune garantie ne sera revendiquée avant preuve.

Tester séparément le réveil de l'ancien worker tant qu'il détient son verrou, puis après la fin de son ancienne session et la reprise effective d'un remplaçant. La preuve porte sur les écritures réellement présentes dans la cible, pas seulement sur les réponses de l'API.
