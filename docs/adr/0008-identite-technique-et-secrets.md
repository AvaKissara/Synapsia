# ADR 0008 — Identité technique et secrets locaux

**Statut :** Accepté  
**Date de décision :** 2026-12-02 — principe retenu ; qualification technique distincte.
**Date :** 2026-12-02  
**Références :** AR-08, TS-05, EF-100, ENF-040–046.

**Qualification :** Non testé  
**ADR liés :** [0001](0001-api-et-worker.md), [0003](0003-exclusion-des-ecritures-cibles.md), [0005](0005-contrats-interservices.md).

## Contexte

Le worker doit soumettre des commandes internes sans pouvoir approuver une migration ni s'attribuer une génération. Le réseau Docker et l'exposition sur la boucle locale ne constituent pas une authentification complète.

## Décision proposée

Utiliser une identité technique dédiée au worker avec secret de service et permissions limitées ; l'API vérifie identité, commande et autorité. Le relais outbox et le service de récupération sont limités à leurs responsabilités. L'acteur local de démonstration demeure distinct d'une identité humaine authentifiée.

Évaluer Docker Compose Secrets alimentés par fichiers locaux exclus du dépôt, accessibles seulement aux services concernés. Vérifier effectivement les permissions sur l'hôte et dans les conteneurs ; les fichiers sources restent sur l'hôte. Aucun secret ou référence directe de secret ne figure dans les messages, exports ou logs. Les destinations réseau sont limitées à la démonstration ; contrôles d'hôte et d'origine, CORS et protections des requêtes modifiant l'état sont conçus et testés ensemble.

Des familles de routes utilisateur (`/api/v1/`) et internes (`/internal/v1/`) sont proposées pour rendre les responsabilités lisibles ; un préfixe ne constitue pas un contrôle d'accès. Tester que l'identité technique du worker ne peut pas exécuter les commandes réservées à l'acteur humain. Pour les secrets Compose issus de fichiers, vérifier les permissions réelles, notamment avec les utilisateurs non privilégiés : les attributs `uid`, `gid` et `mode` ne doivent pas être présumés appliqués.

Un secret technique absent, invalide ou révoqué empêche tout nouvel engagement de lot. Les opérations déjà engagées sont résolues selon les ADR 0003 et 0004 ; la révocation d'une identité n'est pas présumée interrompre immédiatement une transaction cible déjà autorisée.

## Alternatives et conséquences

Se fier uniquement au réseau réduit la configuration mais ne distingue pas les composants. Un gestionnaire de secrets et un fournisseur d'identité de production apportent d'autres capacités au prix d'une exploitation supplémentaire. La proposition locale est adaptée au prototype et ne qualifie pas un usage externe ou des données réelles.

## Qualification et questions ouvertes

Choisir le mécanisme de création et rotation des secrets, les permissions et le comportement de révocation ; tester secrets sentinelles, accès aux commandes interdites, destinations non autorisées et protections navigateur. Avant ouverture, définir et vérifier identité humaine, isolation, protection des données et exploitation selon les ENF de niveau A.
