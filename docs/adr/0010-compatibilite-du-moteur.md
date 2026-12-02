# ADR 0010 — Compatibilité des sémantiques du moteur et reprise

**Statut :** Accepté  
**Date de décision :** 2026-12-02 — principe retenu ; qualification technique distincte.
**Qualification :** Non testé  
**Date :** 2026-12-02  
**Références :** TS-11, AR-05/07, EF-030/032/071, ENF-003.  
**ADR liés :** [0005](0005-contrats-interservices.md), [0007](0007-traitement-csv-et-memoire.md).

## Contexte

Une révision figée ne suffit pas à garantir une reprise reproductible si la lecture CSV, les transformations, les comparaisons ou le calcul de signature changent après une mise à jour.

## Décision proposée

Identifier et conserver avec chaque révision les versions des sémantiques pertinentes : lecture CSV, transformations et comparaisons, signature de schéma et contrats, indépendamment de la version commerciale de Synapsia. Vérifier explicitement la compatibilité du moteur disponible avant simulation et reprise, et conserver les résultats de cette vérification dans les faits appropriés.

Si une reprise ne peut plus préserver la sémantique approuvée, la bloquer sans modifier silencieusement la révision. La reprise reste possible si un environnement compatible est rendu disponible et que les autres préconditions sont rétablies ; sinon, préparer une nouvelle révision, simulation, approbation et exécution indépendante. Le prototype n'exige pas de maintenir plusieurs versions du moteur simultanément.

## Alternatives et conséquences

Ne conserver que la version commerciale est plus simple, mais ne décrit pas les changements sémantiques des dépendances ou règles. Maintenir systématiquement plusieurs moteurs faciliterait certaines reprises au prix d'une exploitation et d'une qualification supplémentaires. Le blocage explicite privilégie la reproductibilité, au prix d'interventions possibles lors des mises à jour.

## Qualification et questions ouvertes

Définir l'identité de chaque sémantique, la matrice de compatibilité et le traitement des correctifs compatibles. Tester une reprise compatible, une incompatibilité détectée avant écriture, le rétablissement d'un environnement compatible et le parcours de nouvelle révision. Vérifier aussi la compatibilité des artefacts de préparation et des sauvegardes ; aucune version n'est qualifiée par ce document.
