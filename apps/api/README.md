# Socle initial .NET

## Import local d'un CSV synthétique

Depuis la racine du dépôt, avec .NET 10 et Python 3 disponibles :

```bash
dotnet run --project apps/api/Synapsia.Api/Synapsia.Api.csproj --urls http://127.0.0.1:5080
```

Ouvrir `http://127.0.0.1:5080/`, choisir un fichier CSV synthétique et son séparateur, puis sélectionner **Importer et vérifier**. L'interface affiche la référence de version, l'empreinte SHA-256, les colonnes, le nombre d'enregistrements et les 20 premières lignes logiques. La référence dans l'adresse permet de retrouver la version après rechargement. Une vérification d'empreinte et de taille précède chaque consultation ; un fichier modifié est refusé.

Cette première tranche accepte UTF-8 avec BOM facultatif, virgule ou point-virgule et en-tête obligatoire ; elle applique les limites du MVP et vérifie la structure de l'ensemble du fichier. Elle utilise Python et les règles du lecteur expérimental `scripts/experimental/spike03_csv_candidate.py`. Les versions sont créées dans `.local/sources/`, sans point d'API de remplacement ; une nouvelle importation crée une nouvelle référence. Le stockage local et ses métadonnées ne sont pas protégés contre une modification hostile, et la durabilité après panne système n'est pas qualifiée. Un brouillon de mapping est conservé dans le navigateur ; aucun projet, révision, simulation ou écriture cible n'est encore créé. Utiliser uniquement des données synthétiques en local.

Le bouton **Mapper les noms identiques**, après sélection de la table, complète les colonnes cibles vides lorsque leur nom correspond exactement à celui de la source. Il conserve les choix déjà saisis, ignore les colonnes générées et évite de réutiliser une même cible. Les traitements et conversions ne sont pas modifiés ; il faut vérifier le mapping avant de créer une révision.

### Découvrir la cible PostgreSQL synthétique

Pour rendre accessible depuis l'hôte la cible expérimentale existante uniquement sur la boucle locale :

```bash
docker compose -f compose.yaml -f compose.local-target.yaml up -d postgres-target
export PGPASSWORD="$(cat .local/secrets/target_writer_password)"
LocalTarget__ConnectionString='Host=127.0.0.1;Port=55432;Database=synapsia_target;Username=synapsia_writer' \
  dotnet run --project apps/api/Synapsia.Api/Synapsia.Api.csproj --urls http://127.0.0.1:5080
```

Depuis une source importée, cliquer sur **Charger les tables PostgreSQL**, puis sélectionner `public.experimental_clients`. La liste montre les tables ordinaires accessibles en lecture et les colonnes, leurs types, nullabilité et identité/génération. La configuration reste côté API. Cette découverte ne vérifie pas les contraintes, les types pris en charge ni l'aptitude à migrer. Le formulaire conserve les noms saisis dans un brouillon local au navigateur. La cible expérimentale et son compte doivent avoir été initialisés au préalable ; aucun secret ne doit être ajouté au dépôt. Après l'arrêt de l'API, `unset PGPASSWORD` retire cette variable du shell courant.

Le bouton **Vérifier les valeurs et la clé** lit toute la source après contrôle de son empreinte et examine la faisabilité de conversion des champs mappés vers `integer` et `bigint` : chiffres ASCII, signe facultatif et bornes du type. Pour `text` et `varchar(n)`, il refuse le caractère nul ; pour `varchar(n)`, il refuse aussi les valeurs de plus de `n` caractères Unicode. Pour `date`, une conversion explicitement choisie accepte uniquement `AAAA-MM-JJ` et une date civile valide de 0001 à 9999 ; pour `boolean`, une conversion explicite accepte uniquement `true` et `false` en minuscules. Pour `numeric(p,s)`, avec précision de 1 à 18 et échelle de 0 à 6 sans dépasser la précision, le séparateur point ou virgule est explicitement choisi ; le format, la précision et la représentabilité exacte sans arrondi sont contrôlés. Les zéros supplémentaires qui ne changent pas la valeur sont acceptés ; notation scientifique et séparateurs de milliers sont refusés. Aucun espace ou changement de casse n'est appliqué implicitement. Ces choix sont figés dans la révision ; les révisions antérieures restent lisibles avec « aucune conversion ». Les autres types interrompent ce contrôle partiel. Pour une clé de comparaison prise en charge, simple ou composite, de 1 à 32 composantes entières ou textuelles toutes mappées, le contrôle repère les doublons sur le tuple complet, y compris celles qui ont d'autres erreurs. Une clé textuelle exige une base UTF-8 et la collation PostgreSQL `C` déterministe sur la colonne et l'index primaire ; elle est comparée exactement, sans normalisation Unicode, et une valeur vide est refusée. Les clés invalides ne sont pas regroupées. L'affichage est limité à 50 lignes en erreur et 50 groupes, avec 50 références par groupe, sans recopier les valeurs. Aucune écriture n'est exécutée en cible ; les autres clés, contraintes, conflits cibles et l'éligibilité à migrer restent à vérifier.

Pour chaque colonne mappée, l'option **Retirer aux extrémités** supprime explicitement les caractères blancs reconnus par `str.strip()` de Python au début et à la fin de la valeur. Elle intervient avant les conversions, la recherche de doublons et la comparaison à la cible ; les espaces internes restent inchangés. Le fichier source reste intact et ses limites de lecture sont contrôlées avant transformation. Le choix est conservé dans la révision et le rapport ; les anciennes révisions conservent les valeurs sans transformation.

L'interface propose les contraintes primaires et `UNIQUE` admissibles de la table, y compris lorsqu'il existe plusieurs choix. L'utilisateur sélectionne la clé et mappe toutes ses colonnes ; son nom, son type et l'ordre des colonnes sont figés dans la nouvelle révision. La simulation vérifie que la contrainte sélectionnée existe encore, que sa composition correspond et qu'elle reste admissible. Les clés différées, nullables, de types ou collations non pris en charge, et les index seuls ne sont pas proposés. Les autres contraintes d'unicité restent signalées à examiner. La création d'une révision ne valide pas la cible à elle seule ; la découverte et la comparaison restent des opérations distinctes et ne qualifient pas les changements concurrents de schéma.

Les révisions antérieures sans clé figée et leurs rapports restent consultables ; générer un nouveau rapport lié exige une nouvelle révision et une sélection explicite. Pour compatibilité, les appels de contrôle exploratoires sans révision ni clé explicite conservent la sélection automatique restreinte : clé primaire, ou unique contrainte `UNIQUE` non différée et non nulle en l'absence de clé primaire. Ils ne constituent pas une approbation.

Pour une colonne cible `text` ou `varchar(n)` autorisant `NULL`, **Vide → NULL** convertit seulement la chaîne exactement vide ; la variante combinée retire d'abord les espaces aux extrémités. Ce choix explicite est enregistré dans la révision et le rapport. La comparaison distingue `NULL` d'une chaîne vide ; les colonnes obligatoires, clés primaires et autres types refusent cette option. Les autres contraintes et les changements ultérieurs de la cible restent à vérifier.

Les options **Minuscules** et **Majuscules** utilisent respectivement `str.lower()` et `str.upper()` de Python, indépendamment de la locale et sans normalisation Unicode ; elles peuvent être précédées du retrait des espaces. Elles sont réservées aux colonnes cibles texte, appliquées avant le contrôle des clés et enregistrées dans la révision. Une valeur transformée dépassant 65 536 octets UTF-8 est rejetée sans troncature.

Chaque nouvelle révision conserve l'implémentation Python, sa version et la version de sa base Unicode, y compris sans transformation de casse ou d'espaces : le moteur Python intervient aussi dans la lecture et les conversions. Lors de la génération d'un rapport lié, le processus qui effectue le contrôle compare ces informations à son propre runtime : toute différence impose une nouvelle révision et une nouvelle simulation. Les anciennes révisions sans version restent consultables mais ne peuvent pas servir à générer un nouveau rapport. Cette vérification ne fige ni toutes les dépendances ni les autres composants et ne qualifie pas la reproductibilité complète ; les contrôles sans révision restent exploratoires.

Chaque nouvelle révision enregistre aussi les empreintes SHA-256 des quatre fichiers Python utilisés pour le contrôle CSV et numérique ; elles sont vérifiées par le processus de simulation et conservées dans le rapport. Une empreinte absente ou différente impose de créer une nouvelle révision ; les révisions et rapports historiques restent consultables. Ce contrôle local ne protège pas contre une modification hostile ni contre un changement concurrent des fichiers pendant leur chargement. Il ne couvre pas la bibliothèque standard, le code .NET, la configuration PostgreSQL ou toutes les dépendances ; il ne qualifie pas la reproductibilité complète.

**Aperçu des transformations** affiche sur demande les valeurs avant et après conversion pour les dix premières lignes au maximum, avec les erreurs des champs mappés. Les nombres sont représentés sous forme de texte pour préserver leur précision. Cet aperçu ne contrôle pas les doublons ni les contraintes de la cible et ne remplace pas la simulation ; les valeurs affichées ne sont pas ajoutées aux rapports. La vérification utilise la configuration actuellement affichée et ne nécessite pas de révision enregistrée.

**Comparer à la cible** relit la source et compare les lignes aux clés valides et non dupliquées avec les valeurs mappées visibles par le compte configuré, dans une transaction PostgreSQL en lecture seule. Les lignes aux valeurs invalides sont exclues. Pour les types `text`, `varchar(n)`, `integer`, `bigint`, `date`, `boolean` et `numeric(p,s)` dans les limites ci-dessus, le résultat distingue les lignes absentes de celles qui sont présentes et conformes ou divergentes. Les décimaux sont comparés exactement, sans passage par un nombre flottant. Il dépend des droits et des éventuelles politiques de visibilité du compte, reflète un instant donné et ne valide pas les contraintes ou les conditions nécessaires à une migration. Aucun résultat n'est conservé comme simulation ni approbation.

Pour les 50 premières lignes comparées, une divergence indique les noms des colonnes cibles mappées dont les valeurs diffèrent, y compris si la cible contient `NULL`. Les valeurs elles-mêmes ne sont pas incluses. Les nouveaux rapports conservent ces noms ; les anciens rapports restent lisibles sans ce détail.

**Générer le rapport de simulation partielle** réunit les contrôles de valeurs, clés et comparaison cible sur la même lecture, avec la référence et l'empreinte de la source, la table, le mapping et le seuil. L'API enregistre une nouvelle configuration et son rapport historique dans `.local/sources/reports/`, avec une référence permettant de les retrouver après redémarrage ; le rapport reste téléchargeable en JSON. Au rechargement, la configuration est restaurée si la source correspond toujours à l'empreinte du rapport ; le rapport historique reste consultable si elle est indisponible ou altérée. La table doit être rechargée et sélectionnée avant de nouveaux contrôles. Ces fichiers locaux ne sont pas protégés contre la modification et leur durabilité après panne système n'est pas qualifiée. Les détails sont limités à 50 lignes ou groupes, mais les compteurs couvrent tout le fichier. Les comptes d'erreurs et de doublons peuvent se recouper. Ce rapport local ne valide ni les contraintes ni les droits d'insertion et ne vaut pas approbation de migration.

L'interface permet de télécharger un **extrait des anomalies en CSV** à partir des seuls détails enregistrés dans le rapport : références de lignes, codes de motif, colonnes lorsqu'elles sont connues et référence de révision. Une ligne source peut apparaître plusieurs fois si plusieurs motifs ou colonnes sont concernés. Cet extrait est limité et peut omettre des anomalies ; il ne constitue pas un export exhaustif des rejets. Il ne contient pas les valeurs brutes. Les cellules commençant par un caractère de formule, y compris après des espaces, sont préfixées d'une apostrophe pour réduire le risque d'interprétation par un tableur ; ce format de consultation n'est pas destiné à la réimportation et sa protection dépend du tableur utilisé.

Les nouveaux rapports enregistrent aussi les motifs de toutes les lignes rejetées par les contrôles effectivement réalisés : erreurs de valeurs, doublons et conflits cibles constatés. Ils peuvent être consultés par pages de 100 motifs et téléchargés en CSV sans valeurs brutes ; plusieurs motifs peuvent concerner une même ligne. Le fichier séparé est publié avec le rapport et son empreinte est vérifiée à la lecture. Les anciens rapports restent consultables mais ne disposent pas de ces détails complets. La génération est refusée au-delà de 100 000 motifs ou de 64 Mio de détails, sans publier un rapport prétendument complet. Ces limites, le stockage local et l'usage mémoire restent expérimentaux. La complétude concerne seulement les contrôles effectivement réalisés : elle ne qualifie ni la simulation entière ni une migration. L'export est protégé contre les formules de la même façon que l'extrait et ne sert pas à la réimportation.

L'export JSON des rejets reprend également tous ces motifs, avec les références du rapport, de la révision, de la source et de la cible, ainsi que les nombres de lignes et de motifs. Il ne contient pas les valeurs brutes. L'export vérifie la cohérence des compteurs avec les détails reçus et signale une erreur si ceux-ci sont absents, altérés ou incohérents. La portée reste celle des contrôles partiels du rapport et ne décrit pas une exécution réelle.

Les nouveaux rapports présentent un périmètre structuré des contrôles : effectué, partiel, non établi ou non applicable. « Effectué » indique qu'un contrôle a été exécuté, pas que son résultat est favorable ; les blocages et rejets restent indiqués séparément. La compatibilité complète de la cible, les conditions d'exécution et l'éligibilité à l'approbation restent non établies. Les anciens rapports restent lisibles sans ce détail. Cette présentation n'implémente pas l'approbation et ne valide pas à elle seule une simulation exhaustive.

Depuis un rapport lié à une révision, **Relancer la simulation et comparer les totaux** réutilise cette révision et relit la cible. Un nouveau rapport est créé et l'ancien reste consultable ; l'interface compare les totaux de lignes absentes, conformes, divergentes, exclues et rejetées, ainsi que l'empreinte partielle de structure lorsqu'elle est comparable. Elle ne prétend pas identifier toutes les modifications : des totaux identiques peuvent concerner d'autres lignes ou valeurs. La source et la révision doivent encore être disponibles et compatibles avec le moteur ; ces comparaisons ponctuelles ne verrouillent pas la cible et ne valent pas approbation.

Les nouveaux rapports conservent séparément un statut par ligne source, sans valeur brute : rejetée avant comparaison, absente, conforme ou divergente. Lors d'une nouvelle simulation de la même révision, l'interface indique le nombre de lignes dont le statut a changé et affiche les 50 premières références, même si les totaux restent identiques. Elle compare aussi les motifs de rejet et les colonnes divergentes des lignes dont le statut n'a pas changé, lorsque les détails complets sont disponibles. Les fichiers sont vérifiés par empreinte avant lecture ; les anciens rapports restent consultables mais peuvent ne pas permettre cette comparaison détaillée. Un changement de valeur qui conserve le même statut et les mêmes motifs n'est pas détecté. Ce stockage et ces contrôles locaux ne constituent pas une preuve d'immuabilité hostile ni une qualification de migration.

La section **Rapports enregistrés** permet de les retrouver sans conserver leur adresse. La liste affiche au plus 200 rapports parmi les 1 000 premiers dossiers examinés ; l'interface indique si elle est limitée ou si des rapports sont illisibles. Les dossiers de publication en cours sont ignorés. Ouvrir un rapport historique ne relance aucun contrôle et ne garantit pas que la cible soit inchangée.

La section **Révisions enregistrées** conserve des configurations locales distinctes des rapports. Après avoir sélectionné une table et renseigné le mapping et le seuil, **Créer une révision enregistrée** vérifie l'empreinte de la source et fige une nouvelle référence, avec une empreinte de l'identité de connexion configurée hors mot de passe. Une modification de la configuration demande une nouvelle révision dans l'interface ; un rapport généré depuis cette interface référence la révision utilisée. L'API refuse cette association si la source, la table, la connexion, les colonnes ou le seuil ne correspondent pas. Les anciens rapports et les appels sans révision restent consultables et utilisables pour les contrôles partiels. Ces révisions sont des brouillons locaux non approuvés : la création ne valide pas la cible et ne crée ni plan de migration ni approbation. La liste affiche au plus 200 révisions parmi les 1 000 premiers dossiers examinés. Les fichiers ne sont pas protégés contre la modification hostile et la durabilité après panne système n'est pas qualifiée.

Les nouveaux rapports contiennent une empreinte de cible expérimentale versionnée. Elle est calculée dans la transaction de comparaison à partir de l'identité de connexion sans secret, de la base, du rôle, de la table, des colonnes et collations, défauts, contraintes, index, déclencheurs, règles et politiques visibles. Le contrôle conjoint recalcule cette empreinte ; un changement ou une cible inaccessible est signalé, et les anciens rapports sans empreinte restent non vérifiables. Cette empreinte est partielle : notamment, droits, données, définitions de fonctions utilisées, objets référencés et identité complète du serveur ne sont pas couverts. Elle ne verrouille pas le schéma contre les changements concurrents et ne vaut ni validation QF-008 ni autorisation de migration. Les chaînes de connexion et expressions de métadonnées ne sont pas enregistrées dans le rapport, seule leur empreinte l'est.

Depuis un rapport, le contrôle des préconditions relit l'empreinte et les métadonnées de la source associée. Une source modifiée ou manquante, une cible modifiée ou une empreinte de cible absente impose de rétablir les préconditions puis de produire un nouveau rapport ; une connexion ou lecture impossible est signalée comme non concluante. Aucun changement détecté reste un constat ponctuel et partiel : les données de la cible, les droits et les changements ultérieurs ne sont pas validés. Ce contrôle n'actualise pas le rapport historique et ne constitue pas une autorisation d'exécution.

Le bouton **Vérifier la source, la cible et le moteur** compare également les empreintes des fichiers du moteur et les versions Python et Unicode. Un changement ou une information requise absente impose une nouvelle révision et un nouveau rapport ; si le moteur ne peut pas être interrogé, le résultat est non concluant. Les rapports anciens sans empreintes ou sans version du runtime restent consultables mais ne peuvent pas obtenir le constat « aucun changement détecté » avec ce contrôle. Les vérifications sont ponctuelles et ne verrouillent pas les fichiers ni la cible.

Ce contrôle vérifie aussi la présence et l'empreinte du fichier des détails complets des rejets. Des détails manquants ou modifiés, ou des métadonnées absentes, imposent un nouveau rapport ; une lecture impossible est non concluante. L'empreinte constate l'intégrité par rapport au rapport local, sans protection contre une modification hostile simultanée du rapport et des détails.

Le contrôle compare également les droits effectifs relevés lors de la simulation : `SELECT` et `INSERT` sur la table, ainsi que `INSERT` sur chaque colonne mappée. Une différence impose une nouvelle simulation ; des métadonnées de droits absentes rendent l'ancien rapport non vérifiable, tandis qu'une connexion impossible est non concluante. Les droits inchangés ne signifient pas qu'ils sont suffisants : les blocages constatés dans le rapport restent à examiner. Ce contrôle ne couvre pas tous les privilèges, politiques de lignes, droits sur d'autres objets ou changements concurrents, et il ne remplace pas une nouvelle vérification avant toute exécution.

Le rapport constate aussi les droits `SELECT` et `INSERT` accordés à l'échelle de la table, les colonnes obligatoires non alimentées et les colonnes non mappées ayant un défaut ou une génération à examiner. Il signale les contraintes `CHECK`, clés étrangères, contraintes `UNIQUE` supplémentaires, déclencheurs utilisateur, règles de réécriture, partitions et sécurité des lignes détectés. Ces constats portent sur les métadonnées visibles au moment de la comparaison ; ils ne vérifient ni les effets des contraintes et défauts, ni tous les index, privilèges, politiques ou changements ultérieurs. Un droit `INSERT` constaté ne constitue pas une autorisation de migration.

Le rapport signale aussi les index uniques indépendants des contraintes `UNIQUE`, y compris les index partiels et d'expression. Ce constat indique une structure à examiner : il ne détermine pas les lignes concernées et ne vérifie pas si l'index est utilisable ou applicable à une insertion. Les anciens rapports restent consultables sans ce constat.

Le rapport classe comme bloquants les colonnes obligatoires sans alimentation ni défaut, l'absence de droit `INSERT` sur une colonne mappée, le dépassement du seuil de rejets et les structures exclues du MVP détectées (clés étrangères, déclencheurs utilisateur, règles et partitions). Les défauts, colonnes générées, contraintes `CHECK` et `UNIQUE`, politiques de lignes, rejets et conflits sont à examiner. Un droit `INSERT` peut être accordé par colonne même sans droit sur toute la table ; les colonnes mappées sont donc vérifiées individuellement. Le seuil explicite est compris entre zéro et le nombre de lignes ; il est dépassé uniquement lorsque le nombre de rejets constatés lui est strictement supérieur. Les erreurs de valeurs et doublons sont comptés par ligne distincte, puis les conflits détectés sur les autres lignes sont ajoutés. Ce bilan est limité aux contrôles partiels et peut être incomplet ; l'absence de blocage détecté ne constitue pas une autorisation de migration.

Pour tester les trois résultats avec une cible jetable indépendante des services Compose :

```bash
dotnet build apps/api/Synapsia.Api/Synapsia.Api.csproj
python3 scripts/functional/test_target_comparison.py
```

Le test démarre un conteneur PostgreSQL temporaire et une API dédiée, crée des lignes synthétiques, vérifie les classements et les exclusions, puis contrôle que la cible est inchangée. Il arrête ses processus et son conteneur à la fin normale ; une interruption brutale peut nécessiter un nettoyage manuel. Docker et l'image `postgres:18.4` sont requis.

Pour choisir un interpréteur ou un stockage distinct, fournir `CsvImport__Python` et `CsvImport__StoragePath` via l'environnement. `CsvImport__Inspector` permet de définir le chemin absolu du script d'inspection si l'API est lancée depuis un autre répertoire. Les fichiers de la version sont nécessaires pour la retrouver ; ne pas effacer `.local/sources/` si elle doit être conservée.

Vérification locale après compilation :

```bash
python3 -m unittest discover -s tests/functional -p test_csv_import.py -v
```

## Dépendances des essais d'intégration

Les dix projets d'intégration .NET utilisent désormais Testcontainers.PostgreSql et, selon le cas, Testcontainers.RabbitMq `4.17.0`. La restauration locale résout leur dépendance transitive SSH.NET en `2026.0.0` au lieu de `2024.2.0`, concernée par deux alertes élevées antérieures. Les constructeurs reçoivent explicitement les mêmes tags d'image qu'auparavant. Une compilation locale des dix projets et un audit NuGet transitif du projet `WorkerClaimBrokerLossProbe` ont réussi ; les autres projets et environnements n'ont pas fait l'objet d'un audit indépendant complet. Les dépendances transitives et les images ne sont pas verrouillées par digest.

Docker n'étant pas disponible dans l'environnement de développement Windows, l'exécution après mise à jour reste à vérifier sur Nyx : commencer par les essais PostgreSQL et RabbitMQ intégrés et le test de supervision. Les références historiques à Testcontainers `4.8.1` ou aux alertes SSH.NET ci-dessous décrivent les essais lors de leur préparation, pas la version actuelle des projets.

Le endpoint `/health/live` indique que le processus répond ; il ne vérifie ni PostgreSQL, ni RabbitMQ, ni l'aptitude à traiter une admission. Un service et un modèle d'admission expérimentaux sont préparés dans Application et Infrastructure, mais ne sont pas reliés à une route d'admission. Une commande interne expérimentale de prise en charge est désactivée par défaut ; le mécanisme d'identité produit et le service de récupération restent à concevoir.

Avec le SDK .NET 10 installé, depuis la racine du dépôt :

```bash
dotnet build apps/api/Synapsia.Api/Synapsia.Api.csproj
dotnet run --project apps/api/Synapsia.Api/Synapsia.Api.csproj --urls http://127.0.0.1:5080
```

Depuis un autre terminal : `curl -i http://127.0.0.1:5080/health/live`. Interrompre ensuite le processus avec Ctrl+C. Les dépendances externes, versions et tests d'intégration restent à définir et qualifier ; cette étape ne valide pas le Walking Skeleton.

## Admission expérimentale

Le modèle utilise un schéma PostgreSQL dédié et des fixtures à définir ; aucune migration ou création de schéma n'est fournie. Le service prend un contexte EF Core par unité de travail et verrouille le créneau avant de vérifier l'idempotence. L'approbation synthétique ne représente pas encore le cycle de vie ou les contrôles d'autorisation du produit. L'événement d'outbox ne définit pas encore une enveloppe publiable, et l'audit n'identifie pas encore un acteur. Ces éléments ne doivent pas être utilisés avec des données réelles.

Le fournisseur Npgsql EF Core 10.0.0 est un candidat épinglé à des fins d'expérimentation, sans verrouillage des dépendances transitives. En cas d'erreur pendant le commit, le service propage l'erreur : le résultat reste inconnu et doit être relu avec la même clé, jamais considéré comme annulé par hypothèse. La compilation, les migrations, les fixtures et les tests PostgreSQL de concurrence, rollback et commit incertain restent à réaliser avant toute intégration à l'API.

Un essai d'intégration séquentiel est préparé avec Testcontainers.PostgreSql 4.8.1. Il crée un conteneur PostgreSQL `postgres:18.4` séparé, initialise un schéma synthétique avec `EnsureCreated`, et le supprime à la fin normale. Il n'utilise pas les bases Compose existantes. Des conteneurs temporaires peuvent subsister en cas d'interruption ; Testcontainers peut également démarrer son conteneur de nettoyage. Docker et l'accès aux images et à NuGet sont nécessaires.

Depuis la racine du dépôt :

```bash
dotnet run --project tests/dotnet/integration/AdmissionPostgresProbe/AdmissionPostgresProbe.csproj
```

L'essai vérifie l'admission, les lectures indépendantes, une répétition, un conflit, un refus et un rollback déclenché par une erreur SQL. Deux cas de concurrence utilisent une barrière d'essai et `pg_blocking_pids` pour vérifier que la seconde transaction attend la première, puis testent son commit ou son annulation avant commit. Il ne teste pas les migrations, la perte de confirmation du commit, les droits ou l'API. Son succès ne qualifie pas le protocole complet ; la version de l'image par tag et les dépendances transitives ne sont pas verrouillées par digest.

### Préparation du test de commit incertain

Le proxy Python de `scripts/experimental/spike01_commit_disconnect.py` a servi à l'expérience `spike02_admission_commit_loss.py`. Il écoute sur la boucle locale, utilise une seule connexion, suppose TLS désactivé et découpe les réponses PostgreSQL pour intercepter `CommandComplete(COMMIT)`. Le port de destination peut désormais être fourni explicitement pour une future connexion au port attribué par Testcontainers ; le port 5432 reste la valeur par défaut des expériences précédentes. Il n'a pas encore été raccordé à Npgsql ou à Testcontainers. La désactivation de TLS ne s'applique qu'à cette expérience locale isolée, pas aux connexions du produit.

Le test préparé utilise le service .NET effectif, conserve une clé de demande stable et observe la base via une connexion indépendante. Il vise à prouver la coupure avant envoi du commit ou l'interception effective de la réponse, constater l'absence de confirmation côté client, relire l'état durable et répéter la demande. Les deux branches vérifient une seule exécution cohérente, l'approbation, le créneau, l'audit et un événement outbox. Ces scénarios restent non exécutés et non qualifiés sur le socle .NET.

Le lanceur expérimental `scripts/experimental/spike02_proxy_control.py --host HOTE --port PORT` expose une interface locale par lignes : `READY <port>`, puis commandes `ARM`, `WAIT` et `CLOSE`. `WAIT` attend au plus dix secondes la réponse COMMIT interceptée. Le test .NET le pilote et utilise un intercepteur EF Core comme barrière immédiatement avant commit ; cette barrière ne modifie pas le service. Le lanceur du proxy ne requiert que la bibliothèque standard Python. Le proxy doit uniquement être utilisé sur la base temporaire du test.

Depuis la racine du dépôt, avec Docker, Python 3, .NET 10 et l'accès à NuGet :

```bash
dotnet run --project tests/dotnet/integration/AdmissionCommitLossProbe/AdmissionCommitLossProbe.csproj -- scripts/experimental/spike02_proxy_control.py
```

L'exécution démarre un conteneur PostgreSQL temporaire distinct des services Compose. Son succès resterait limité à ces deux cas ; il ne qualifie ni l'admission complète, ni la récupération, ni les autres scénarios de panne.

## Essai de publication outbox / RabbitMQ

Un essai préparatoire `OutboxRabbitProbe` utilise deux conteneurs temporaires distincts des services Compose. Il lit des événements synthétiques en base, publie séquentiellement avec confirmations et `mandatory`, puis enregistre une confirmation après succès. Il vérifie la réception dans une file connue et le maintien en attente d'un message retourné sans route.

```bash
dotnet run --project tests/dotnet/integration/OutboxRabbitProbe/OutboxRabbitProbe.csproj
```

Le scénario intercepte aussi une confirmation AMQP avant sa réception par le relais, republie avec le même identifiant et vérifie une déduplication persistée avant acquittement. Son succès au commit `aa655bb` a été rapporté sur Nyx ; les journaux complets de cette exécution ne sont pas conservés ici. Cet essai ne constitue pas encore le relais du produit : il n'est pas raccordé à l'API et ne réserve pas les événements. Une confirmation sans retour prouve un routage vers au moins une file, pas nécessairement vers la file attendue ; le test vérifie celle-ci séparément. Les données, identifiants et topologie sont synthétiques. Les versions des paquets et images sont candidates ; les dépendances transitives et digests ne sont pas verrouillés.

Un cas lance un consommateur de test dans un processus distinct, persiste sa prise en charge, attend que RabbitMQ ait traité son acquittement, puis interrompt le processus. Son succès au commit `d62405c` a été rapporté sur Nyx ; les journaux complets ne sont pas conservés ici. Une extension préparée teste deux récupérations concurrentes avec attente de verrou observée et lecture indépendante avant commit. Cette extension reste à compiler et exécuter ; elle ne teste ni l'autorité sur la cible ni le service produit. Les connexions et tables sont propres aux conteneurs temporaires.

Une extension expérimentale prépare aussi une table de réservations synthétique : deux transactions se disputent l'événement avec `SKIP LOCKED`, puis un processus de relais est interrompu après interception de sa confirmation. Une reprise n'est autorisée qu'après constat de sa fin ; l'ancienne génération ne peut finaliser et les deux livraisons sont dédupliquées. Ce scénario n'a pas encore été exécuté, n'utilise pas le modèle outbox du produit et ne constitue pas un relais opérationnel.

## Parcours intégré .NET / Python expérimental

Le programme `IntegratedAdmissionProbe` prépare une première chaîne sur deux conteneurs temporaires : admission par le service .NET, publication, réception par un processus Python distinct, commande HTTP locale de prise en charge, acquittement puis interruption et reprise simulée. Le worker Python ne reçoit aucune connexion PostgreSQL. Aucun accès cible n'est effectué.

Avec un environnement virtuel Python préalablement créé et l'accès à NuGet et aux images Docker :

```bash
.local/contract-python/bin/python -m pip install 'pika==1.5.1'
dotnet run --project tests/dotnet/integration/IntegratedAdmissionProbe/IntegratedAdmissionProbe.csproj -- .local/contract-python/bin/python scripts/experimental/spike02_dotnet_worker.py
```

Une extension expérimentale prépare des réservations directement sur l'outbox produite par l'admission : `SKIP LOCKED`, propriétaire et génération encadrent la confirmation. Le chemin de remise en attente exige une fin du propriétaire établie indépendamment ; le service ne démontre pas lui-même cette fin. Aucun mécanisme automatique de reprise de réservation n'est encore intégré. L'ajout de colonnes nécessite une migration pour une base persistante ; l'essai utilise une base temporaire neuve et `EnsureCreated`.

Un cas intercepte la confirmation d'un relais en processus distinct, confirme sa fin, puis remet en attente l'événement réel de l'admission et le réserve en génération 2. Il vérifie le refus de l'ancienne génération et la déduplication des deux livraisons. Son succès au commit `3a55a48` a été rapporté sur Nyx ; la remise en attente reste orchestrée par le test, pas par un service de récupération du produit.

Le parcours intégré republie en génération 2 via `ExperimentalOutboxRelay` hébergé avant la livraison au worker Python. Son succès au commit `896d6b3` a été rapporté sur Nyx. L'extension HTTP locale reste à exécuter ; l'arrêt de l'ancien relais et la remise en attente sont orchestrés par le test. La restauration du projet de test a signalé deux avertissements de sécurité élevés sur la dépendance transitive `SSH.NET` 2024.2.0 : leur résolution reste à examiner avant qualification.

Ce parcours n'implémente pas le protocole de fencing cible ou la reprise produit. Les versions transitives et les images ne sont pas verrouillées ; cette extension reste à compiler et exécuter. Son succès éventuel ne qualifie pas le Walking Skeleton complet.

## Commande interne expérimentale

La route `POST /internal/experimental/v1/claims` est désactivée par défaut. Son activation exige `ExperimentalWorker:Enabled`, `ExperimentalWorker:Postgres` et un secret `ExperimentalWorker:Secret` d'au moins 32 octets UTF-8. Si le relais est également activé, leurs configurations de base interne doivent être identiques. La route exige une connexion issue de la boucle locale et un jeton Bearer ; elle refuse les corps supérieurs à 4 096 octets, les propriétés inconnues ou répétées et toute génération fournie par le worker. Le secret doit être injecté de manière protégée, hors dépôt et logs.

La commande vérifie l'identité de l'événement et de l'exécution, sérialise les demandes sur la ligne outbox et persiste inbox et prise en charge ensemble. Une répétition identique retrouve la prise en charge existante. Cette autorisation expérimentale locale n'accorde aucun droit d'écriture cible ; les états terminaux, révocation, rotation, permissions complètes, reprise réelle et fencing ne sont pas implémentés. Ne pas utiliser avec des données réelles ou exposer au réseau. Une migration sera nécessaire pour une base persistante ; l'essai crée une base temporaire neuve.

Le parcours HTTP au commit `7a9b157` a été rapporté réussi sur Nyx ; ses journaux complets ne sont pas conservés ici. Une extension suspend la première commande HTTP avant commit et observe via PostgreSQL l'attente de la seconde sur le verrou outbox. Elle vérifie l'invisibilité des écritures non validées et une seule prise en charge persistée ; les interruptions autour du commit et de l'acquittement restent à qualifier pour cette commande.

L'extension concurrente au commit `efec23c` a ensuite été rapportée réussie sur Nyx. Un essai distinct est préparé pour interrompre le worker Python avant la commande HTTP, puis après confirmation de la commande et avant acquittement. Il vérifie la redélivrance et une prise en charge unique dans les deux cas, avec conteneurs temporaires :

```bash
dotnet run --project tests/dotnet/integration/WorkerRedeliveryProbe/WorkerRedeliveryProbe.csproj -- .local/contract-python/bin/python scripts/experimental/spike02_dotnet_worker.py
```

Les deux premiers cas ont été rapportés réussis sur Nyx au commit `f02244e`. Une extension intercepte la réponse HTTP 200 après commit et vérifie une redélivrance retrouvant la prise en charge ; elle ne coupe pas la connexion PostgreSQL pendant le commit. Les avertissements `SSH.NET` restent à traiter.

Le cas de réponse HTTP perdue a été rapporté réussi sur Nyx au commit `cddec6c`. Un autre essai préparé vise les frontières PostgreSQL de la commande de prise en charge elle-même : fermeture du canal avant envoi du commit puis interception de sa réponse. La répétition passe par une nouvelle API et une connexion directe ; inbox et prise en charge sont relues indépendamment. Il utilise un conteneur PostgreSQL temporaire et un proxy local sans TLS, uniquement pour le test :

```bash
dotnet run --project tests/dotnet/integration/WorkerClaimCommitLossProbe/WorkerClaimCommitLossProbe.csproj -- scripts/experimental/spike02_proxy_control.py
```

Les deux cas ont été rapportés réussis sur Nyx au commit `18051c2`. Ils ne couvrent ni RabbitMQ ni un worker Python réel.

Un nouvel essai réunit les deux coupures PostgreSQL et une livraison RabbitMQ au worker Python. Après l'échec de sa commande HTTP et la fin du worker, le test observe la redélivrance et répète la commande via une nouvelle API, puis acquitte lui-même le message. Il contrôle l'unicité de l'inbox et de la prise en charge :

```bash
dotnet run --project tests/dotnet/integration/WorkerClaimBrokerLossProbe/WorkerClaimBrokerLossProbe.csproj -- .local/contract-python/bin/python scripts/experimental/spike02_dotnet_worker.py scripts/experimental/spike02_proxy_control.py
```

Le scénario initial, avec reprise et acquittement orchestrés par le test, a été rapporté réussi sur Nyx au commit `32889b6`. La redélivrance suivie d'un acquittement par un second worker Python a été rapportée réussie au commit `6c2848a`. L'interruption du deuxième worker avant acquittement suivie d'une nouvelle redélivrance acquittée par un troisième a été rapportée réussie au commit `0e5b3cf`.

La reprise séquentielle synthétique après acquittement et fin du troisième worker a été rapportée réussie sur Nyx au commit `b3cd75e`. Le blocage de deux reprises concurrentes suivi du commit de la première a été rapporté réussi au commit `f804b9f` ; le cas de rollback suivi de la reprise par la seconde a été rapporté réussi au commit `e9ac549`.

Une extension ajoute une seconde base PostgreSQL cible temporaire et une garde propre au test. Elle vérifie séquentiellement le refus lorsque le verrou cible de session est occupé, le refus d'une génération périmée après acquisition, puis l'écriture d'une ligne synthétique avec verrou et génération courante. Le verrou est conservé sur la même connexion cible pendant le contrôle et l'insertion. Ces vérifications ne prouvent pas l'atomicité entre les deux bases ni la résistance à une modification concurrente de l'autorité. Les reprises et la garde sont orchestrées par le test ; elles ne démontrent pas un service ou fencing produit. Le protocole complet reste non qualifié.

La garde séquentielle a été rapportée réussie sur Nyx au commit `a8fac29`. La terminaison de la session propriétaire et le refus d'une autorisation liée à son instance de connexion et son PID sur une nouvelle session ont été rapportés réussis au commit `b6b027b`. Cette autorisation et son contrôle existent seulement dans le test ; aucune reconnexion automatique ou garantie de fencing produit n'est démontrée.

Le changement de génération non coordonné après lecture et avant insertion, avec écriture malgré l'autorité devenue périmée, a été rapporté réussi sur Nyx au commit `727e9ce`. Cette modification synthétique contourne volontairement le verrou cible ; elle ne représente pas une course entre acteurs respectant le protocole de verrouillage cible.

Le transfert coordonné avec tentative non bloquante sur le verrou cible, puis refus de l'ancienne génération après transfert, a été rapporté réussi sur Nyx au commit `5d0b9e3`. La perte de la session propriétaire avant transfert, suivie du refus de l'ancienne session et de l'ancienne génération, a été rapportée réussie au commit `c5e65ea`.

La fermeture des sessions du transfert avant ou après commit interne confirmé a été rapportée réussie sur Nyx au commit `60c9bc7`. La perte de réponse COMMIT du transfert suivie d'une reprise sous verrou a été rapportée réussie au commit `5fa36c1`. La coupure avant envoi du commit interne et la relecture de l'ancienne génération ont été rapportées réussies au commit `133723c`.

La résolution d'une ligne conforme après interception de la réponse COMMIT cible a été rapportée réussie sur Nyx au commit `1fe9778` ; le cas absent après coupure avant commit a été rapporté réussi au commit `904611a`. La classification d'une ligne divergente insérée par un acteur externe après coupure a été rapportée réussie au commit `72dc3ac`.

La fermeture des sessions du résolveur avant ou après commit confirmé pour les trois résultats a été rapportée réussie sur Nyx au commit `23eb5c8`. L'interception de la réponse COMMIT de la disposition a été rapportée réussie au commit `45db123`. La coupure avant envoi du commit pour les trois résultats a été rapportée réussie dans un extrait portant les marqueurs du scénario `cad6984` ; l'extrait ne comprend pas de capture explicite du commit exécuté. Le proxy et la fermeture restent orchestrés dans le processus de test ; aucun crash de processus n'est simulé. L'acteur externe synthétique n'acquiert pas le verrou ; le test ne couvre pas une course d'insertion pendant la transaction du worker ni un service de reprise produit. Le fencing reste non qualifié.

## Transition expérimentale de reprise

`ExperimentalWorkerRecovery` encapsule une transition conditionnelle `claimed` vers `recovering`, avec incrément de génération dans une transaction interne courte. Elle refuse les identités invalides et une fin non confirmée par l'appelant. Le résultat `AlreadyRecovering` constate seulement l'état et la génération attendus : il n'identifie pas le propriétaire de la reprise et ne confère aucun droit d'écriture cible. Le booléen fourni par l'appelant n'est pas une preuve de fin ; il n'existe ici ni vérification d'identité du propriétaire ni détection automatique. Le composant n'est pas exposé par une API et ne doit pas être utilisé pour des données réelles.

Le test intégré appelle ce composant après fin confirmée du processus par le harnais. Un intercepteur de test suspend la première transaction avant commit et provoque éventuellement une exception pour le rollback ; une seconde connexion concurrente utilise le même composant. Les refus et les deux issues de concurrence ont été rapportés réussis sur Nyx au commit `b3a90e8`. Les écritures cible plus loin dans le programme restent des expériences distinctes orchestrées par le harnais, non une autorisation fournie par le composant.

Un essai séparé à exécuter coupe le canal interne avant commit ou intercepte sa réponse pendant l'appel réel au composant. Il relit l'état sur une connexion indépendante, répète l'appel avec la même génération et vérifie une seule reprise persistée. La fin du propriétaire est affirmée par le test : aucun processus worker, broker, autorité cible ou service de récupération produit n'est exercé dans cet essai.

```bash
dotnet run --project tests/dotnet/integration/WorkerRecoveryCommitLossProbe/WorkerRecoveryCommitLossProbe.csproj -- .local/contract-python/bin/python scripts/experimental/spike02_proxy_control.py
```

Les deux frontières de commit de cet essai ont été rapportées réussies sur Nyx au commit `a27d242`.

Le test de supervision locale a été rapporté réussi sur Nyx au commit `f6e13e0`. Une extension à exécuter ajoute un identifiant de tentative optionnel à `WorkerClaim`, une méthode expérimentale de prise en charge liée à cet identifiant et une condition de reprise qui compare l'identifiant persistant. Le superviseur associe en mémoire un handle à l'événement, l'exécution, la génération et la tentative. L'essai crée une admission et une prise en charge par les services expérimentaux, puis vérifie notamment que la fin d'une autre tentative ne déclenche pas la reprise.

La correspondance entre identifiant et processus est **affirmée par le superviseur** : elle n'est pas authentifiée et un appelant de confiance peut enregistrer un processus sans rapport avec la tentative. L'ancienne méthode de reprise sans contrôle de tentative reste disponible pour les essais précédents. Ces chemins ne constituent donc pas une frontière de sécurité. Le handle et le ticket ne survivent pas au redémarrage, aucun service n'est démarré par l'API et aucune autorité cible n'est accordée. L'essai utilise une base temporaire neuve avec `EnsureCreated` ; une base persistante nécessite une migration. Aucun véritable worker authentifié, supervision distribuée ou mécanisme de récupération produit n'est démontré. Ne pas utiliser avec des données réelles.

L'essai suivant reste à exécuter sur Nyx :

```bash
dotnet run --project tests/dotnet/integration/WorkerSupervisedRecoveryProbe/WorkerSupervisedRecoveryProbe.csproj -- .local/contract-python/bin/python
```

L'association persistée et le refus de la fin d'une autre tentative ont été rapportés réussis sur Nyx au commit `57cde7b`. Une extension à exécuter ajoute la route expérimentale locale `POST /internal/experimental/v2/claims` avec `eventId`, `executionId` et `attemptId` obligatoires. La route v1 conserve son contrat mais refuse de reconnaître une prise en charge liée à une tentative. L'essai démarre un worker Python avec une tentative, répète la commande et tente une autre identité, puis interrompt le worker avant acquittement. Un second worker reçoit la redélivrance avec une autre tentative : son refus laisse le message redélivrable. Le harnais acquitte finalement le message pour nettoyer la file.

```bash
dotnet run --project tests/dotnet/integration/WorkerAttemptHttpProbe/WorkerAttemptHttpProbe.csproj -- .local/contract-python/bin/python scripts/experimental/spike02_dotnet_worker.py
```

Le comportement de la route v2 et le refus d'une autre tentative après redélivrance ont été rapportés réussis sur Nyx au commit `cabf3bd`. Le transfert expérimental après fin observée suivi de la redélivrance acquittée par la tentative désignée a été rapporté réussi au commit `54a1cd8`. La tentative de remplacement est attribuée par le harnais ; aucun transfert automatique ni nouvel acquittement ne prouve l'exécution métier.

Un essai séparé oppose deux transferts supervisés vers des tentatives différentes. Une barrière suspend le premier avant commit ; PostgreSQL confirme que le second attend. L'essai couvre le commit et le rollback du premier, puis vérifie la répétition du gagnant, le refus de l'autre et l'état durable. Deux superviseurs synthétiques associent au même handle le propriétaire déclaré ; le harnais fournit cette association, sans démontrer l'identité réelle du processus. Cet essai n'utilise ni RabbitMQ ni cible.

```bash
dotnet run --project tests/dotnet/integration/WorkerHandoffRaceProbe/WorkerHandoffRaceProbe.csproj -- .local/contract-python/bin/python
```

Les deux issues de cette concurrence ont été rapportées réussies sur Nyx au commit `d15edbf`. Un essai distinct couvre le commit incertain du transfert supervisé : fermeture avant envoi du commit ou interception de sa réponse, lecture indépendante des identités persistées, répétition identique et refus d'une autre tentative. Deux superviseurs enregistrent le même handle avant la fin du processus synthétique ; le harnais affirme toujours l'association de propriété. L'essai ne couvre ni broker ni autorité cible.

```bash
dotnet run --project tests/dotnet/integration/WorkerHandoffCommitLossProbe/WorkerHandoffCommitLossProbe.csproj -- .local/contract-python/bin/python scripts/experimental/spike02_proxy_control.py
```

Les deux issues de commit incertain ont été rapportées réussies sur Nyx au commit `a339294`. Un essai intégré à exécuter les relie à RabbitMQ : après fin confirmée du worker initial et relecture du transfert, il vérifie le refus HTTP de l'ancienne tentative et d'une tentative non désignée, puis la prise en charge et l'acquittement de la redélivrance par le worker désigné. Les refus utilisent des requêtes HTTP du harnais, pas deux autres workers. L'association de propriété et le démarrage du worker de reprise restent confiés au harnais ; aucune autorité cible n'est accordée.

```bash
dotnet run --project tests/dotnet/integration/WorkerHandoffRedeliveryCommitLossProbe/WorkerHandoffRedeliveryCommitLossProbe.csproj -- .local/contract-python/bin/python scripts/experimental/spike02_dotnet_worker.py scripts/experimental/spike02_proxy_control.py
```

Le secret reste partagé et l'identifiant est fourni par le client : il n'authentifie pas le processus. Aucun mécanisme anti-usurpation ou fencing cible n'est implémenté par cette route ; l'essai n'accorde pas d'autorité d'écriture. La v1 et la méthode interne historique restent expérimentales et ne constituent pas une frontière de sécurité. Le modèle de transfert expérimental ne couvre pas encore une chaîne complète de tentatives ou la détection distribuée de fin. Une migration serait nécessaire pour toute base persistante existante.

## Relais hébergé expérimental

Un `BackgroundService` expérimental est désormais préparé, désactivé par défaut. Il crée des scopes distincts pour la lecture, la réservation et la confirmation ; il utilise un canal RabbitMQ dédié avec confirmations et publication `mandatory`. Il sélectionne seulement les événements `admission.accepted` et publie vers une file configurée sur l'exchange par défaut. Toute publication échouée ou incertaine laisse la réservation `in_flight` ; aucune suspicion ou durée ne déclenche de transfert automatique. Les exceptions sont journalisées par type seulement. Il n'est pas destiné à des données réelles : reprise, topologie, sécurité, migration et arrêt pendant publication restent à qualifier.

L'activation explicite utilise la configuration `ExperimentalRelay:Enabled`, `ExperimentalRelay:Postgres`, `ExperimentalRelay:Broker` et `ExperimentalRelay:Queue` ; les secrets doivent provenir d'une source locale protégée, jamais du dépôt ni de la ligne de commande. Aucun paramètre n'est fourni par défaut. Ne pas activer ce service avant qualification.

Un essai séparé initialise des conteneurs temporaires, admet un événement, démarre le même service hébergé, observe la confirmation et la file, puis demande l'arrêt :

```bash
dotnet run --project tests/dotnet/integration/HostedOutboxProbe/HostedOutboxProbe.csproj
```

Le chemin nominal a été rapporté réussi sur Nyx au commit `6e806c4` ; les journaux complets ne sont pas conservés ici. Une extension préparée teste le non-routage et l'interception d'une confirmation, puis arrête explicitement le service hébergé avant de reprendre sa réservation en génération suivante. La republication est orchestrée par le test : elle ne démontre ni reprise automatique ni déduplication du produit. L'extension reste à compiler et exécuter. Le fencing cible, les images par digest et les dépendances transitives restent à qualifier.
