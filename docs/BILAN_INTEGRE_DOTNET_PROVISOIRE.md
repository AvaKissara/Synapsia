# Synapsia — Bilan provisoire du parcours intégré .NET / Python

**Date :** 2026-12-14  
**Statut :** bilan de travail ; Walking Skeleton, SPIKE-01 à SPIKE-03 et MVP non qualifiés.

## Portée et preuves

Ce bilan rapproche la [feuille de route](ROADMAP.md), le [socle API expérimental](../apps/api/README.md) et les sorties communiquées par l'utilisatrice depuis Nyx. Ces sorties sont des résultats rapportés, parfois des extraits ; elles ne constituent pas une revue indépendante des journaux complets, des images effectivement utilisées ou des données persistées après test. Une sortie d'un scénario ne prouve que les assertions et l'environnement de ce scénario. Les numéros de commit ci-dessous identifient les versions associées aux scénarios rapportés ; ils ne remplacent pas une capture de `git rev-parse HEAD` pour chaque exécution.

La compilation .NET du dernier essai a réussi dans l'environnement de développement Windows. L'exécution avec PostgreSQL et RabbitMQ a été rapportée depuis Nyx ; Docker n'était pas disponible dans cet environnement Windows. Le dernier extrait communiqué contient les trois résultats cibles et les marqueurs de la coupure du canal interne de résolution avant commit du scénario `cad6984`, ainsi que le message final du programme. Il ne contient pas une capture explicite du commit exécuté ou des digests des images.

## Ce qui a été observé

| Domaine | Résultats rapportés ou vérifiés | Limite de la preuve |
| --- | --- | --- |
| Contrats et socle | Construction .NET et réponse locale de santé ; huit exemples structurels JSON communs en C#, Python et TypeScript. | Santé du processus et exemples sélectionnés ; contrats interlangages complets non qualifiés. |
| Admission | Dans les essais .NET : idempotence, conflit de paramètres, concurrence, rollback et répétition après commit incertain ; observation indépendante de l'état. | Service et schéma expérimentaux ; cycle de vie d'approbation, autorisations, migrations et admission produit complets non établis. |
| Outbox et broker | Confirmation, retour d'un message non routé, perte de confirmation et republication ; identifiant stable et déduplication dans les scénarios testés. Un relais .NET hébergé expérimental a été exercé. | Topologie et reprise automatiques produit non qualifiées ; confirmation `mandatory` sans retour ne prouve pas à elle seule la livraison dans la file attendue. |
| Worker et redélivrance | Commande HTTP locale de prise en charge durable ; interruptions avant acquittement et redélivrances successives à des workers Python ; une entrée inbox et une prise en charge dans les scénarios observés. | Worker et endpoint expérimentaux ; démarrage, barrières, interruptions et reprise dirigés par le test. |
| Reprise et autorité cible | Reprises synthétiques concurrentes avec attente PostgreSQL observée, puis commit ou rollback ; verrou cible, perte de session, refus d'autorisation périmée et transfert coordonné dans les scénarios intégrés. | Les transitions de reprise, gardes et autorisations cible sont dans le programme de test ; elles ne constituent pas un service ou fencing produit. |
| Limite de coordination | Le scénario `727e9ce` a observé une écriture après changement de génération effectué sans prendre le verrou cible ; le scénario `5d0b9e3` a observé le refus non bloquant d'un transfert coordonné tant que le verrou était détenu. | La première mutation contourne volontairement la coordination ; la seconde ne démontre ni protection contre un acteur qui la contourne, ni toutes les courses et pertes de session. |
| Commits incertains et résolution | Dans le parcours synthétique, fermeture avant commit et réponse interceptée pour transfert interne et écriture cible ; résolution des cas absent, conforme et divergent, puis coupures de la résolution et relecture. | Tables d'intention et résolution propres au test ; aucune qualification générale de l'atomicité entre bases, de la récupération automatique ou du protocole complet. |
| Données et ressources | Fixtures et expériences Python/Polars rapportées pour CSV, transformations, doublons, reprises et contrôles cible ; mesures exploratoires documentées dans [SPIKE-03](SPIKE_03_BILAN_PROVISOIRE.md). | Expériences distinctes du parcours .NET actuel ; pas de qualification globale du moteur ni de campagne complète ER-01. |

Le [programme intégré de test](../tests/dotnet/integration/WorkerClaimBrokerLossProbe/Program.cs) utilise des conteneurs temporaires, un worker de test et un proxy local sans TLS. Il contient des assertions de garde et des mutations synthétiques ; il ne doit pas être pris pour un parcours métier implémenté. Le fichier [README API](../apps/api/README.md) conserve l'historique des incréments : certaines mentions anciennes « reste à exécuter » décrivent leur état au moment de la rédaction et doivent être lues avec les résultats ultérieurs.

## Écarts prioritaires

1. **Récupération réutilisable.** Extraire une transition de reprise expérimentale du programme de test, avec préconditions explicites, génération et idempotence. Une fin de propriétaire établie indépendamment doit rester une entrée vérifiable : une suspicion ou un délai ne suffisent pas à autoriser le transfert. Le test doit appeler ce composant, y compris pour le commit, le rollback et les appels concurrents.
2. **Autorité et verrou cible.** Définir où vit l'autorisation, comment elle est liée à une session cible dédiée et qui peut la transférer. Le parcours réutilisable doit imposer le verrou pour toute mutation d'autorité pertinente, refuser une session ou génération périmée et expliciter le comportement après perte de session. Tester avec de vrais acteurs distincts et des lectures indépendantes ; conserver le cas non coordonné comme contre-exemple.
3. **Résolution durable.** Remplacer progressivement les tables et décisions du test par des contrats et composants réutilisables : intention, résultat absent/conforme/divergent, disposition, checkpoint et répétition compatible ou incompatible. Garder les cas bloqués explicites et ne pas autoriser automatiquement une réinsertion sur absence. Vérifier les pannes aux frontières de commit et la cible indépendamment.
4. **Parcours réellement intégré.** Relier admission, relais, worker, reprise et autorité cible sans mise à jour SQL de transition effectuée par le harnais ; tester les interruptions réelles et la redélivrance. Qualifier les conditions de topologie RabbitMQ, arrêt et révocation, identités et permissions avant de revendiquer le Walking Skeleton.
5. **Reproductibilité et sécurité.** Conserver les preuves complètes avec commit, état Git, commandes, versions et digests ; figer les dépendances et images retenues. Examiner les deux alertes élevées signalées pour la dépendance transitive SSH.NET 2024.2.0 et la dépréciation Pika observée. Compléter migrations, secrets, permissions, exposition réseau et observabilité selon le périmètre retenu.
6. **Données et qualification.** Relier les contrats interlangages et le moteur CSV aux chemins effectifs ; compléter les cas et mesures requis par les spikes et ER-01. Les scénarios synthétiques actuels ne remplacent pas les critères fonctionnels et non fonctionnels du MVP.

## Prochaine tranche proposée

Commencer par **un composant expérimental de reprise du travail après fin confirmée**, sans écrire sur la cible :

- définir son contrat d'entrée et son résultat, y compris les refus et les cas déjà repris ; documenter que la preuve de fin est fournie et contrôlée par le scénario, sans prétendre détecter automatiquement la mort du propriétaire ;
- encapsuler la transition conditionnelle et la génération dans Infrastructure, avec une transaction courte et sans appel externe ;
- remplacer dans le test intégré la mise à jour de reprise directement exécutée par le harnais par l'appel à ce composant ; conserver le contrôle indépendant de l'état ;
- rejouer les cas concurrence/commit et concurrence/rollback déjà rapportés, puis vérifier qu'une répétition ne crée ni nouvelle prise en charge ni nouvelle génération.

Cette tranche ne doit pas encore lancer d'écriture cible : le contrat d'autorité, la session dédiée et le verrou doivent être raccordés et éprouvés avant de revendiquer une reprise d'écriture. Avant réalisation, vérifier les conventions du dépôt et les décisions applicables ; ajuster le découpage si les composants existants fournissent déjà une partie du contrat.
