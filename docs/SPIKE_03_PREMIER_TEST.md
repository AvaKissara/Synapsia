# SPIKE-03 — Fixtures et attentes de référence initiales

Cette première tranche prépare des données synthétiques pour [SPIKE-03](SPIKES.md#spike-03--lecture-csv-transformations-et-ressources). Elle ne contient pas encore le parseur candidat, le moteur Polars ou leurs comparaisons et ne qualifie aucun ADR.

## Générer les fichiers

Depuis la racine du dépôt, avec Python 3 :

```bash
python3 scripts/experimental/spike03_fixtures.py
```

Les fichiers et `manifest.json` sont créés dans `.local/spike03/fixtures/`, ignoré par Git. Une seconde exécution ne modifie pas les fichiers identiques ; si un fichier attendu existe avec un autre contenu, la génération s'arrête sans l'écraser. `--output CHEMIN` permet de choisir un autre dossier ; utiliser uniquement un emplacement prévu pour ces données synthétiques.

Les fichiers sont déterministes : noms, octets, empreintes SHA-256, paramètres CSV et attendus ne dépendent ni de l'heure ni d'identifiants aléatoires. Le manifeste ne contient pas de secrets. Les catégories de rejet sont des **codes de travail expérimentaux**, pas des contrats d'erreur déjà adoptés pour le produit.

## Attendus de référence

Les résultats attendus sont spécifiés directement dans le générateur, sans calculer ces résultats avec le parseur ou le moteur candidat. Ils couvrent :

- BOM initial, séparateur point-virgule, fins CRLF, champ multiligne, guillemets échappés et numéros logiques ;
- en-tête seul et champs vides acceptés ; fichiers vides, en-têtes invalides, largeur incorrecte, ligne physique vide, guillemet non fermé et UTF-8 invalide refusés ;
- bornes 16 384/16 385 octets UTF-8 sur un champ et un nom d'en-tête, en ASCII et multioctets, avec guillemet logique échappé ; le manifeste indique taille et empreinte de la valeur logique ;
- doublons de clé après `trim` aux enregistrements 1 et 101, avec une date invalide sur le second : les deux lignes doivent participer au contrôle de doublons et compter chacune une seule fois dans le bilan des lignes rejetées ; la taille de lot illustrative est 100 ;
- deux clés Unicode visuellement proches mais de séquences distinctes, sans normalisation implicite.

Le manifeste distingue identité du fichier par empreinte, identifiant expérimental de révision et numéro logique. Il ne valide pas à lui seul la collation réelle de la cible. Les valeurs de grande taille sont représentées par leur taille logique et leur empreinte pour éviter de les dupliquer dans le manifeste.

## Comparer le premier candidat

Après génération des fixtures :

```bash
python3 scripts/experimental/spike03_compare.py
```

Le comparateur vérifie l'empreinte de chaque fichier, puis appelle le candidat fondé sur `csv.reader` et compare son résultat aux attendus du manifeste. Le cas de doublons utilise un mapping expérimental fixe (`trim` de la clé et validation séparée d'une date) ; ce n'est pas encore le moteur déclaratif de Synapsia. Les codes de rejet sont expérimentaux.

Le candidat conserve les enregistrements en mémoire et utilise temporairement `csv.field_size_limit`, qui est global au processus. Il ne qualifie donc ni un traitement concurrent ni la mémoire à l'échelle du MVP. Le `stat` initial n'empêche pas une modification ultérieure du fichier ; la vérification d'immuabilité et l'identité complète de révision restent à intégrer. Le mode strict du module standard n'a pas encore été démontré pour toutes les formes CSV mal formées ; seules les structures couvertes par les fixtures peuvent être considérées comme testées. La comparaison concerne seulement ces cas, sans base cible ni Polars. Les erreurs d'E/S et les divergences entraînent un échec plutôt qu'un succès supposé.

## Travail restant

Ajouter les cas de clés composites, entiers et décimaux aux limites, paramètres et valeurs transformées aux bornes ENF-017, ainsi que les erreurs de configuration et expansions. Puis comparer les stratégies Python/Polars envisagées, tester les artefacts et mesurer temps, mémoire et stockage sur charges nominales et défavorables. Les cas présents ne constituent ni une campagne de performance ni une qualification ER-01.
