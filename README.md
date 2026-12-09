# Décisions d'architecture de Synapsia

La documentation de conception se trouve dans [`docs/`](docs/). La [feuille de route](docs/ROADMAP.md) décrit les jalons et les [protocoles des spikes](docs/SPIKES.md) précisent les premières expérimentations.

Le [guide du socle expérimental](docs/SOCLE_EXPERIMENTAL.md) décrit son installation et ses vérifications locales.

Ce répertoire conserve les décisions structurantes, leurs alternatives et les preuves attendues. Les documents décrivent le MVP local ; ils ne constituent ni des tests réussis ni une qualification de production.

**Statuts :** `Proposé` signifie soumis à arbitrage ; `Accepté` signifie que la décision a été explicitement validée, sans présumer de son implémentation ; `Remplacé` ou `Abandonné` conserve l'historique et indique la décision de remplacement ou la raison. Une modification majeure fait l'objet d'un nouvel ADR lié au précédent.

**Qualification technique :** `Non testé`, `Expérimentation en cours`, `Qualifié` ou `Hypothèse infirmée`. Elle est indépendante du statut de décision : accepter une expérimentation ne prouve pas ses garanties. Toute qualification doit référencer les preuves, la version testée et le périmètre exact. La date de décision est renseignée lors d'une validation explicite ; la date de rédaction ne la remplace pas.

Les principes des ADR 0001 à 0008 et 0010 ont été acceptés le 2 décembre 2026 ; leur qualification reste distincte et limitée au périmètre des preuves documentées. Les ADR 0002 à 0004 sont partiellement testés sur prototype, sans qualification globale. Les autres statuts restent ceux de leurs ADR, même lorsque des scénarios isolés ont depuis été rapportés. Les détails non tranchés et les choix DM-01 à DM-10 restent ouverts.

| ADR | Sujet | Références et preuve attendue | Décision | Qualification |
| --- | --- | --- | --- | --- |
| [0001](docs/adr/0001-api-et-worker.md) | Propriété de l'état et séparation API / worker | AR-01 ; commandes idempotentes, autorité et charge | Accepté | Non testé |
| [0002](docs/adr/0002-admission-outbox-et-rabbitmq.md) | Admission durable, outbox et récupération | AR-02 ; confirmation perdue, non-routage et crash après acquittement | Accepté | Partiellement testé sur prototype ; non qualifié |
| [0003](docs/adr/0003-exclusion-des-ecritures-cibles.md) | Exclusion des écritures et worker obsolète | AR-03 ; expérimentation avec effets réels dans la cible | Accepté | Partiellement testé sur prototype ; non qualifié |
| [0004](docs/adr/0004-preuves-et-commits-incertains.md) | Preuves de lots et commit incertain | AR-04 ; injection avant/après commit et vérification indépendante | Accepté | Partiellement testé sur prototype ; non qualifié |
| [0005](docs/adr/0005-contrats-interservices.md) | Contrats interservices et valeurs exactes | AR-05 ; jeux de conformité communs | Accepté | Non testé |
| [0006](docs/adr/0006-fichiers-rapports-et-purge.md) | Fichiers immuables, rapports et purge | AR-06 ; interruptions, export et restauration | Accepté | Non testé |
| [0007](docs/adr/0007-traitement-csv-et-memoire.md) | Lecture CSV de référence et traitement borné | AR-07 ; D09/D10-R et cas défavorables | Accepté | Non testé |
| [0008](docs/adr/0008-identite-technique-et-secrets.md) | Identité technique et secrets locaux | AR-08 ; permissions, secrets sentinelles et tests négatifs | Accepté | Non testé |
| [0010](docs/adr/0010-compatibilite-du-moteur.md) | Compatibilité des sémantiques du moteur et reprise | TS-11 ; reprise compatible et incompatibilité bloquée | Accepté | Non testé |
| [0011](docs/adr/0011-orientation-control-plane-dotnet.md) | Orientation .NET du Control Plane | Walking Skeleton et contrats interlangages | Proposé | Non testé sur .NET |

Chaque ADR indique les garanties recherchées, les alternatives et les scénarios nécessaires à sa qualification. Les détails non arbitrés restent modifiables ; toute restriction fonctionnelle nouvelle doit être validée dans le périmètre concerné.
