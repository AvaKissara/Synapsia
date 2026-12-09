# Walking Skeleton — contrat et protocole d'admission

**Statut :** proposition expérimentale ; aucun endpoint, schéma physique ou comportement produit n'est encore qualifié. L'orientation .NET reste soumise à [l'ADR 0011](adr/0011-orientation-control-plane-dotnet.md). Les conventions HTTP et les formats ci-dessous restent à choisir : ce document fixe des comportements observables, pas une API publiée.

## Contrat logique

La demande authentifiée porte une identité d'organisation, une clé d'idempotence et les références `revisionId` et `approvalId`. L'organisation provient du contexte autorisé ; le format et l'emplacement de la clé restent à définir. Les identifiants sont opaques ; aucune valeur sensible ni donnée CSV ne figure dans l'événement. La validité de l'approbation et son association à la révision sont contrôlées selon les règles existantes.

Le couple `(organizationId, idempotencyKey)` identifie une demande admise. À paramètres identiques, toute répétition retrouve le même `executionId`, même si l'exécution est terminale ou si l'approbation a depuis été consommée. À paramètres différents, elle est refusée sans mutation. Une clé différente ne permet pas de réutiliser une approbation consommée. L'ordre des contrôles doit préserver ces propriétés. Le statut HTTP, la forme des erreurs, la taille et la durée de conservation de la clé ne sont pas arrêtés ici.

Pour une nouvelle admission autorisée, une transaction PostgreSQL interne enregistre de façon atomique l'admission, l'exécution, la consommation de l'approbation, la réservation du créneau global, l'audit et un événement outbox à identifiant stable. Une admission refusée ou annulée ne laisse aucun de ces effets partiels. L'événement contient seulement les références et métadonnées autorisées par les contrats ; son enveloppe et sa version restent à définir. La publication RabbitMQ intervient hors de cette transaction.

Une réponse perdue au commit ne permet pas de conclure à un rollback. Le demandeur conserve la même clé ; une nouvelle connexion relit l'état durable et la répétition retrouve l'exécution si le commit a eu lieu, ou peut admettre la demande si les préconditions le permettent après rollback. Aucun nouvel identifiant de demande n'est fabriqué pour résoudre l'incertitude.

Les décisions concernant l'enregistrement d'un refus préalable et les détails de l'empreinte restent ouvertes selon DM-05 et ADR 0005. Ce contrat ne tranche ni la politique de libération du créneau ni la compatibilité des versions ; il préserve les règles documentées dans [le modèle de domaine](DOMAIN_MODEL.md#7-admission-et-réservation) et [l'ADR 0002](adr/0002-admission-outbox-et-rabbitmq.md).

## Protocole de test du socle réel

Utiliser PostgreSQL et RabbitMQ expérimentaux, des données synthétiques isolées, des connexions d'observation indépendantes et des barrières explicites. Enregistrer commit, état Git, versions, digests, commandes, journaux et code de sortie. Les tests ne doivent cibler aucune donnée réelle. Une vérification fondée uniquement sur la réponse de l'API ou sur un oracle identique à l'implémentation est insuffisante.

| Cas | Déclenchement et observation attendue |
| --- | --- |
| Deux demandes identiques | Les transactions se chevauchent ; une seule admission, exécution et occurrence d'événement ; les deux résultats identifient la même exécution. |
| Deux approbations distinctes | Concurrence sur le créneau libre ; une seule exécution admise, seule l'approbation gagnante consommée et créneau associé au gagnant. |
| Rollback concurrent | La première transaction prépare les changements puis est annulée ; la seconde peut réussir, aucun effet partiel du premier essai. |
| Répétition incompatible | Même organisation et clé, paramètres différents ; conflit sans mutation de l'admission existante, de l'approbation, du créneau ou de l'outbox. |
| Coupure avant commit | Couper avant envoi du commit, vérifier indépendamment l'absence des changements puis répéter avec la même clé. |
| Réponse commit perdue | Intercepter la réponse après commit ; vérifier le résultat durable puis répéter avec la même clé et retrouver la même exécution et le même événement. |
| Panne après commit | Interrompre avant publication ; l'événement durable reste récupérable et le relais le reprend après redémarrage. |

Pour chaque cas, inspecter indépendamment l'admission, l'exécution, l'approbation, le créneau, l'audit et l'outbox avant et après répétition. Un test concurrent établit effectivement le chevauchement ou l'attente, sans dépendre d'un simple délai. Tester également une même clé dans deux organisations selon les règles d'autorisation retenues. Les tests d'isolation effective restent une qualification distincte.

Les scénarios de référence sont `scripts/experimental/spike02_admission.py`, `spike02_global_admission.py`, `spike02_admission_commit_loss.py` et les expériences d'outbox. Ils illustrent des comportements observés sur prototypes, avec leurs limites ; ils ne constituent pas une preuve de l'API .NET. Les journaux de campagne du portable, absents du dépôt, ne sont pas considérés comme revus ici.

## Suite et frontières

La tranche suivante devra définir des schémas JSON versionnés et des exemples communs C#/Python/TypeScript, puis tester validation et conversion sans coercition non prévue. Les détails d'authentification, codes HTTP, sérialisation des identifiants et mécanisme de verrou sont des choix à documenter et tester. Les résultats d'admission ne prouvent ni le routage correct, ni la prise en charge, ni l'exclusion cible ; la roadmap impose les tests correspondants. Aucun retry automatique ne remplace la relecture durable et les contraintes PostgreSQL.
