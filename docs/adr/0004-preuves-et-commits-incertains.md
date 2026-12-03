# ADR 0004 — Preuves de lots et commit incertain

**Statut :** Accepté  
**Date de décision :** 2026-12-02 — principe retenu ; qualification technique distincte.
**Date :** 2026-12-02  
**Références :** AR-04, EF-052/062/071/081, CA-05/09/10.

**Qualification :** Partiellement testé sur prototype — non qualifié dans son ensemble

**ADR liés :** [0003](0003-exclusion-des-ecritures-cibles.md), [0006](0006-fichiers-rapports-et-purge.md), [0007](0007-traitement-csv-et-memoire.md).

## Contexte

Le commit dans la cible et l'enregistrement du checkpoint interne ne partagent pas de transaction distribuée. Une réponse de commit peut être perdue après une écriture durable.

## Décision proposée

Avant la transaction cible, persister l'intention d'écriture avec révision, exécution, lot, tentative, génération et périmètre. L'intention n'est pas une preuve de commit. Après résultat établi, finaliser dispositions, preuves et checkpoint dans une transaction interne ou un protocole atomique équivalent pour des résultats importés progressivement.

Un lot incertain bloque la progression. Après acquisition du verrou et contrôle d'autorité, inspecter les clés et valeurs cibles ; une ligne présente et conforme sans preuve d'attribution est classée comme telle, avec origine incertaine, jamais comme insertion confirmée. Un effet invérifiable reste non établi. Les lots précédents validés sont conservés.

Étudier les `SAVEPOINT` pour les erreurs SQL attribuables et dont les effets sont annulés ; ne pas les imposer pour chaque ligne. Une erreur non isolable annule le lot sans fabriquer de rejets unitaires. Les limites de seuil et l'arrêt par lots restent celles du MVP.

Après incident : une ligne absente peut être insérée seulement si une reprise métier l'autorise ; une ligne présente et conforme n'est pas réécrite et son attribution reste incertaine sans preuve ; une ligne divergente est rejetée sans modification ; une cible inaccessible laisse le résultat non établi ; un schéma incompatible bloque la reprise jusqu'au rétablissement des préconditions. Après un arrêt demandé, la résolution seule n'autorise pas de réinsérer une ligne absente.

L'intention persistée ne démontre aucun effet ; le résultat d'une instruction SQL reste provisoire tant que le commit n'est pas confirmé ; la confirmation observée du commit précède la persistance des preuves et du checkpoint internes. Un résultat SQL seul ne prouve pas le commit. Le cumul de rejets provient des dispositions durables de lignes distinctes : une tentative ne le remet pas à zéro et un retry ne compte pas deux fois la même ligne.

## Alternatives et conséquences

Un checkpoint écrit avant la cible risque de masquer une perte ; l'écrire après laisse une fenêtre incertaine. Un journal de preuve dans la cible modifierait les hypothèses de droits ou de structure. La proposition garde ces contraintes mais peut ne pas attribuer toutes les écritures après panne.

## Qualification et questions ouvertes

Les expériences rapportées ont observé des coupures avant commit et après interception d'une réponse cible, une résolution prudente, ainsi qu'une finalisation interne synthétique avec dispositions, compteur et checkpoint. Au commit `05507fc`, un parcours coordonné a également relié commit cible incertain, finalisation multi-lignes et répétitions. Voir le [bilan provisoire de SPIKE-01](../SPIKE_01_BILAN_PROVISOIRE.md) pour les limites et la traçabilité. Le bilan métier complet, les seuils dans ce parcours et les comportements des composants du produit restent à qualifier.

Définir les preuves recevables, la résolution d'une cible indisponible et le protocole de finalisation. Injecter une panne avant commit, après commit et avant checkpoint, une confirmation perdue et une erreur SQL non isolable ; vérifier la cible et le bilan indépendamment. Mesurer les stratégies d'isolation.
