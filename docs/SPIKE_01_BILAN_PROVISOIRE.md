# SPIKE-01 — Bilan provisoire des expériences

**Date du bilan :** 2026-12-03  
**Statut :** en cours ; critères de qualification complets non établis.  
**Origine des observations :** sorties communiquées par l'utilisatrice dans la conversation de travail. Ce fichier synthétise ces comptes rendus ; il ne remplace pas des journaux complets, horodatés et rattachés à des empreintes d'images.

## Environnement connu

Les expériences ont été lancées sur le portable de développement dans Ubuntu WSL 2, avec Docker Desktop sur Windows 11. Le portable a 16 Go de mémoire annoncée. Les vérifications communiquées pour le premier essai indiquent Docker Engine 29.10.1 et PostgreSQL 18.4 (Debian 18.4-1.pgdg13+1, x86_64), au commit `3d7d9a6`. Les essais SQLAlchemy ont affiché SQLAlchemy 2.0.58 et Psycopg 3.3.9. Le fichier Compose et les conteneurs Python désignent respectivement PostgreSQL `18.4` et Python `3.14.2` ; les digests et la version de Python effectivement exécutée n'ont pas été fournis pour chaque essai. Les versions et ressources exactes restent donc à consigner pour une campagne finale reproductible.

Les tests utilisent des données synthétiques ; certaines lignes sont conservées dans `public.experimental_clients`. Les tables internes temporaires sont normalement supprimées par les scripts ; une interruption peut en laisser. Ne pas utiliser ces expériences sur une cible réelle. Les identifiants aléatoires permettent des répétitions, mais les fixtures ne sont pas strictement déterministes au sens de la convention générale de [SPIKES.md](SPIKES.md).

## Observations communiquées

| Périmètre observé | Résultat rapporté | Limite principale |
| --- | --- | --- |
| Verrou PostgreSQL, commit, rollback et fin de session | Le concurrent reste exclu tant que la session détient le verrou ; fermeture ou terminaison libère le verrou ; les transactions ne le libèrent pas. | Tests ciblés avec `psql` ; ils ne prouvent pas le comportement du produit ni des participants non coopératifs. |
| `NullPool`, SQLAlchemy et Psycopg | Fermeture physique constatée, invalidation après terminaison, rollback exigé avant reconnexion et nouvelle session. | Le garde de continuité reste expérimental ; la configuration finale du worker et de ses connexions n'est pas qualifiée. |
| Droits de la fixture | Lecture et insertion permises, modification et suppression refusées ; terminaison d'une session administrateur refusée, terminaison d'une autre session du même rôle permise. | Contrôles limités aux objets et sessions testés ; pas d'inventaire exhaustif des droits ou des rôles hérités. |
| Coupure avant commit et réponse cible interceptée | Ligne absente avant commit ; ligne conforme présente après interception de la réponse du commit ; lecture indépendante sous verrou. | Les coupures utilisent un proxy expérimental ; elles ne couvrent pas toutes les pertes réseau. |
| Intention, résolution et finalisation | Au commit `f21d564`, le parcours coordonné rapporté finalise un checkpoint, une disposition conforme et deux rejets synthétiques ; une répétition concurrente et une répétition incompatible sont contrôlées. | Bilan limité à trois fixtures ; aucun moteur de mapping ni seuil intégré au parcours ; refus incompatible orchestré par le test. |
| Workers coordonnés | Aux commits `70ef9e3`, `02ee40f`, `e9d4a4a`, `c412357` et `f21d564`, les sorties rapportées couvrent suspension, reprise, reconnexion refusée, interruption du remplaçant, réponses perdues, divergence, perte de canal et arrêt après commit cible incertain. | Autorité et continuité sont simplifiées ; aucun service API métier ni preuve que tous les chemins du futur worker respectent le protocole. |
| Arrêt et révocation | Aux commits `1095e9f` puis `4bec84d`, les quatre ordres de concurrence ont été rapportés comme réussis ; une répétition locale après révocation est refusée. | Le worker utilise une table interne simplifiée ; aucune redélivrance RabbitMQ ni panne pendant ces arbitrages. |

La sortie des essais a été examinée dans la conversation ; les fichiers de sortie bruts, les dates exactes de chaque cas et les empreintes des images ne sont pas archivés dans ce dépôt. Les versions des scripts ont évolué entre les essais : les résultats d'un commit ne doivent pas être attribués automatiquement à une version ultérieure non rejouée.

## Comparaison aux critères de SPIKE-01

| Critère | État provisoire | Travail restant |
| --- | --- | --- |
| Aucun effet de B tant que A détient le verrou | Observé sur les scénarios coordonnés. | Rejouer dans la campagne finale avec preuves et configuration figée. |
| Pas d'écriture tardive de A après reprise | Observé dans les parcours du prototype, avec contrôle indépendant de la cible. | Le refus après reconnexion est une branche explicite ; démontrer qu'aucun chemin du protocole intégré ne réutilise une autorisation ou une connexion invalidée. |
| Aucun doublon ni écriture hors lot autorisé | Observations sur les parcours synthétiques, avec finalisation concurrente multi-lignes au commit `f21d564`. | Vérifier les chemins d'exécution et de répétition du futur worker et rattacher le bilan complet à ses identités métier. |
| Intention d'arrêt conservée | Observée dans le worker de décision et dans le parcours coordonné après commit cible incertain. | Tester une interruption pendant l'enregistrement de l'arrêt et la clôture du parcours métier. |
| Effets incertains résolus ou signalés avant progression | Présence conforme, divergence et perte de canal observées dans les workers coordonnés ; arrêt réel de la cible testé séparément. | Combiner l'indisponibilité générale avec les workers coordonnés ; conserver le créneau tant que la résolution ne peut être établie. Une divergence constatée est rejetée sans modification, selon ADR 0004. |
| Fin de session non établie : travail bloqué | Verrou détenu et intervention administrative distincte observés. | Démontrer explicitement l'état interne bloqué et la conservation du créneau lorsque la fin ne peut être établie ; inclure une reprise répétée. |
| Connexion verrouillée non rendue au pool / ancienne autorisation non réutilisée | `NullPool` et invalidation observés dans des cas ciblés. | Vérifier les invariants de cycle de vie dans le protocole intégré, y compris les tentatives de réutilisation et les échecs. |

La révocation avant engagement a été testée dans un modèle de worker distinct du prototype de reprise. L'arrêt après engagement et la finalisation multi-lignes ont depuis été combinés séparément avec un commit cible incertain. Le contrôle de répétition incompatible est orchestré sous verrou dans le test ; il n'est pas encore implémenté dans une API métier. La campagne détaillée ci-dessous précède ces derniers changements et ne les prouve pas.

Une revue ultérieure a identifié une limite plus précise du test de reconnexion : avant l'ajout du contrôle commun de continuité, la commande spéciale de diagnostic refusait l'ancien jeton, mais le chemin normal d'écriture n'était pas exercé dans ce cas et pouvait accepter le tuple encore courant après reconnexion. La campagne précédente ne prouve donc pas cette protection. Le prototype a été modifié pour lier localement l'autorisation à l'objet de connexion et tester la commande normale après reconnexion ; ce contrôle reste distinct d'une garantie du futur produit.

Depuis cette revue, l'utilisatrice a communiqué une exécution réussie des onze cas coordonnés au commit `05507fc` : le cas de reconnexion a exercé la commande normale d'écriture et confirmé indépendamment l'absence de ligne. Le dernier cas a également vérifié une demande répétée de verrou, sa libération unique et le refus de l'ancienne autorisation après réacquisition sur la même connexion. Ces observations portent sur le prototype et une sortie communiquée ; elles ne démontrent pas tous les chemins du futur worker. La campagne des douze scénarios n'a pas été rejouée et archivée sur ce commit dans les éléments communiqués.

## Décision de qualification provisoire

Les ADR [0003](adr/0003-exclusion-des-ecritures-cibles.md) et [0004](adr/0004-preuves-et-commits-incertains.md) passent de « non testé » à **partiellement testé sur prototype**, sans qualification globale. Leurs décisions restent acceptées, sous réserve de leurs limites existantes ; ce changement de statut ne valide pas le MVP ni une implémentation de production.

La conclusion globale de SPIKE-01 reste **non concluante** tant que les preuves ne couvrent pas les critères du protocole dans un périmètre et une version précisément figés. En particulier, il reste à établir la conservation du créneau quand la fin de session ne peut être démontrée, à relier la révocation aux scénarios de reprise et à vérifier le cycle complet d'autorité, la clôture sûre et le bilan métier. Le test d'indisponibilité générale de la cible reste distinct des workers coordonnés. La conformité des futures API et du produit devra être testée séparément.

La feuille de route autorise à préparer SPIKE-02 en parallèle ; une absence de qualification de SPIKE-01 ne doit pas être présentée comme une réussite, ni servir de preuve pour les premières écritures du produit. Une décision de passage à un autre spike conserve ces écarts ouverts.

## Prochaine tranche proposée

1. Rejouer la campagne de collecte sur le commit courant et examiner ses journaux ; elle inclura la version récente du prototype coordonné, mais pas automatiquement tous les scénarios isolés ni l'arrêt réel de la cible.
2. Examiner les limites restantes : indisponibilité générale combinée aux workers, panne pendant l'enregistrement de l'arrêt, contrôle de session et d'autorité par les véritables composants, clôture sûre et bilan complet.
3. Réaliser une revue critère par critère avec code figé, versions, digests et preuves ; qualifier un ADR seulement pour le périmètre effectivement démontré. Les tests de produit intégré restent distincts de cette expérimentation.

Ces étapes sont des regroupements de travail, pas une estimation garantie du nombre de tests restant. Tout résultat manquant ou incohérent reste non concluant ; la qualification finale peut exiger d'autres scénarios.

## Campagne de collecte proposée

### Deuxième campagne du 3 décembre 2026

Une deuxième campagne a été lancée depuis un dépôt propre au commit `0c7ca7eea9aff3bea4e16465d6f97243f9d95c7d`. L'utilisatrice rapporte que les douze scénarios sélectionnés ont terminé avec le code zéro. Les fichiers sont conservés sur le portable dans `.local/qualification/spike01/20261203T203848Z_e75d58/`.

L'extrait communiqué du journal `09-coordinated-workers.log` confirme notamment l'arrêt conservé après commit cible incertain, puis la finalisation intégrée d'un checkpoint et de trois dispositions, dont deux rejets synthétiques : une répétition concurrente a attendu le verrou, et une répétition incompatible a été refusée sous verrou avant l'écriture du lot suivant. Les autres journaux complets de cette campagne n'ont pas tous été transmis ni revus individuellement.

L'extrait d'environnement indique Linux WSL 2 `6.18.58.1-microsoft-standard-WSL2`, glibc `2.43`, Python hôte `3.14.4`, Docker Engine `29.10.1` et Compose `v5.8.1`. Les identifiants d'images de cette seconde collecte n'ont pas été communiqués dans l'extrait examiné ; ceux de la première campagne ci-dessous ne doivent pas lui être attribués sans vérification. La cible indisponible par arrêt du service reste un essai séparé. **Ces résultats ne qualifient pas SPIKE-01 dans son ensemble.**

### Campagne exécutée le 3 décembre 2026

Une campagne a été exécutée à partir du dépôt propre au commit `147211a2dd82d3cf4e66b746d8df9fe629cd1321`. L'utilisatrice a communiqué un bilan indiquant que les douze scénarios sélectionnés ont terminé avec le code zéro. Les journaux détaillés sont conservés sur le portable dans `.local/qualification/spike01/20261203T201432Z_2d67d7/` ; ils n'ont pas tous été transmis ni revus individuellement pour ce bilan.

L'environnement communiqué indique Linux WSL 2 `6.18.58.1-microsoft-standard-WSL2`, glibc `2.43`, Python hôte `3.14.4`, Docker Engine `29.10.1`, Compose `v5.8.1` et `MemTotal: 7714688 kB`. Les deux PostgreSQL et RabbitMQ étaient signalés `healthy` lors de la collecte. Les identifiants d'images rapportés sont :

| Image inspectée lors de la campagne | Identifiant SHA-256 rapporté |
| --- | --- |
| `postgres:18.4` | `a02db8cac496f15b094798a38254f14d6e00741f709360e5e00bb6668ea31636` |
| `python:3.14.2-slim` | `1a3c6dbfd2173971abba880c3cc2ec4643690901f6ad6742d0827bae6cefc925` |
| `synapsia-experimental-spike01-python` | `c0331ee5644e5a2571512227aeed5da1a15fd0494a91f8cfe012a9182af318c8` |
| `synapsia-experimental-spike01-recovery` | `9a5a4c51a2683876000a4cfa3e2358a1a9057835e2cbe3520db647c7238ad0fd` |
| `synapsia-experimental-spike01-coordination` | `4254b6240b04b52d7f1c18ecd5ca09b58ee98a06bcc3c246e0550d59ab046d36` |

Ces valeurs correspondent aux images inspectées par la campagne ; le bilan communiqué ne fournit pas une attestation indépendante de l'image effectivement utilisée par chaque conteneur. L'arrêt réel de la cible avait été rapporté réussi séparément au commit `72e014d` ; il ne fait pas partie des douze scénarios rejoués dans cette campagne. La campagne utilise toujours des clés aléatoires et ne couvre pas tous les critères du protocole. **SPIKE-01 et les ADR concernés restent non qualifiés dans leur ensemble.**

### Rejouer la collecte

Après synchronisation du dépôt et construction des images expérimentales nécessaires, lancer depuis Ubuntu à la racine du dépôt :

```bash
python3 scripts/experimental/spike01_campaign.py
```

La campagne rejoue une sélection de scénarios sans arrêter volontairement `postgres-target`. Elle enregistre l'état Git, les versions disponibles, les identifiants et digests d'images disponibles ainsi que les sorties dans `.local/qualification/spike01/`, ignoré par Git. Elle s'arrête au premier scénario en échec ou en délai dépassé. La campagne modifie les fixtures expérimentales et y conserve des lignes synthétiques ; ne pas l'exécuter sur une cible réelle ou en parallèle d'autres expériences. Construire préalablement `spike01-python`, `spike01-recovery` et `spike01-coordination` avec Docker Compose.

Le bilan indique les codes de sortie, pas une qualification. Le scénario d'indisponibilité réelle de la cible reste séparé et doit être effectué et documenté explicitement. Les identifiants sont aléatoires, certains digests peuvent être absents et des exigences restent à démontrer. Vérifier les fichiers avant partage : ils ne contiennent pas intentionnellement de secrets, mais peuvent contenir des chemins locaux et des identifiants synthétiques. Ne jamais ajouter `.local/` au dépôt.
