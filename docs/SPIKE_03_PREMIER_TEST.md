# SPIKE-03 — Fixtures et attentes de référence initiales

Cette tranche prépare des données synthétiques et un candidat expérimental pour [SPIKE-03](SPIKES.md#spike-03--lecture-csv-transformations-et-ressources). Elle ne qualifie aucun ADR. La première comparaison, rapportée sur le portable au commit `8da9820`, a réussi les 21 cas initiaux.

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

## Clés composites et nombres

Ce jeu distinct explore des entiers signés de 64 bits, des décimaux de précision 5 et d'échelle 2 et une clé composite après transformation. Les attendus sont déclarés dans le générateur ; ils ne sont pas calculés à partir du candidat.

```bash
python3 scripts/experimental/spike03_numeric_fixtures.py
python3 scripts/experimental/spike03_numeric_compare.py
```

Les fichiers sont placés dans `.local/spike03/numeric/` ; le générateur refuse d'écraser un fichier différent. Il accepte `--output CHEMIN` et le comparateur accepte `--fixtures CHEMIN`. Les règles expérimentales exigent un format numérique explicite et refusent les décimales qui nécessiteraient un arrondi ; des zéros supplémentaires restent acceptés. Le fichier composite contient 102 lignes, dont deux doublons de part et d'autre d'une frontière illustrative à 100 lignes. Une date invalide ne retire pas sa clé du contrôle des doublons et chaque ligne rejetée n'est comptée qu'une fois.

Ces exemples ne démontrent ni les règles complètes de conversion du produit, ni les conversions ou collations d'une base cible. Les deux clés Unicode de séquences distinctes restent distinctes dans ce candidat Python, sans préjuger de la collation PostgreSQL. Polars et les performances ne sont pas évalués.

## Doublons globaux et frontières de lots

```bash
python3 scripts/experimental/spike03_global_batches.py
```

Le scénario construit 1 205 lignes synthétiques, trois groupes de clés composites dupliquées répartis sur plusieurs frontières de lots, deux clés invalides et trois dates invalides, dont deux sur des doublons. Les attendus sont déclarés dans le scénario : 13 lignes rejetées distinctes et 1 192 lignes sélectionnées. L'analyse Python est effectuée sur tout le fichier avant une sélection simulée avec des lots de 100, 500 puis 1 000 lignes. Les deux formes Unicode de la fixture restent distinctes. Un test montre qu'une analyse du seul premier lot manquerait un doublon de la ligne 1.

Il n'y a aucune insertion ni base cible ; les sélections ne sont pas des écritures confirmées. La collation PostgreSQL, les limites de mémoire, les seuils de rejets et la reprise transactionnelle ne sont pas exercés par ce scénario. L'analyse utilise le prototype Python en mémoire et ne qualifie pas le traitement complet du produit.

## Clés globales et collation PostgreSQL C

Sur l'environnement Docker expérimental, après démarrage de `postgres-target` et construction de l'image `spike01-coordination` :

```bash
docker compose --profile tools run --rm --no-deps spike01-coordination /workspace/spike03_pg_collation.py
```

Le scénario recrée la fixture de 1 205 lignes et effectue l'analyse globale avant écriture. Dans deux tables synthétiques à noms aléatoires de la cible expérimentale, il compare les groupes de clés transformables à un groupement PostgreSQL sur une colonne `text COLLATE "C"`, puis insère les lignes sélectionnées avec des lots de 100, 500 et 1 000. Une autre connexion vérifie les valeurs, l'absence des 13 lignes rejetées et les deux clés Unicode distinctes. Les groupes et références attendus sont déclarés dans la fixture ; les valeurs transformées comparées en cible sont issues du prototype Python, sans oracle indépendant complet de transformation. Une tentative de réinsertion exacte est refusée par la clé primaire composite et annulée.

Les deux tables sont créées avec le compte administrateur cible expérimental et supprimées en fin normale ; elles peuvent rester présentes après interruption brutale. Les `TRUNCATE` ne visent que la table synthétique créée par ce scénario. Ce test n'utilise ni une table métier existante, ni le compte d'écriture limité, ni le protocole de verrou et d'autorité de SPIKE-01. Il ne teste pas les collisions avec des données cibles préexistantes, le seuil de rejets ou la reprise transactionnelle du produit. SPIKE-03 reste non qualifié.

## Clés préexistantes en cible

Sur l'environnement Docker expérimental, après démarrage de `postgres-target` et construction de l'image `spike01-coordination` :

```bash
docker compose --profile tools run --rm --no-deps spike01-coordination /workspace/spike03_pg_existing.py
```

Une table synthétique à clé composite et collation `C` est préremplie avec cinq lignes conformes et cinq divergentes. Le compte d'essai `synapsia_writer` reçoit uniquement les droits `SELECT` et `INSERT` sur cette table. Le scénario traite 1 000 lignes en lots de 100 : il attend 990 insertions, cinq constats conformes et cinq conflits `TARGET_CONFLICT`. Une connexion indépendante compare toutes les valeurs et origines ; une répétition doit produire zéro nouvelle insertion, 995 constats conformes et les cinq mêmes conflits.

La table est créée par l'administrateur cible expérimental et supprimée en fin normale ; une interruption brutale peut la laisser en place. Ce scénario ne met pas en œuvre le verrou cible de SPIKE-01, le seuil de rejets, la révocation ou la reprise après transaction incertaine. Il ne teste pas d'écriture concurrente entre lecture et insertion. Les valeurs sont déterministes, mais la source et une partie de l'oracle proviennent du même générateur ; ce n'est pas une qualification du moteur ou de la fixture D03 complète. SPIKE-03 reste non qualifié.

## Insertion concurrente en cible

```bash
docker compose --profile tools run --rm --no-deps spike01-coordination /workspace/spike03_pg_target_race.py
```

Après une lecture constatant une clé absente, une seconde transaction insère cette clé sans encore valider. Une connexion indépendante doit observer le blocage de l'insertion du worker via `pg_blocking_pids`. Si la seconde transaction valide une valeur conforme ou divergente, le worker utilise `ON CONFLICT DO NOTHING`, relit la ligne et rapporte respectivement `PRESENT_CONFORME` ou `TARGET_CONFLICT`. Si elle annule, le worker insère la ligne. L'observateur vérifie chaque fois la valeur et l'origine de l'unique ligne.

L'expérience utilise explicitement `READ COMMITTED` : la relecture après conflit est une nouvelle instruction et dispose d'un nouvel instantané. Le scénario est distinct du candidat précédent `spike03_pg_existing.py`, qui ne gère pas encore cette course. Il ne démontre ni stabilité en présence de modifications ou suppressions ultérieures, ni verrou métier, preuve d'attribution après commit incertain ou gestion de reprise. La table cible synthétique est créée par l'administrateur puis supprimée en fin normale ; le worker utilise le rôle expérimental limité à `SELECT` et `INSERT`. Une interruption brutale peut laisser la table. SPIKE-03 reste non qualifié.

## Course cible et confirmation de commit perdue

Sur l'environnement Docker expérimental, avec `postgres-internal` et `postgres-target` démarrés :

```bash
docker compose --profile tools run --rm --no-deps spike01-coordination /workspace/spike03_pg_race_commit_loss.py
```

Une intention synthétique est enregistrée dans la base interne. Le worker prend un verrou cible expérimental et constate une clé absente ; une autre transaction insère cette clé et le blocage de l'insertion du worker doit être observé. Dans les deux premiers cas, l'autre transaction valide une valeur conforme ou annule et laisse le worker insérer. Dans le troisième, elle valide une valeur divergente : le worker constate `TARGET_CONFLICT` sans insertion. Un proxy intercepte ensuite la réponse COMMIT de la transaction du worker. La reprise acquiert le verrou et constate la ligne sans réinsertion ; elle enregistre `present_conforme_origine_incertaine` pour les lignes conformes et `rejet_divergence` pour la ligne divergente. Une connexion indépendante vérifie l'unique ligne et son origine synthétique.

Le résultat provisoire de l'instruction est vérifié par le test, mais n'est pas conservé comme preuve de commit pour la reprise. La colonne d'origine sert uniquement à l'observation indépendante et ne détermine pas la disposition. L'acteur externe ne participe pas au verrou expérimental. Ce scénario ne teste ni l'autorité complète de SPIKE-01, ni la persistance du produit ; les deux tables synthétiques sont supprimées en fin normale et peuvent rester après interruption brutale. SPIKE-03 reste non qualifié.

## Lot mixte et commit cible incertain

Sur l'environnement Docker expérimental, avec les deux bases PostgreSQL démarrées :

```bash
docker compose --profile tools run --rm --no-deps spike01-coordination /workspace/spike03_pg_mixed_batch.py
```

Le scénario prépare quatre lignes : une cible préexistante conforme, une divergente et deux absentes. Le worker obtient un verrou cible expérimental ; la confirmation du commit de son lot est interceptée. La reprise relit les quatre lignes sous verrou, classe les trois lignes conformes avec attribution incertaine et la divergente comme rejet, puis finalise dispositions, compteur et checkpoint dans une transaction interne. Pour un lot interne synthétique distinct, une coupure avant envoi du commit conduit la reprise à constater l'absence du bilan et à le finaliser une fois. Sur le lot initial, la réponse COMMIT d'une autre finalisation est interceptée ; une nouvelle connexion relit le bilan durable avant de répéter la demande. Deux répétitions identiques sont ensuite concurrentes et leur blocage est observé par PostgreSQL. Une répétition avec un motif différent est refusée. La ligne divergente porte deux motifs synthétiques, mais ne compte qu'une fois dans le compteur de rejets.

Le second motif `fixture_rule` est une observation synthétique fixée pour tester le comptage, pas une validation métier implémentée. L'origine enregistrée dans la cible ne sert qu'à la vérification indépendante et ne détermine pas les dispositions de reprise. Le scénario ne reprend pas la course d'insertion précédente, ne qualifie pas l'autorité complète de SPIKE-01 ni un seuil de rejets, et n'établit pas l'origine des insertions après perte de confirmation. Les tables synthétiques sont supprimées en fin normale ; une interruption brutale peut les laisser présentes. SPIKE-03 reste non qualifié.

## Lot mixte résolu et seuil de rejets

Sur l'environnement Docker expérimental, avec les deux bases PostgreSQL démarrées :

```bash
docker compose --profile tools run --rm --no-deps spike01-coordination /workspace/spike03_pg_mixed_threshold.py
```

Le scénario confirme d'abord un lot cible, puis provoque une perte de confirmation sur un lot mixte. Une reprise sous verrou résout ce lot et finalise un rejet distinct, ce qui atteint sans dépasser le seuil expérimental de 1. Le lot suivant rencontre une nouvelle divergence et prépare une insertion ; la répétition de rejets est dédupliquée, le cumul atteint 2 et la transaction cible du lot déclencheur est annulée avant commit. Le cumul et l'arrêt sont enregistrés, une garde refuse le lot suivant et une connexion indépendante vérifie la conservation du lot confirmé ainsi que l'absence de l'insertion annulée.

Le résultat du commit perdu est résolu comme présence conforme à attribution incertaine ; il ne devient pas une insertion confirmée. Le second motif du rejet mixte est synthétique. Le compteur, l'arrêt et la garde sont des modèles pilotés par le scénario, sans API, autorité complète ou transaction distribuée entre les deux bases. Le scénario ne traite pas de panne pendant l'enregistrement de l'arrêt ni d'un dépassement établi après commit. Les tables synthétiques sont supprimées en fin normale et peuvent rester après interruption brutale. SPIKE-03 reste non qualifié.

## Dépassement constaté après commit cible

Sur l'environnement Docker expérimental, avec les deux bases PostgreSQL démarrées :

```bash
docker compose --profile tools run --rm --no-deps spike01-coordination /workspace/spike03_pg_postcommit_threshold.py
```

Deux cas synthétiques distinguent un commit cible confirmé au worker et une réponse COMMIT interceptée. Un contrôle de divergence est **volontairement retardé après le commit** pour simuler un dépassement établi tardivement ; cela ne définit pas la conduite normale des contrôles avant commit. Le cumul de rejets distincts passe de 1 à 2 pour un seuil de 1, l'arrêt est enregistré et le lot suivant est refusé. Les écritures déjà validées et la ligne divergente sont vérifiées par une autre connexion ; une répétition ne recompte pas le rejet. La disposition est `inserted_confirmed` avec confirmation et `present_conforme_origine_incertaine` après réponse perdue.

La garde, le retard du contrôle et l'état interne sont des modèles pilotés par le test ; ils ne démontrent ni autorisation complète, ni panne pendant l'enregistrement de l'arrêt, ni seuil du moteur réel. Les tables synthétiques sont supprimées en fin normale et peuvent rester après interruption brutale. SPIKE-03 reste non qualifié.

## Interruption du bilan de dépassement après commit

Sur l'environnement Docker expérimental, avec les deux bases PostgreSQL démarrées :

```bash
docker compose --profile tools run --rm --no-deps spike01-coordination /workspace/spike03_pg_threshold_stop_loss.py
```

Après une confirmation de commit cible perdue et une divergence constatée tardivement, le scénario prépare dans la base interne l'arrêt, le compteur de deux rejets, le checkpoint et la disposition à attribution incertaine. Il coupe le canal interne avant envoi du commit dans un cas et intercepte la réponse COMMIT dans l'autre. Une nouvelle transaction relit l'état après obtention du verrou de ligne : elle finalise le bilan absent ou reconnaît le bilan déjà validé. La garde expérimentale refuse le lot suivant avant et après résolution ; une autre connexion vérifie les lignes cibles et l'absence de la ligne du lot suivant.

Le statut `pending_resolution` et la garde sont des modèles synthétiques préalablement enregistrés : l'expérience ne démontre pas qu'ils sont imposés par l'API ou le protocole d'autorité du produit. Le contrôle de divergence est volontairement retardé pour simuler un dépassement établi après commit ; il ne remplace pas les contrôles normaux avant commit. Les deux bases ne participent pas à une transaction commune. Le proxy provoque des coupures de canal, pas une panne d'alimentation ; les tables synthétiques sont supprimées en fin normale et peuvent rester après interruption brutale. SPIKE-03 reste non qualifié.

## Limites de transformation

```bash
python3 scripts/experimental/spike03_transform_limits.py
```

Ce prototype indépendant teste 10/11 opérations, des paramètres ASCII et multioctets à 16 384/16 385 octets, des sorties à 65 536/65 537 octets, les expansions successives et le dépassement sur une valeur utilisée comme clé. Il vérifie chaque étape, même si une opération ultérieure réduirait la valeur. Les attentes sont écrites explicitement dans le scénario. Pour `replace`, le nombre d'occurrences et la taille UTF-8 prévue sont calculés avant la construction du résultat ; un test vérifie que le remplacement n'est pas appelé en cas de dépassement.

Les opérations `append` et `replace` sont des outils de test, pas un catalogue validé. La recherche vide est ici signalée comme non prise en charge : ce choix expérimental ne décide pas de son comportement produit. Les entrées de ces scénarios sont petites et construites en mémoire ; ni la mémoire agrégée, ni les autres opérations, ni les chemins réels de simulation et d'exécution ne sont qualifiés.

## Comparaison exploratoire avec Polars

Dans un environnement virtuel local au projet :

```bash
python3 -m venv .local/spike03/venv
.local/spike03/venv/bin/python -m pip install polars==1.32.3
python3 scripts/experimental/spike03_fixtures.py
.local/spike03/venv/bin/python scripts/experimental/spike03_polars_compare.py
```

Ce test lit les 21 fixtures directement avec Polars, après vérification de leur empreinte et de la référence Python. Il compare le statut, les valeurs et références présentes dans le manifeste, ainsi qu'un groupement Polars des doublons globaux. Le type d'une exception est affiché, mais son motif n'est pas assimilé à celui de la référence. Les dates, le bilan des rejets, les clés composites et décimaux ne sont pas encore comparés avec Polars.

Les divergences sont des observations de la lecture brute, attendues ou non : le script les affiche et termine avec le code 0 si l'expérience a pu être menée à terme. Un échec de vérification ou de lecture du manifeste produit un code non nul ; Polars absent produit le code 2. Une lecture brute divergente ne satisfait pas les règles métier sans adaptation et vérification supplémentaires. Les dépendances et la version Polars choisie ici sont expérimentales. Les mesures de ressources et l'identité de la version de fichier en cours de lecture restent à traiter.

## Lecture Python et groupement Polars

Après génération des deux jeux de fixtures et installation de Polars dans l'environnement ci-dessus :

```bash
python3 scripts/experimental/spike03_fixtures.py
python3 scripts/experimental/spike03_numeric_fixtures.py
.local/spike03/venv/bin/python scripts/experimental/spike03_hybrid_compare.py
```

Le prototype vérifie les 21 fixtures avec le candidat CSV Python et leurs attendus. Pour les fichiers acceptés, il transfère les valeurs et références logiques vers Polars sans relire le CSV avec Polars, puis compare les données transmises. Polars regroupe les clés simples et composites sur l'ensemble des lignes ; la date invalide ne retire pas sa clé de l'analyse. La conversion entière et la validation de date de ces exemples restent effectuées par les fonctions Python expérimentales. Les groupes, dates invalides, clés invalides et rejets uniques sont comparés aux attendus pertinents. Le jeu numérique est utilisé ici uniquement pour sa fixture de clé composite : les décimaux ne sont pas traités par Polars.

Ce n'est pas encore une stratégie de production : le lecteur Python et les DataFrames conservent les données en mémoire, et le fichier est lu plusieurs fois après vérification de son empreinte sans garantie d'immuabilité entre lectures. Le nom `__logical_number` est réservé dans ce seul prototype ; cette restriction n'est pas une règle produit. Les limites de transformation, ressources, artefacts et chemins de simulation/exécution restent à intégrer et qualifier. Toute divergence constatée arrête le script avec un code non nul.

## Identité et artefact expérimental

```bash
python3 scripts/experimental/spike03_artifact_identity.py
```

Dans un dossier temporaire synthétique, ce scénario capture les octets après vérification de leur empreinte, construit un résultat à partir de cette capture, puis teste l'interruption avant publication, le refus d'une source modifiée et la reconstruction. Avant réutilisation, il compare l'identité de la source, la révision, le dialecte, la version de sémantique et l'empreinte du contenu de l'artefact. Les changements de ces paramètres et une altération du résultat sont refusés. Un fichier temporaire n'est pas considéré comme un artefact complet ; un test couvre aussi la conservation d'un résultat précédemment publié.

La publication utilise `os.replace` dans un seul dossier et processus, sans simuler une coupure d'alimentation ni démontrer la durabilité après crash système. Les empreintes détectent les modifications accidentelles de ce scénario, elles ne constituent pas une authentification contre une modification hostile des métadonnées et du contenu. La source peut encore changer après sa dernière vérification : ce prototype ne garantit pas l'immuabilité concurrente ni la protection physique du stockage. Il charge source et artefact en mémoire et ne couvre ni nettoyage d'orphelins, ni concurrence, ni les véritables artefacts du produit.

## Modification concurrente de la source

```bash
python3 scripts/experimental/spike03_source_race.py
```

Deux threads sont synchronisés par des barrières, sans attente aléatoire : le scénario modifie la source synthétique après préparation mais avant publication, puis dans un cas distinct après publication mais avant réutilisation. La modification conserve la taille du fichier. Le contrôle par empreinte doit la refuser, empêcher la publication dans le premier cas et empêcher la remise du résultat dans le second. Le second cas vérifie ensuite le contenu de l'artefact après restauration des octets initiaux.

La modification intervient uniquement aux frontières contrôlées. Une écriture entre vérification et publication ou utilisation reste possible ; une modification temporaire suivie d'une restauration avant vérification n'est pas détectée. Ces contrôles ne prouvent ni verrouillage, ni immutabilité du stockage, ni protection contre une altération hostile. L'interruption est une pause synchronisée, pas un crash ou une coupure d'alimentation. L'expérience utilise un dossier temporaire synthétique et le prototype en mémoire.

## Deux passes sur une capture en mémoire

```bash
python3 scripts/experimental/spike03_snapshot_two_pass.py
```

Ce scénario expérimental capture les octets source dans un objet `bytes`, vérifie leur empreinte, puis emploie exactement cet objet pour deux passes. La première construit un artefact de doublons associé à l'empreinte et à la révision ; la seconde vérifie l'artefact et retrouve les mêmes valeurs et références après modification de la source initiale. Il refuse aussi une nouvelle capture incompatible, des octets de capture différents et un artefact altéré ou associé à une autre révision. Aucun accès à la cible ni aucune écriture métier n'est effectué.

La lecture utilise ici un dialecte et une validation simplifiés propres à la fixture, sans intégration au lecteur CSV complet ni au prototype Polars. L'expérience ne décide pas qu'une source modifiée reste autorisée : les contrôles d'identité et d'autorisation avant écriture restent obligatoires. La capture et l'artefact sont en mémoire dans un processus, sans reprise après interruption, mécanisme de publication durable ni preuve de protection du stockage. Le calcul d'empreinte ne protège pas contre une modification hostile simultanée du contenu et des métadonnées.

## Reprise après interruption de processus

```bash
python3 scripts/experimental/spike03_disk_recovery.py
```

Quatre processus synthétiques sont interrompus volontairement avant et après publication de la capture et de l'artefact. Les fichiers temporaires ne sont pas considérés comme publiés. Un nouveau processus reconstruit les éléments absents et relit les données et références attendues ; une révision incompatible ou une capture altérée est refusée. Les tests vérifient également qu'un artefact publié corrompu n'est pas silencieusement reconstruit et qu'une reconstruction de capture refuse une source modifiée.

Les fichiers et leur publication sont limités à un même dossier temporaire, avec `os.replace`. Les interruptions sont des sorties immédiates de processus à des points déterministes, pas une coupure d'alimentation : aucun `fsync`, garantie de durabilité système, concurrence de plusieurs producteurs ou protection contre la modification du stockage n'est démontré. Les résultats restent synthétiques, en mémoire pour chaque passe, et ne déclenchent aucune écriture métier. La reprise et les autorisations du produit restent à concevoir et qualifier.

## Publications concurrentes

```bash
python3 scripts/experimental/spike03_concurrent_publish.py
```

Deux processus préparent chacun un fichier distinct et attendent une barrière avant publication. Le scénario examine une course avec contenu identique, une course entre deux révisions et l'interruption d'un producteur avant publication. L'expérience utilise un lien physique `os.link` pour créer le nom final sans remplacer un nom existant, puis compare les octets si ce nom existe déjà. Un seul producteur publie ; le second constate une égalité ou un conflit. Un test vérifie qu'un contenu publié inconnu n'est pas écrasé.

Cette stratégie ne modifie pas le précédent prototype de reprise. Elle suppose un système de fichiers permettant les liens physiques dans un même dossier ; sinon le résultat est non concluant. La création du nom ne rend pas les octets immuables : le fichier temporaire du gagnant et le nom final désignent le même contenu. Les permissions, la protection contre des producteurs défaillants ou malveillants, la suppression sûre des fichiers abandonnés, la durabilité après coupure et la coordination avec la source restent à qualifier. Les deux gagnants possibles ne sont pas chacun forcés par le scénario.

## Intégrité après publication et nettoyage ciblé

```bash
python3 scripts/experimental/spike03_published_integrity.py
```

Le premier cas démontre que modifier le fichier temporaire du gagnant modifie aussi le nom publié, puis vérifie que l'empreinte attendue détecte cette modification, même si l'empreinte interne au contenu est recalculée. La lecture exploite une copie en mémoire après vérification. Dans le second cas, le test conserve le fichier d'un processus encore actif, confirme la fin d'un autre processus qu'il a lui-même lancé, puis supprime seulement le fichier temporaire identifié. Après publication et fin du gagnant, il supprime son nom temporaire et vérifie que le nom publié reste lisible.

L'empreinte attendue est fournie par le test : sa protection et son stockage fiable restent à concevoir. La détection ne protège pas les octets publiés et ne résout pas la modification ou la suppression par un autre acteur, ni l'autorisation de réutilisation. Le nettoyage ne découvre pas d'orphelins après redémarrage : il utilise uniquement les processus enfants et chemins connus du test ; aucune règle générale de collecte n'est établie. La protection des accès, la gestion d'erreurs d'E/S et la durabilité après panne système restent à qualifier.

## Reçu d'intégrité et nettoyage après reprise

```bash
python3 scripts/experimental/spike03_trusted_receipt.py
```

Cette expérience utilise une base SQLite locale synthétique séparée du fichier d'artefact pour conserver un reçu contenant révision et empreinte. Deux processus sont interrompus après écriture de l'artefact, respectivement avant et après commit du reçu. Sans reçu, la réutilisation est refusée ; le scénario reconstruit alors le résultat attendu avant d'enregistrer un reçu. Après commit, un nouveau lecteur retrouve le reçu. Les répétitions identiques sont acceptées, les reçus incompatibles refusés, et une modification de l'artefact est détectée même si son empreinte interne a été recalculée.

Un processus distinct de nettoyage reprend ensuite : si l'état du producteur est inconnu, il conserve son fichier temporaire. Le test parent confirme réellement la fin du processus enfant, puis enregistre une confirmation **simulée** ; le nettoyage supprime alors le seul fichier explicitement identifié, sans toucher à l'autre temporaire ni à l'artefact.

SQLite sert uniquement de modèle expérimental ; ce n'est pas le PostgreSQL interne ni l'API du produit, et cette expérience ne tranche aucun choix d'architecture. La base et le système de fichiers ne sont pas dans une transaction commune. Le contrôle des permissions, l'authentification des producteurs, le rattachement fiable des chemins, la protection des reçus et la preuve de fin après un véritable redémarrage restent à concevoir. L'enregistrement de la confirmation est piloté par le test, sans service autonome. Pas de coupure d'alimentation ni de concurrence de nettoyage testée.

## Reçus PostgreSQL : concurrence et commit incertain

Sur l'environnement Docker expérimental, après préparation des secrets locaux :

```bash
docker compose up -d postgres-internal
docker compose build spike02-admission
docker compose --profile tools run --rm --no-deps spike02-admission /workspace/spike03_pg_receipt.py
```

Le scénario utilise une table synthétique au nom aléatoire dans PostgreSQL interne et un artefact temporaire. Deux transactions concurrentes sont synchronisées par l'observation de `pg_blocking_pids` : même révision, révision incompatible et rollback du premier producteur. Ensuite, un proxy coupe le canal avant le commit puis intercepte la réponse COMMIT dans un second cas ; une nouvelle transaction répète le reçu et contrôle l'unicité. L'artefact est vérifié depuis des octets lus une fois et une altération est refusée. La table est supprimée en fin normale ; une interruption brutale peut la laisser en place.

Ce test utilise le compte administrateur expérimental, sans API NestJS ni autorisations du produit. Le fichier et PostgreSQL restent deux ressources distinctes, sans transaction atomique commune. Le proxy et les cas d'interruption sont contrôlés, sans panne d'alimentation, nettoyage après redémarrage ni preuve de fin de producteur. La protection de l'empreinte et la politique de reconstruction demeurent à concevoir ; ce scénario ne qualifie pas SPIKE-03.

## Publication et reçu PostgreSQL après interruption

Sur le portable, avec PostgreSQL interne et l'image expérimentale `spike02-admission` préparés :

```bash
docker compose --profile tools run --rm --no-deps spike02-admission /workspace/spike03_pg_publication_recovery.py
```

Un processus publie un artefact synthétique au moyen d'un lien physique et s'interrompt à cinq frontières : avant publication, après publication, après préparation du reçu non validé, après commit confirmé, puis après interception de la réponse COMMIT. Dans ce dernier cas, le proxy doit constater la réponse du serveur et le producteur ne doit pas recevoir sa confirmation. Un nouveau processus reprend, vérifie le contenu contre le résultat synthétique recalculé et retrouve ou enregistre un seul reçu PostgreSQL. Un fichier publié sans reçu est refusé avant reprise ; une répétition doit retrouver le même reçu. L'expérience vérifie aussi le refus d'une altération après reprise.

La table est synthétique et supprimée en fin normale ; une interruption brutale peut la laisser en place. Le fichier est temporaire dans le conteneur, partagé uniquement entre ses processus de test. L'artefact et la base ne sont pas atomiques ensemble ; la vérification par comparaison à un résultat connu est propre à cette fixture et ne définit pas la reconstruction du produit. Le lien physique ne garantit pas l'immuabilité, et ni panne d'alimentation, autorisation, nettoyage ni reprise de conteneur ne sont qualifiés.

## Reprises concurrentes du reçu PostgreSQL

```bash
docker compose --profile tools run --rm --no-deps spike02-admission /workspace/spike03_pg_concurrent_recovery.py
```

Deux processus de reprise attendent une barrière puis sont libérés après interruption du producteur. Dans le premier cas, la réponse COMMIT a été interceptée : les deux doivent retrouver le reçu existant. Dans le second, le fichier est publié sans reçu : l'un doit créer le reçu et l'autre retrouver le même. Une lecture indépendante vérifie le reçu unique et l'artefact. La barrière démontre que les deux processus sont prêts avant leur lancement, sans garantir que leurs transactions se chevauchent ni démontrer un verrouillage observé dans cette expérience.

La reprise utilise le résultat synthétique connu et un fichier déjà publié ; elle ne teste pas la concurrence pour publier le fichier absent, le nettoyage ou l'autorité des producteurs. PostgreSQL et le système de fichiers ne sont pas atomiques ensemble. La table temporaire est supprimée en fin normale ; une interruption brutale peut la laisser en place. Ce scénario ne qualifie pas SPIKE-03.

## Chevauchement forcé de deux reprises

```bash
docker compose --profile tools run --rm --no-deps spike02-admission /workspace/spike03_pg_blocked_recovery.py
```

Le producteur initial laisse un artefact publié sans reçu. Deux processus de reprise ouvrent chacun une transaction : le premier prépare le reçu, puis attend une barrière avant commit. Le second tente un enregistrement ; une connexion indépendante doit observer le premier parmi ses bloqueurs via `pg_blocking_pids`. Dans un cas, le premier valide et le second retrouve le reçu ; dans un autre, le premier processus est terminé avant commit et le second crée le reçu après rollback. Un troisième cas demande une révision différente : après commit du premier, le second constate le conflit et annule sa transaction. Chaque cas vérifie ensuite un seul reçu et l'artefact.

Le test contrôle explicitement cet ordre, sans démontrer tous les entrelacements possibles. La révision incompatible est une demande synthétique avec la même empreinte ; ce n'est pas une validation complète d'un second artefact. Le test ne couvre ni publication concurrente du fichier absent, ni autorisations et nettoyage du produit. Le compte PostgreSQL est expérimental et la table à nom aléatoire est supprimée en fin normale ; une interruption brutale peut la laisser en place. SPIKE-03 reste non qualifié.

## Mesures exploratoires du traitement en mémoire

Après installation de Polars dans l'environnement virtuel décrit plus haut :

```bash
.local/spike03/venv/bin/python scripts/experimental/spike03_measure.py
```

Le script génère deux CSV synthétiques déterministes de 100 000 lignes et 12 colonnes dans un dossier temporaire : clés uniques, puis 1 000 clés répétées. Pour chaque fichier, il exécute un échauffement et trois mesures dans des processus distincts. Il contrôle l'empreinte avant et après lecture, vérifie toutes les valeurs et références contre la définition déterministe, puis vérifie le nombre de groupes et de lignes en doublon. Une erreur rend la campagne non concluante. Les temps utilisent `perf_counter` ; les résultats JSON, dont les minima, médianes et maxima, sont conservés dans `.local/spike03/measurements/`.

Les temps séparent lecture CSV, vérification, création du DataFrame avec `trim`, et groupement. Sur Linux, le pic RSS concerne le processus entier de chaque parcours et inclut Python et Polars ; il ne s'agit pas de la mémoire agrégée des services. Le rapport indique aussi les empreintes, tailles de fichiers, versions, état Git et processeurs accessibles. Les fichiers source temporaires sont supprimés à la fin ; leur taille ne mesure pas un pic de stockage total. Pour un contrôle rapide de l'outillage, `--rows 2000` utilise les deux scénarios à petite échelle.

Ces fichiers n'étant pas la fixture D10-R figée, cette expérience ne mesure ni les conversions complètes, ni une migration avec cible, ni les performances de bout en bout. L'échauffement n'est pas une mesure de démarrage froid ; la mémoire agrégée et le stockage maximal restent à mesurer. Les contrôles d'empreinte encadrent la lecture mais ne garantissent pas l'immuabilité contre toute modification concurrente.

## Charge large et proche de la limite de fichier

```bash
.local/spike03/venv/bin/python scripts/experimental/spike03_pressure.py
```

Ce scénario distinct crée un fichier déterministe de 100 000 lignes et 50 colonnes, avec 49 valeurs multioctets par ligne. Le fichier pèse 49 800 445 octets, sous la limite de 50 MiB ; chaque valeur est bien sous la limite de 16 384 octets. Un processus enfant lit le CSV, vérifie chaque valeur et référence logique, puis contrôle l'unicité des clés avec Polars. Il mesure lecture, vérification, contrôle des clés et pic RSS du processus sur Linux. Le parent enregistre un JSON local, y compris si l'enfant échoue ; l'échec reste non concluant. Le fichier temporaire est supprimé après le parcours.

Ce test exerce surtout le coût d'un grand nombre de champs conservés en mémoire. Il n'exécute qu'un parcours, sans échauffement ni répétitions, et ne mesure pas toutes les conversions ni les 50 colonnes dans Polars. Il ne prouve pas l'acceptation de toutes les combinaisons admises, ne mesure pas la mémoire agrégée ni le disque maximal et ne constitue pas D10-R. `--rows 100` permet uniquement de vérifier l'outillage rapidement.

## Travail restant

Compléter les cas de clés composites, de conversions et de transformations, puis appliquer les limites aux chemins réels de simulation et d'exécution. Comparer les stratégies Python/Polars envisagées, tester les artefacts et mesurer temps, mémoire et stockage sur charges nominales et défavorables. Les cas présents ne constituent ni une campagne de performance ni une qualification ER-01.
