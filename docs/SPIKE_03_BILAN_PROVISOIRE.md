# SPIKE-03 — Bilan provisoire des expériences

**Date du bilan :** 2026-12-03  
**Statut :** en cours ; critères de qualification complets non établis.  
**Origine :** sorties rapportées dans la conversation par l'utilisatrice depuis le portable ; les journaux complets, fichiers JSON et états Git de ces essais n'ont pas été examinés indépendamment. Les commits ci-dessous identifient les versions publiées proposées pour les exécutions, sans constituer une attestation du code effectivement exécuté.

Le [protocole SPIKE-03](SPIKES.md#spike-03--lecture-csv-transformations-et-ressources) et les [commandes expérimentales](SPIKE_03_PREMIER_TEST.md) décrivent le périmètre et les limites des scénarios. Aucun résultat ne qualifie à lui seul l'ADR 0007, les critères produit ou ER-01.

## Observations fonctionnelles rapportées

| Expérience | Résultat rapporté | Portée et limites |
| --- | --- | --- |
| Lecture CSV Python, publiée à partir de `8da9820` | 21/21 cas conformes aux attendus déclaratifs. | Fixtures ciblées ; le mode strict de `csv` n'a pas été démontré pour toutes les structures mal formées. |
| Entiers, décimaux et clés composites (`76293c3`) | 23/23 cas conformes, dont doublon à travers une frontière illustrative de lot. | Conversions et règles de format expérimentales ; ni cible PostgreSQL ni collation réelle. |
| Bornes de transformation (`489d982`) | 18/18 cas conformes, dont limites inclusives et expansions intermédiaires. | `append` et `replace` sont des prototypes ; simulation et exécution réelles ne sont pas couvertes. |
| Lecture brute Polars 1.32.3 (`938f1f0`) | 9 divergences sur 21 cas, notamment en-têtes, ligne physique vide et tailles. Le cas de doublons simples correspond aux attentes. | Les motifs des rejets ne sont pas comparés ; le script est descriptif et peut retourner zéro malgré des divergences. |
| Validation Python puis groupement Polars (`bb5d2b3`) | 22/22 cas conformes : 21 fixtures CSV et une fixture de clé composite. | Le lecteur et les DataFrames conservent les données en mémoire ; dates et conversions entières des exemples restent en Python, les décimaux ne sont pas traités par Polars. |
| Identité et artefact (`582e9ff`) | Refus rapporté d'une source modifiée et d'artefacts partiels, altérés ou incompatibles ; reconstruction réussie. | Scénario local à un processus ; ni immuabilité concurrente ni durabilité après coupure système démontrées. |
| Source, capture et reprise sur disque (`5831d09`, `cfb3d48`, `357b00a`) | Modifications détectées aux barrières testées ; deux passes sur une même capture ; reprises après interruptions de processus rapportées réussies. | Validation simplifiée ; pas de stockage immuable, de panne d'alimentation ni de processus métier intégré. |
| Publication et intégrité (`d298be2`, `55ce2ff`, `334de86`) | Courses de publication, détection d'une altération et nettoyage ciblé après fin confirmée rapportés réussis. | Un lien physique permet de modifier le contenu publié ; reçu SQLite et confirmation de fin restent des modèles synthétiques. |
| Reçus et reprise PostgreSQL (`6daa107`, `f6a0435`, `88dfd5f`, `6cfd82b`) | Conflits et commit incertain testés ; reprise de fichier publié, deux reprises concurrentes, puis blocage PostgreSQL observé lors d'un commit ou d'une interruption avant commit. | Sorties rapportées, journaux non archivés ici ; compte expérimental, fixture fixe et aucune transaction atomique entre fichier et base. |

La lecture brute Polars, avec les paramètres testés, ne suffit pas à elle seule pour les règles des fixtures. Le prototype hybride est une piste pour les cas couverts, sans décision de production à ce stade. Les comparaisons d'empreintes et les lectures successives des prototypes ne garantissent pas qu'une source ne change pas pendant le traitement.

## Mesures exploratoires rapportées

Sur le portable, les deux fichiers de 100 000 lignes et 12 colonnes pesaient chacun 6 688 950 octets. Après un échauffement, trois processus par scénario ont été mesurés :

| Scénario | SHA-256 du fichier | Lecture, min–max | Préparation, min–max | Groupement, min–max | Pic RSS par processus, min–max |
| --- | --- | --- | --- | --- | --- |
| Clés uniques | `94d4c842c51068204eaf8ceb8c635eddc8431784b91f1d52463b2c876549c0f9` | 0,398–0,520 s | 0,048–0,051 s | 0,016–0,033 s | 189 710 336–190 590 976 octets |
| Clés répétées | `e268aa1878a25dc3d7257e567814f895b7d194ac4178b8762013e98db786e14b` | 0,377–0,421 s | 0,041–0,050 s | 0,016–0,026 s | 177 717 248–178 012 160 octets |

Le bilan local indiqué est `.local/spike03/measurements/20261203T225027Z_fd8fd7ca.json`, pour l'outil publié à `70dab2c`. Les temps de vérification figurent dans le JSON, mais n'ont pas été communiqués dans la sortie examinée ici. Il ne faut pas additionner ces phases pour revendiquer une durée de migration complète.

Un parcours distinct de 100 000 lignes, 50 colonnes et 49 800 445 octets a également été rapporté réussi : lecture 4,122 s, vérification 0,537 s, contrôle des clés 0,034 s, pic RSS du processus 537 317 376 octets. Empreinte du fichier : `24e5ed8b417afed97ac737b4049c613395ab7e0616513af4dc1d1258263dd665`. Bilan local indiqué : `.local/spike03/measurements/pressure_20261203T225312Z_8bdf6449.json`, pour l'outil publié à `759012e`.

Ces résultats sont des observations de processus individuels, pas des pics mémoire agrégés ; la charge large ne comporte qu'un parcours. Les fichiers ne sont pas D10-R, les scénarios ne réalisent ni migration complète ni persistance cible et les valeurs ne sont pas comparables aux objectifs de bout en bout. L'environnement WSL 2, Python et les ressources ont été communiqués pour une campagne précédente, mais les métadonnées des deux JSON SPIKE-03 n'ont pas encore été revues.

## Critères et travaux ouverts

1. **Lecture et référence logique :** étendre les cas CSV mal formés, vérifier les dialectes et les limites aux frontières ; traiter la concurrence autour de `csv.field_size_limit` et l'identité de la source entre les passes.
2. **Traitement global :** démontrer toutes les occurrences de clés transformables avant insertion sur plusieurs frontières de lots, avec nombreux doublons et rejets ; vérifier les valeurs Unicode et la collation effective de la cible. Les scénarios actuels n'effectuent aucune insertion.
3. **Sémantique complète :** comparer conversions, décimaux et transformations dans les véritables chemins de simulation et d'exécution ; tester erreurs de configuration et expansions sans troncature ni allocation excessive. Les tests isolés ne qualifient pas le catalogue.
4. **Artefacts et reprise :** intégrer identité complète, intégrité, publication, reprise et reconstruction ; tester interruptions, concurrence, artefacts incomplets ou incompatibles et gestion des orphelins. L'expérience actuelle ne prouve pas une publication durable ni un stockage immuable.
5. **Ressources et preuves :** figer D10-R et son oracle indépendant, mesurer sur ER-01 selon le protocole prescrit, avec démarrage froid, échauffement et répétitions ; relever temps, mémoire agrégée, pic worker et stockage maximal. Compléter les charges défavorables, les erreurs de ressource et le manque d'espace. Revoir les JSON, versions et journaux bruts avant conclusion.

**SPIKE-03 reste non qualifié.** L'ADR 0007 conserve sa qualification actuelle ; les essais synthétiques fournissent des indications partielles sans établir ses garanties complètes.
