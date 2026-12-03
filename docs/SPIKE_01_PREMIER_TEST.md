# SPIKE-01 — Premier test du verrou cible

Ce test prépare un premier scénario nominal de [SPIKE-01](SPIKES.md). Il utilise uniquement la cible PostgreSQL expérimentale et son compte d'écriture limité. Il ne teste pas l'autorité interne, les workers obsolètes, la perte de session, les arrêts ou les commits incertains. Il ne qualifie donc ni le spike ni les ADR.

Depuis la racine du dépôt, sur le portable Ubuntu, avec Docker accessible et la cible en état `healthy` :

```bash
docker compose ps
python3 scripts/experimental/spike01_lock.py
```

Trois sessions `psql` distinctes utilisent `docker compose exec` et le client présent dans le conteneur PostgreSQL. A prend un verrou consultatif de session, B constate qu'il ne peut pas l'acquérir, A insère et valide une ligne synthétique, puis une session indépendante vérifie cette écriture. Après libération, B prend le verrou, insère une seconde ligne et la session indépendante vérifie les deux. Les identifiants aléatoires et les valeurs synthétiques restent dans `experimental_clients` après le test ; aucune donnée existante n'est supprimée. Une collision de clé provoque un échec explicite.

Un résultat `OK` pour chaque étape et un code de sortie zéro ne démontrent que ce scénario coopératif : le verrou consultatif n'interdit pas à une session qui l'ignore d'écrire. Un échec ou délai dépassé est non concluant et doit être investigué. Les processus sont arrêtés en fin de test ; une déconnexion PostgreSQL libère le verrou de session.

## Terminaison contrôlée d'une session

```bash
python3 scripts/experimental/spike01_session_loss.py
```

Ce second scénario identifie le PID cible de A, constate que B ne peut pas acquérir son verrou et vérifie une écriture préalable. Le compte administrateur de la fixture termine ensuite précisément cette session ; une session de contrôle vérifie sa disparition. B acquiert alors le verrou, le test tente une écriture avec l'ancien client A et vérifie indépendamment son absence, puis vérifie une écriture de B. Les deux lignes synthétiques valides sont conservées et leurs identifiants sont affichés. L'intervention administrative ne fait pas partie des droits du compte métier. Ne lancer ce test que sur les services expérimentaux de ce dépôt.

Ce test n'exerce ni worker réel suspendu puis réveillé, ni génération d'autorité, ni reconnexion automatique, ni interruption réseau ou commit incertain ; il ne prouve pas l'absence d'une nouvelle connexion obsolète. La terminaison côté serveur et son observation précèdent la reprise de B. Toute erreur ou absence de preuve rend le résultat non concluant.

## Réveil après terminaison de session

Sous Linux, avec Python 3 et les services expérimentaux disponibles :

```bash
python3 scripts/experimental/spike01_wakeup.py
```

Un processus worker A acquiert le verrou sur une session cible dédiée et attend à une barrière avant écriture. Le programme confirme sa suspension effective par `SIGSTOP`, vérifie que B ne peut acquérir le verrou, puis termine la session de A avec le compte administrateur. Après confirmation de sa disparition et acquisition du verrou par B, il réveille A avec `SIGCONT` et lui demande d'écrire. Une connexion indépendante vérifie l'absence de cet effet tardif, puis l'écriture de B. Une ligne synthétique est conservée.

Le worker expérimental conserve la même connexion et ne se reconnecte pas. Il ne dispose pas d'une autorisation métier ou d'une génération réelle ; ce scénario ne prouve donc pas le rejet d'une autorisation périmée après reconnexion, ni les garanties du protocole complet. La suspension d'un processus hôte et l'intervention administrateur ne simulent pas toutes les pannes possibles. Un résultat absent ou une erreur reste non concluant.

## Génération périmée après reconnexion

```bash
python3 scripts/experimental/spike01_stale_authority.py
```

Ce scénario crée une table interne au nom aléatoire pour stocker une génération d'autorité, puis la supprime en fin de test. A reçoit la génération 1 et ferme sa session cible ; B prend le verrou et la génération devient 2. A se reconnecte : il ne peut pas prendre le verrou de B. Après libération par B, A prend le verrou et le script compare l'ancienne génération à la valeur actuelle ; la divergence empêche l'étape d'écriture. Une connexion indépendante vérifie l'absence de la ligne prévue.

Le contrôle est orchestré séquentiellement par le script, sans API métier, sans processus worker distinct pour A et sans tentative SQL effective une fois l'autorisation refusée. Il ne teste pas l'atomicité entre vérification, engagement, arrêt et révocation, ni une reprise concurrente réelle. Une interruption peut laisser la table expérimentale dans la base interne ; son nom est propre à l'exécution. Un résultat absent ou une erreur reste non concluant.

## Interruption après commit et avant checkpoint

```bash
python3 scripts/experimental/spike01_uncertain_commit.py
```

Le script persiste une intention dans une table interne au nom aléatoire. Un worker séparé prend le verrou cible, insère une ligne et confirme son commit, puis attend à une barrière avant checkpoint. Le coordinateur l'interrompt brutalement. Une reprise ne poursuit que si elle obtient le verrou ; elle constate l'absence de checkpoint, lit la ligne cible par une connexion distincte et enregistre la disposition « conforme, origine incertaine », sans réinsérer la ligne. La table interne est supprimée en fin de test ; la ligne cible synthétique reste présente.

Ce scénario injecte une panne **après confirmation observée du commit** ; il ne simule pas la perte de la réponse au commit, une panne avant commit, une cible inaccessible ou une ligne divergente. Le classement prudent reflète l'absence de preuve durable d'attribution dans ce prototype. Le verrou peut rester temporairement détenu après la mort du worker : la reprise attend au maximum dix secondes, puis le test s'arrête sans reprise forcée et le résultat est non concluant. Une interruption du coordinateur peut laisser sa table expérimentale dans la base interne. Ce test ne qualifie pas le protocole complet de reprise.

## Interruption avant commit

```bash
python3 scripts/experimental/spike01_before_commit.py
```

Une intention est persistée dans une table interne temporaire au nom aléatoire. Un worker prend le verrou cible et insère une ligne dans une transaction laissée ouverte. Une connexion indépendante vérifie que cette ligne non validée est invisible. Le coordinateur interrompt le worker avant tout commit ; après acquisition du verrou par la reprise, la connexion de contrôle vérifie que la ligne est toujours absente et que le checkpoint interne est absent. Le scénario ne réinsère pas la ligne et ne crée pas de checkpoint de résolution.

La reprise attend le verrou au maximum dix secondes sans forcer sa libération ; une erreur ou une absence de preuve rend le résultat non concluant. Une interruption du coordinateur peut laisser sa table expérimentale dans la base interne. Ce cas ne démontre ni les conditions métier qui autoriseraient une réinsertion, ni le comportement en cas de réponse de commit perdue.

## Deux cas de résolution : absence et divergence

```bash
python3 scripts/experimental/spike01_resolution_cases.py
```

Le script prépare deux intentions dans une table interne au nom aléatoire et prend le verrou cible. Dans le premier cas, il constate une ligne absente après un arrêt supposé et enregistre ce constat sans insertion. Dans le second, il prépare une ligne synthétique différente de la valeur attendue, constate la divergence et vérifie que la valeur présente n'a pas été modifiée. Les vérifications cible utilisent une connexion distincte ; la ligne divergente reste dans la fixture.

Les deux cas sont exécutés séquentiellement, avec des clés distinctes. L'arrêt est simulé par la situation initiale : aucune demande d'arrêt ni course avec un engagement ne sont testées. La divergence est créée volontairement par une session de fixture sous coordination du script ; le scénario ne simule ni panne, ni réponse de commit perdue, ni changement concurrent externe. Les dispositions expérimentales ne qualifient pas le bilan métier complet. Une interruption du coordinateur peut laisser la table interne temporaire ; toute erreur est non concluante.

## Deux courses : arrêt et révocation contre engagement

```bash
python3 scripts/experimental/spike01_arbitration.py
```

Ce prototype utilise une table interne temporaire avec un état initial `ready`. Pour chaque course, une transaction prend le verrou de ligne et enregistre une décision ; une seconde transaction tente une décision concurrente. La barrière vérifie réellement, via `pg_blocking_pids`, que la seconde transaction attend la première avant de valider celle-ci. Le test vérifie l'état conservé et les effets dans la cible depuis une connexion indépendante. Il couvre les deux ordres d'arrêt contre engagement, puis les deux ordres de révocation contre engagement ; chaque ordre utilise une clé différente. Deux lignes synthétiques sont conservées en cible lorsque l'engagement gagne.

Le modèle est volontairement réduit : une décision unique remplace l'état initial, et une décision concurrente perdante n'est pas acceptée. Il ne modélise pas une demande d'arrêt durable après l'engagement d'un lot, ni le cycle de vie complet des autorisations, ni une API ou des workers de production. Les transactions sont coordonnées par le script, sans panne ; elles ne démontrent pas l'absence de course dans le produit. Le compte interne administrateur sert uniquement à l'expérimentation. Une interruption peut laisser la table interne temporaire ; toute erreur est non concluante.

## Deux ordres avec intention d'arrêt durable

```bash
python3 scripts/experimental/spike01_stop_intent.py
```

Deux transactions internes concurrentes arbitrent, sous verrou de ligne, un engagement de lot et une demande d'arrêt : arrêt avant engagement, puis engagement avant arrêt. La barrière vérifie l'attente réelle de la seconde transaction avec `pg_blocking_pids`. Dans le premier ordre, le lot ne s'engage pas ; dans le second, la demande d'arrêt est tout de même persistée et le lot déjà engagé peut produire son effet cible. Les deux cas vérifient ensuite que l'intention d'arrêt empêche l'engagement d'un autre lot. Une ligne synthétique est conservée en cible.

L'intention est durable pendant le scénario, mais la table interne expérimentale est supprimée en fin de test. L'achèvement du lot est simulé ; aucune panne ni reconnexion n'est injectée. L'engagement ne porte pas encore une identité complète de lot, tentative et session et ne passe pas par une API ; ce modèle ne qualifie pas le protocole de production ni la course avec révocation. Une interruption peut laisser la table interne temporaire ; toute erreur est non concluante.

## Deux contrôles : session bloquée et droits du compte métier

```bash
python3 scripts/experimental/spike01_blocked_session.py
```

Le premier contrôle vérifie que la reprise ne prend pas le verrou tant qu'une session le détient. Le second essaie, depuis le compte métier, de terminer une session de contrôle appartenant à l'administrateur cible ; le refus attendu et la survie de cette session sont vérifiés. Un administrateur distinct termine ensuite la session détentrice ; sa disparition est vérifiée avant l'acquisition du verrou par la reprise. Aucune ligne métier n'est écrite.

Le contrôle des droits porte seulement sur une session appartenant à un autre rôle. PostgreSQL peut autoriser un rôle à terminer des sessions appartenant au même rôle : ce test ne démontre donc pas une interdiction générale de terminaison pour le compte métier. La session initiale n'est pas figée au niveau système, et aucune intervention opérationnelle ou perte réseau n'est simulée. L'intervention administrateur concerne uniquement une session synthétique créée par le test. Toute erreur est non concluante.

## Deux contrôles du compte métier

```bash
python3 scripts/experimental/spike01_writer_privileges.py
```

Le premier contrôle interroge les privilèges effectifs du compte métier sur la table expérimentale : `SELECT` et `INSERT` attendus, `UPDATE` et `DELETE` non attendus. Le second utilise uniquement des sessions synthétiques créées par le test : une session du compte métier détient le verrou, une autre du même compte tente de la terminer, puis une session administrateur indépendante vérifie la fin de la session initiale avant la reprise du verrou.

Le résultat attendu est que PostgreSQL autorise ici la terminaison d'une autre session du même rôle. Cela complète le refus observé sur la session administrateur ; cela ne justifie pas une terminaison automatique ni une reprise sans vérification des effets. Le contrôle de privilèges utilise les fonctions PostgreSQL et ne remplace pas un inventaire exhaustif des droits, rôles hérités, fonctions et objets. Une erreur ou une permission différente de celle attendue rend le scénario non concluant et nécessite une analyse.

## Deux contrôles du verrou entre transactions

```bash
python3 scripts/experimental/spike01_lock_transactions.py
```

Une session acquiert un verrou consultatif de session. Le premier cas valide une insertion et vérifie par une connexion distincte que la ligne existe ; une autre session vérifie que le verrou demeure occupé après `COMMIT`. Le second annule une insertion et vérifie l'absence de la ligne ; la même session concurrente vérifie que le verrou demeure occupé après `ROLLBACK`. Après libération explicite, elle peut acquérir le verrou. La ligne validée reste dans la fixture.

Ce test vérifie les transactions PostgreSQL avec `psql` et une connexion physique conservée. Il ne teste pas le comportement de Psycopg, de SQLAlchemy ou d'un pool, ni une perte de session ou une panne pendant un commit. Une erreur est non concluante.

## Deux contrôles avec SQLAlchemy, Psycopg et NullPool

```bash
docker compose build spike01-python
docker compose --profile tools run --rm --no-deps spike01-python
```

La construction télécharge les dépendances Python et nécessite un accès aux registres. L'image expérimentale utilise Python 3.14.2, SQLAlchemy 2.0.58 et Psycopg 3.3.9 avec son paquet binaire ; ces versions sont des candidates de test, pas un verrouillage complet des dépendances ni une qualification de production. Le service monte les seuls secrets cible nécessaires au scénario. Il ne publie aucun port et n'écrit aucune donnée métier.

Le premier cas utilise `NullPool` : une connexion prend le verrou, une seconde ne peut pas le prendre, puis la fermeture de la première permet à la seconde de l'obtenir. Un nouveau PID vérifie qu'une nouvelle session est ouverte. Dans le second cas, une session administrateur termine la session du propriétaire du verrou ; le script vérifie sa disparition, l'invalidation de la connexion SQLAlchemy et l'acquisition ultérieure du verrou par une autre connexion.

SQLAlchemy peut établir une nouvelle connexion après traitement approprié de l'invalidation ; ce test ne fournit aucun garde-fou métier contre une reconnexion obsolète, ni pool de production, ni autorisation ou reprise complètes. Une erreur est non concluante. Ne pas publier les secrets ni les URL de connexion.

## Deux contrôles : reconnexion et autorisation expérimentale

Avec l'image `spike01-python` déjà construite :

```bash
docker compose --profile tools run --rm --no-deps spike01-python /workspace/spike01_sqlalchemy_reconnect.py
```

Une session portant le verrou est terminée par l'administrateur. Le premier cas vérifie l'invalidation de la connexion SQLAlchemy, le refus d'une commande tant que la transaction invalide n'a pas été annulée, puis la création d'une nouvelle session après rollback. Une connexion concurrente prend le verrou entre-temps. Le second cas laisse la session reconnectée acquérir le verrou, puis un garde expérimental compare l'ancien PID au PID courant et refuse l'autorisation précédente. Une connexion distincte vérifie l'absence de la ligne qui aurait été insérée.

Le PID sert ici uniquement de repère local pour l'expérience ; il ne constitue pas un identifiant de session fiable pour le produit. Le garde est une condition dans le script, sans API ni arbitrage atomique, et ne vérifie ni génération, ni tentative, ni lot. L'expérience ne démontre pas qu'un worker Synapsia réel empêche les écritures après reconnexion ou que les autorisations sont sûres. Toute erreur est non concluante.

## Deux coupures autour du commit avec Psycopg

Avec l'image `spike01-python` déjà construite :

```bash
docker compose --profile tools run --rm --no-deps spike01-python /workspace/spike01_commit_disconnect.py
```

Un proxy TCP local, limité au conteneur de test, relaie une connexion Psycopg vers la cible. Dans le premier cas, il ferme le canal avant l'envoi du commit. Dans le second, il intercepte le message PostgreSQL `CommandComplete` correspondant au commit et ferme le canal avant de le transmettre au client. Dans les deux cas, le client doit constater une erreur, puis une connexion indépendante prend le verrou et vérifie l'absence ou la présence conforme de la ligne. Le second cas laisse une ligne synthétique en cible.

Le trafic PostgreSQL entre le proxy et la cible utilise `sslmode=disable` uniquement dans ce réseau expérimental isolé. L'interception de la réponse du serveur constitue une preuve d'injection dans ce scénario précis, pas une simulation exhaustive de toutes les pertes réseau. Le test ne persiste ni intention ni checkpoint, n'effectue aucune reprise métier ni attribution et ne teste pas le moteur SQLAlchemy. Le verrou est attendu au maximum dix secondes ; un délai ou une autre erreur rend le résultat non concluant. Ne jamais utiliser ce proxy avec des secrets ou données réels.

## Deux résolutions après coupure réseau

```bash
docker compose build spike01-recovery
docker compose --profile tools run --rm --no-deps spike01-recovery
```

Le service de test reçoit uniquement les secrets du compte interne expérimental et du compte d'écriture cible ; la construction utilise la même image de base et les mêmes dépendances candidates que les tests SQLAlchemy/Psycopg. Les deux bases doivent être démarrées et disponibles.

Pour chaque cas, une intention est d'abord enregistrée dans une table interne expérimentale. Le proxy coupe le canal soit avant l'envoi du commit, soit après avoir intercepté sa réponse. Après l'erreur client et la vérification de l'absence de checkpoint, une connexion de reprise prend le verrou cible ; une autre connexion lit la cible. La résolution enregistre soit l'absence sans réinsertion, soit la présence conforme avec origine incertaine, puis vérifie qu'aucune insertion supplémentaire n'a eu lieu. La table interne est supprimée en fin de test ; une ligne cible synthétique est conservée dans le second cas.

Ce prototype utilise un compte interne administrateur pour sa fixture et une identité simplifiée de ligne ; il ne teste ni l'API, ni les rôles du produit, ni les autorisations de reprise, ni l'atomicité du bilan complet. La classification est un choix conservateur du scénario, pas une preuve d'attribution. L'injection utilise `sslmode=disable` et des données synthétiques uniquement, dans le réseau local expérimental. Toute erreur est non concluante.

## Deux contrôles de finalisation interne

Avec l'image `spike01-recovery` déjà construite :

```bash
docker compose --profile tools run --rm --no-deps spike01-recovery /workspace/spike01_finalize_atomic.py
```

Sous verrou cible, le test crée et vérifie une ligne synthétique conforme. Le premier cas prépare une disposition et un checkpoint dans une transaction interne, puis ferme sa connexion avant commit ; une connexion indépendante vérifie qu'aucun des deux changements ne persiste. Le second valide les deux changements ensemble, les vérifie par une connexion distincte puis répète la finalisation pour vérifier qu'une seule disposition reste associée à la ligne. Les tables internes expérimentales sont supprimées en fin de test ; la ligne cible est conservée.

La fermeture volontaire d'une connexion avec transaction ouverte représente une interruption avant commit, pas une panne de la base ni une confirmation de commit interne perdue. L'unicité est limitée à une clé synthétique ; le scénario ne teste pas le bilan complet, les rejets ou les demandes concurrentes de finalisation. L'intention et la disposition de conformité sont préparées par le test : ce dernier ne réexécute pas la coupure réseau. Toute erreur est non concluante.

## Finalisation d'un lot de plusieurs lignes

```bash
docker compose --profile tools run --rm --no-deps spike01-recovery /workspace/spike01_batch_finalization.py
```

Ce scénario interne synthétique utilise trois dispositions, dont deux rejets distincts. Il prépare checkpoint, dispositions et compteur dans une transaction, puis ferme la connexion avant commit et vérifie leur annulation. Deux connexions tentent ensuite la même finalisation ; la seconde est observée en attente du verrou du lot. Après validation, une connexion indépendante contrôle le bilan. Une répétition avec une disposition incompatible est refusée sous ce même verrou, puis le bilan est revérifié.

Les dispositions et identités de lignes sont des fixtures, non les résultats du moteur de migration ; le test ne couvre ni lots multiples, ni seuil de rejet, ni mise à jour concurrente extérieure au protocole, ni confirmation de commit interne perdue. La base cible n'est pas consultée. Les tables internes sont supprimées en fin de test ; une interruption peut les laisser présentes. Toute erreur est non concluante.

## Deux lots et seuil de rejets

```bash
docker compose --profile tools run --rm --no-deps spike01-recovery /workspace/spike01_reject_threshold.py
```

Avec un seuil expérimental d'un rejet distinct, le premier lot atteint le seuil et est validé. Le second contient un rejet déjà compté et un nouveau rejet : le nombre distinct dépasse le seuil, sa transaction cible est annulée et le cumul ainsi que l'arrêt sont enregistrés dans la base interne. Le test vérifie indépendamment la conservation de la première écriture et l'absence de celle du lot déclencheur ; une tentative de lot suivant est refusée. Une ligne synthétique est conservée en cible.

Les rejets et la taille de seuil sont préparés par le script ; ce test ne couvre pas leur identification par le moteur, la persistance des dispositions de toutes les lignes ni une panne entre les transactions cible et interne. Il ne prouve pas l'atomicité distribuée et ne qualifie pas le traitement complet du seuil. Les tables internes sont supprimées à la fin ; une interruption peut les laisser présentes. Toute erreur est non concluante.

## Deux contrôles de finalisation concurrente

```bash
python3 scripts/experimental/spike01_concurrent_finalization.py
```

Le premier cas utilise deux transactions internes réelles tentant d'insérer la même disposition pour la même clé. Une barrière observe avec `pg_blocking_pids` que la seconde transaction attend effectivement la première ; après commit, une connexion indépendante contrôle qu'une seule disposition est présente. Le second cas compare une demande présentant une disposition différente avec cette valeur et refuse la demande dans le script ; la valeur persistée est revérifiée. La table interne expérimentale est supprimée en fin de test.

Le contrôle de divergence est une logique simplifiée, sans API métier ni comparaison atomique avec une modification concurrente ; `ON CONFLICT DO NOTHING` ne constitue pas à lui seul un refus de contenu incompatible. Ce test n'inclut ni checkpoint, ni compteurs de rejets, ni cible, ni panne après commit interne. Une interruption peut laisser la table expérimentale dans la base interne. Toute erreur est non concluante.

## Deux workers et autorité durable expérimentale

```bash
docker compose build spike01-coordination
docker compose --profile tools run --rm --no-deps spike01-coordination
```

Le service de test reçoit les secrets expérimentaux des deux comptes cible et du compte administrateur interne. Il lance deux processus Python distincts ; chacun utilise une connexion cible dédiée et une connexion interne. Une table interne temporaire représente une exécution, une génération, une tentative, un jeton de session, un lot et la résolution du lot précédent. L'autorisation initiale est enregistrée après acquisition du verrou cible ; B ne peut se substituer à A qu'après avoir acquis ce verrou et vérifié la cible.

Le premier cas suspend A après autorisation. B constate que le verrou est occupé et que la suspicion ne transfère pas la génération. A est réveillé, écrit son lot autorisé et libère le verrou ; B l'acquiert, examine l'effet précédent, enregistre sa propre autorité et écrit son lot. Le second cas suspend A, termine sa session cible par une intervention administrative et confirme sa disparition. B acquiert le verrou, constate l'absence du lot A et écrit son propre lot. A est réveillé ; la perte de sa connexion est constatée et une reconnexion est d'abord bloquée par B, puis une fois le verrou libéré, l'ancien tuple d'autorité est refusé. Une connexion indépendante vérifie les deux lignes dans chaque cas.

Le troisième cas réveille A après la perte de session mais avant la reprise de B : même si l'ancien tuple reste courant dans la base interne et si A peut reprendre le verrou, le worker expérimental refuse l'ancienne autorisation faute de continuité de session. Il essaie la commande normale d'écriture, et une lecture indépendante vérifie qu'elle n'a aucun effet ; une commande de diagnostic distincte vérifie également l'état du tuple. Le quatrième interrompt B après acquisition du verrou mais avant l'enregistrement du transfert d'autorité ; un nouveau B ne reprend qu'après acquisition du verrou et résolution du lot précédent, puis l'ancien A est réveillé. Les effets sont contrôlés indépendamment. Si le verrou de B n'est pas encore libéré lors de la tentative du remplaçant, le scénario est non concluant et ne force pas la reprise.

Le cinquième cas intercepte la confirmation du commit interne du transfert de B et interrompt ce worker. Après acquisition du verrou, un worker C relit la génération effectivement validée, constate l'absence du lot de B et enregistre son propre transfert avant d'écrire. A est ensuite réveillé et son ancienne autorisation est refusée ; les effets sont vérifiés par une connexion distincte. Le proxy est limité au réseau expérimental et la reprise immédiate échoue sans forcer le verrou si la session précédente n'est pas encore terminée.

Le sixième cas intercepte la réponse du commit cible d'un worker autorisé et interrompt ce worker. Le remplaçant acquiert le verrou, retrouve le lot incertain et constate la ligne conforme ; il enregistre « présence conforme, origine incertaine » sans réinsérer. L'ancien A est réveillé et son ancienne autorisation est refusée. Une connexion indépendante vérifie les lignes réellement présentes et leur absence de doublon.

Le septième cas prépare une ligne divergente, suspend A et met fin à sa session. Le remplaçant détecte la divergence sous verrou, conserve provisoirement le créneau et refuse deux tentatives d'engagement du lot suivant. Il enregistre ensuite une disposition expérimentale de rejet, sans modifier la ligne divergente, puis engage un lot distinct. L'ancien A est réveillé et son autorisation précédente est refusée. Le rejet est une disposition simplifiée : seuils, bilan complet et checkpoint atomique restent hors de ce scénario.

Le huitième cas coupe, via le proxy local, la connexion cible du remplaçant pendant la résolution. Le prototype enregistre un état bloqué, refuse deux demandes de lot suivant et conserve la génération expérimentale. Un autre worker se connecte ensuite à la cible restée disponible, prend le verrou, relit la ligne précédente et ne poursuit qu'après l'avoir résolue. Ce cas teste une perte de canal d'un participant, **pas une indisponibilité générale du serveur cible**, qui reste à expérimenter. Les résultats sont vérifiés sur une connexion indépendante.

Le neuvième cas intercepte la confirmation d'un commit cible et enregistre une intention d'arrêt après l'engagement du lot. Après interruption du worker, un remplaçant prend le verrou et résout la ligne présente et conforme avec origine incertaine ; deux tentatives d'engagement du lot suivant sont refusées. L'arrêt et la résolution sont relus dans l'état interne, les effets cible sont vérifiés indépendamment et l'ancien worker est réveillé. L'acteur, la résolution et l'identité de cette opération restent simplifiés ; aucune API, clôture complète, checkpoint de lot ou interruption pendant l'enregistrement de l'arrêt ne sont testés.

Le dixième cas relie la perte de confirmation cible, le réveil d'un ancien worker et la finalisation d'un checkpoint, d'une disposition de présence conforme et de deux rejets distincts préparés comme fixtures. Le remplaçant ne peut engager ni écrire le lot suivant avant finalisation. Une transaction interne préparée puis interrompue laisse les dispositions, le checkpoint et le compteur absents ; une seconde les enregistre ensemble. Une répétition concurrente attend le verrou, reconnaît le bilan existant et ne le réapplique pas ; une répétition incompatible est refusée sous verrou. Le remplaçant engage et écrit ensuite le lot suivant. Une connexion distincte vérifie la ligne conforme, les deux valeurs divergentes inchangées et l'écriture suivante. Les rejets sont injectés par le scénario, sans moteur de mapping ni seuil de rejets ; la finalisation et les répétitions sont orchestrées par le test, sans API métier.

Le onzième cas répète la demande d'acquisition du verrou dans la session qui le détient. Le worker expérimental doit la reconnaître sans acquérir une deuxième fois le verrou consultatif réentrant ; une seule libération doit alors suffire pour qu'un autre worker puisse le prendre. Après reprise du verrou par la première session, son ancienne autorisation est refusée même si son tuple est encore présent en base, et une lecture indépendante vérifie l'absence d'effet. Ce cas ne qualifie pas les chemins d'un futur worker ni toutes les pertes possibles de connexion.

## Indisponibilité réelle de la cible expérimentale

Sur le portable Ubuntu, avec les bases et l'image `spike01-recovery` déjà disponibles, depuis la racine du dépôt :

```bash
python3 scripts/experimental/spike01_target_outage.py
```

Le script arrête temporairement **le service Compose `postgres-target` de ce projet**. Ne pas lancer pendant une autre expérience ou un travail utilisant cette cible. Le volume nommé est conservé. Pendant l'arrêt, un conteneur de test vérifie l'échec réel de connexion, enregistre un état interne bloqué et vérifie que deux demandes de lot suivant sont refusées. Le script redémarre la cible, attend son retour puis lance une reprise : sous verrou, elle relit la cible, enregistre la résolution d'absence et autorise un nouveau lot, vérifié par une autre connexion. Une ligne synthétique est conservée.

Le script tente de redémarrer la cible en cas d'erreur, mais une interruption brutale de l'hôte ou du processus peut empêcher ce nettoyage. Dans ce cas, relancer depuis la racine du dépôt : `docker compose start postgres-target`, puis vérifier `docker compose ps`. Une table interne temporaire peut subsister après interruption. Ce scénario utilise des processus et une table d'état simplifiés ; il ne teste pas le réveil d'un ancien worker, le seuil de rejets, ni la persistance d'un bilan complet. Une erreur est non concluante. Ne jamais utiliser ce scénario sur une cible réelle.

Ce prototype utilise directement un compte interne administrateur, sans API ni authentification interservices ; le jeton de session et l'identité de l'objet de connexion sont des repères locaux, pas une preuve indépendante de continuité. Le contrôle du chemin normal d'écriture est expérimental et ne prouve pas l'absence de contournement dans un futur worker réel. Le transfert d'autorité, la résolution et l'écriture ne constituent pas encore le protocole métier complet : le bilan de lignes et la clôture restent simplifiés. La vérification avant écriture ne constitue pas à elle seule un mécanisme de fencing. Les opérations utilisent `sslmode=disable` uniquement dans le réseau expérimental isolé. Les tables internes sont supprimées en fin de test ; les lignes cibles synthétiques demeurent. Une interruption peut laisser une table interne ; toute erreur est non concluante.

## Deux interruptions du transfert d'autorité

Avec l'image `spike01-coordination` construite :

```bash
docker compose --profile tools run --rm --no-deps spike01-coordination /workspace/spike01_transfer_crash.py
```

Le script prépare un état interne synthétique puis lance un worker B distinct qui prend le verrou cible et prépare son transfert d'autorité dans une transaction interne. Le premier cas interrompt B avant le commit ; une connexion indépendante confirme que l'ancienne génération reste persistée. Le second interrompt B après confirmation du commit, avant toute écriture cible ; la nouvelle génération reste persistée. Dans les deux cas, la reprise acquiert le verrou, vérifie l'absence de la ligne du lot précédent, enregistre sa résolution et une nouvelle génération, puis écrit une ligne contrôlée indépendamment.

Le travail initial et l'absence du lot précédent sont des fixtures ; ce script ne réutilise pas les workers complets du scénario précédent. Il ne teste pas une confirmation interne perdue, un ancien worker réveillé, une résolution non établie ou une modification concurrente d'autorité. Le compte interne administrateur sert uniquement à l'expérimentation ; la table est supprimée en fin de test et les lignes cibles synthétiques restent présentes. Toute erreur est non concluante.

## Deux coupures du commit interne de transfert

Avec l'image `spike01-recovery` déjà construite :

```bash
docker compose --profile tools run --rm --no-deps spike01-recovery /workspace/spike01_internal_commit_loss.py
```

Un proxy TCP local relaie une connexion vers la base interne. Le premier cas coupe le canal avant envoi du commit du transfert de génération ; le second intercepte sa réponse `COMMIT` avant sa transmission au client. La reprise acquiert le verrou cible, puis verrouille et relit l'état interne pour distinguer l'ancienne génération de la nouvelle avant d'enregistrer une génération de reprise. Elle n'écrit aucune donnée cible. La table interne expérimentale est supprimée en fin de test.

Ce scénario utilise une connexion synthétique et une table simplifiée, sans worker suspendu, session cible précédente, résolution de lot ou API métier. L'absence de réponse au client est injectée par le proxy ; elle ne représente pas toutes les pannes possibles. `sslmode=disable` est limité au réseau expérimental et aux secrets de démonstration. Un délai ou une autre erreur est non concluant ; la reprise ne force jamais le verrou cible.

## Worker : arrêt et révocation contre engagement

Avec l'image `spike01-coordination` construite :

```bash
docker compose --profile tools run --rm --no-deps spike01-coordination /workspace/spike01_worker_decisions.py
```

Quatre ordres sont exécutés : arrêt puis engagement, engagement puis arrêt, révocation puis engagement, engagement puis révocation. Un processus worker conserve une session cible verrouillée ; une transaction interne arbitre l'engagement avec la décision de l'acteur. Une barrière observe avec `pg_blocking_pids` l'attente de la transaction concurrente avant de valider la première. Une connexion indépendante vérifie les effets réels dans la cible. Quand l'arrêt suit l'engagement, il est conservé et empêche le lot suivant ; quand l'engagement précède la révocation, cette dernière n'est pas acceptée.

Le worker associe l'engagement à une exécution, une génération, une tentative, un jeton expérimental et un lot ; avant l'écriture, il compare ces valeurs et vérifie le PID de sa connexion cible. Après une révocation gagnante, le script répète aussi une demande d'engagement et d'écriture, qui doivent rester refusées.

Ce worker et l'acteur accèdent directement à une table interne simplifiée, sans API. Le PID et le jeton ne constituent pas une preuve de continuité suffisante pour le produit. La terminaison du lot est simulée et aucune panne n'est injectée ; la répétition d'une commande locale ne teste pas le transport ni une redélivrance RabbitMQ réelle. Les tables internes sont supprimées à la fin ; les lignes cibles synthétiques des lots engagés sont conservées. Les secrets sont expérimentaux et `sslmode=disable` est limité au réseau isolé. Toute erreur est non concluante.

Conserver la sortie, le commit utilisé et les versions réelles de Docker et PostgreSQL dans le compte rendu de l'expérimentation, sans secrets. Pour qualifier SPIKE-01, réaliser et documenter tous les scénarios et critères de [son protocole](SPIKES.md#spike-01--coordination-et-exclusion-des-écritures).
