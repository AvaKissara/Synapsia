# Synapsia — Vision du projet

> **Plateforme d'intégration, de migration et de synchronisation des données.**

**Statut :** validé

## 1. Contexte et problématique

Les systèmes d'information évoluent au fil du temps. Les entreprises doivent faire cohabiter des applications hétérogènes, moderniser des logiciels historiques, intégrer de nouveaux services et transférer des données entre des modèles parfois incompatibles.

Ces opérations ne se limitent pas à la copie de données. Elles impliquent de comprendre les structures existantes, de préserver les relations et les règles métier, de traiter les anomalies, de maîtriser les erreurs et de vérifier la cohérence des résultats. Une interruption, un doublon ou une transformation incorrecte peut compromettre les processus qui dépendent de ces données.

La multiplication des scripts spécifiques et des interventions manuelles peut également rendre les migrations difficiles à reproduire, à maintenir et à auditer.

## 2. Vision

Synapsia a pour ambition de rendre les échanges de données entre systèmes hétérogènes plus accessibles, fiables, maîtrisables et traçables.

La plateforme doit permettre de préparer, simuler, approuver, exécuter et contrôler des migrations ainsi que, progressivement, des flux de synchronisation. Elle associe des connecteurs extensibles, des transformations déclaratives et versionnées, un moteur de traitement et des mécanismes de suivi opérationnel.

L'objectif n'est pas uniquement de transférer des données d'un système à un autre, mais de permettre aux utilisateurs de comprendre ce qui sera exécuté, de maîtriser les risques et de disposer d'éléments vérifiables sur le résultat obtenu.

## 3. Utilisateurs cibles

Synapsia s'adresse principalement aux professionnels impliqués dans l'intégration et l'évolution des systèmes d'information :

- ingénieurs intégration, développeurs et équipes data ;
- équipes SI chargées de la modernisation ou du remplacement d'applications ;
- éditeurs de logiciels et intégrateurs accompagnant leurs clients dans la reprise de données ;
- responsables de projet, référents métier et personnes chargées de valider ou de contrôler les migrations.

Ces publics constituent des cibles envisagées. Leur besoin réel et la pertinence commerciale du produit restent à valider.

## 4. Proposition de valeur

Synapsia vise à offrir un cadre commun pour :

- **Comprendre** les sources, les destinations, leurs structures et la qualité des données.
- **Préparer** les correspondances entre modèles et les règles de transformation, y compris les relations entre données à terme.
- **Anticiper** les erreurs grâce au profilage, à la prévisualisation et à la simulation sans écriture métier dans la cible.
- **Maîtriser** l'exécution grâce à une approbation explicite, au traitement par lots et à des mécanismes de reprise et d'arrêt contrôlé.
- **Vérifier** les résultats par la réconciliation, l'identification des rejets et la production de rapports exploitables.
- **Capitaliser** sur les configurations versionnées, réutilisables et documentées pour faciliter les opérations futures.

## 5. Principes fondateurs

| Principe                          | Engagement de conception                                                                                                                                                                                                                                                           |
| --------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Intégrité des données             | Préserver la cohérence des informations et des relations prises en charge ; identifier les anomalies plutôt que les masquer.                                                                                                                                                       |
| Maîtrise humaine                  | L'exécution repose sur une révision précise, simulée et approuvée. Toute modification de la configuration approuvée ayant une incidence sur les données lues, transformées ou écrites, sur les conditions d'exécution ou sur les risques associés impose une nouvelle approbation. |
| Reproductibilité                  | Versionner les configurations et les règles. À entrées et conditions équivalentes, les transformations doivent produire des résultats équivalents.                                                                                                                                 |
| Résilience                        | Prévoir la reprise après incident, l'idempotence des écritures prises en charge et un arrêt contrôlé aux frontières des lots, sans présumer de la reprise après un arrêt volontaire.                                                                                               |
| Traçabilité                       | Retracer les décisions, les transformations, la progression et les résultats des lots, avec les références nécessaires à l'audit et à l'analyse des erreurs, sans conserver systématiquement une copie des données traitées ni exposer inutilement d'informations sensibles.       |
| Sécurité et confidentialité       | Limiter les privilèges, protéger les secrets et les fichiers, contrôler les accès et garantir l'isolation des organisations avant tout usage multi-organisation.                                                                                                                   |
| Interopérabilité et extensibilité | Permettre l'ajout progressif de connecteurs et de transformations sans refonte du cœur du moteur.                                                                                                                                                                                  |
| Sobriété architecturale           | Introduire les composants techniques en réponse à des besoins identifiés, en privilégiant la maintenabilité et l'exploitabilité.                                                                                                                                                   |
| Maîtrise du déploiement           | Prévoir une architecture conteneurisée adaptable à un environnement local ou cloud, sans présumer d'une qualification pour tous les environnements clients.                                                                                                                        |

## 6. Place de l'intelligence artificielle

L'intelligence artificielle a vocation à assister les utilisateurs dans la compréhension des schémas, la suggestion de correspondances et de règles de transformation, ainsi que l'explication des anomalies.

Elle ne constitue pas le moteur d'exécution des migrations. Ses suggestions doivent rester distinctes des configurations approuvées, être vérifiables et faire l'objet d'une validation humaine. Le moteur exécute exclusivement des opérations autorisées, déterministes et testables.

Le recours à l'IA ne doit ni compromettre la confidentialité des données ni être une condition nécessaire au fonctionnement du moteur.

## 7. Première étape : démontrer une migration fiable

Le premier livrable sera un prototype local, mono-organisation, utilisant des données synthétiques et préparé à une isolation multi-organisation ultérieure.

Il couvrira un parcours complet de migration d'un fichier CSV vers une structure PostgreSQL existante :

**Configurer → Profiler → Mapper → Simuler → Approuver → Exécuter → Réconcilier → Consulter le rapport.**

Ce parcours devra démontrer la maîtrise de la préparation, de l'exécution et du contrôle des résultats, notamment au moyen de configurations approuvées et versionnées, du suivi des traitements, de la gestion des rejets et de la reprise après incident.

Les modalités détaillées de simulation, d'approbation, de reprise et d'arrêt contrôlé, ainsi que les critères d'acceptation correspondants, seront définis dans le document `MVP_SCOPE.md` et la spécification fonctionnelle.

Le premier livrable ne vise pas à couvrir l'intégralité des besoins d'intégration d'une entreprise. Il doit démontrer la fiabilité du cœur du système avant d'en élargir les usages.

## 8. Perspectives et limites

Les évolutions envisagées comprennent la prise en charge de SQL Server et d'autres sources, la migration de données relationnelles plus complexes, la synchronisation incrémentale unidirectionnelle planifiée, l'assistance IA au mapping et l'industrialisation du déploiement et de la supervision.

Synapsia n'a pas vocation, dans son périmètre initial, à créer ou refondre automatiquement les schémas cibles, à modifier les données sources, à exécuter du code de transformation libre, à synchroniser les systèmes dans les deux sens ou à garantir un retour arrière global automatique.

L'ouverture à des données réelles ou à des utilisateurs externes nécessitera des garanties de sécurité, de confidentialité et d'exploitation adaptées et vérifiées. Le prototype ne constitue pas à lui seul un service prêt pour la production d'un client.

## 9. Critères de réussite de la vision

La première étape sera considérée comme convaincante si une démonstration reproductible permet de :

- préparer et exécuter une migration à partir d’une configuration versionnée, soumise à une simulation puis approuvée ;
- identifier et expliquer les enregistrements rejetés ou ignorés ;
- reprendre une exécution interrompue par un incident, sans doublons ni effets indésirables dans les scénarios testés ;
- vérifier les résultats à l'aide de contrôles de réconciliation adaptés aux transformations, en expliquant les écarts entre données lues, écrites, rejetées et ignorées ;
- retracer les décisions, la progression et le résultat des lots, avec les références nécessaires à l'analyse des erreurs ;
- installer et exploiter le prototype à partir d'une documentation technique et de scénarios de test.

Les objectifs chiffrés de performance, de volumétrie et de disponibilité seront définis dans les exigences non fonctionnelles, puis évalués par des tests.

## 10. Objectif du projet et démarche

Synapsia constitue également un projet d'approfondissement professionnel en architecture applicative, intégration SI, ingénierie des données, systèmes distribués et exploitation.

La démarche privilégie une conception argumentée, des incréments fonctionnels démontrables, des tests d'intégration et de résilience, ainsi qu'une documentation des choix et de leurs limites. La réussite du projet ne dépend pas de sa commercialisation : elle repose d'abord sur la qualité de sa conception, de son implémentation et des preuves apportées.

Ce document exprime la direction du projet. Les fonctionnalités détaillées, les exigences non fonctionnelles, le modèle de domaine, les décisions techniques et la feuille de route seront précisés dans les documents dédiés et pourront évoluer à mesure que la conception progresse.
