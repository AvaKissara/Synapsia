# Contrats expérimentaux

Le schéma `schemas/experimental/admission-command-v1.schema.json` est un candidat Draft 2020-12 pour une **commande logique**, pas une requête HTTP publiée. Son `$id` est un identifiant local fictif, non une adresse à télécharger. L'organisation doit provenir d'un contexte authentifié et autorisé ; le schéma ne démontre ni authentification ni autorisation.

Les chaînes opaques non vides et le rejet des propriétés inconnues sont des choix expérimentaux à arbitrer. Les limites de taille, les espaces seuls, la forme des identifiants, la représentation HTTP et la compatibilité des versions ne sont pas définis par ce candidat. Aucun nettoyage, changement de casse ou normalisation Unicode implicite n'est autorisé pour les comparaisons. L'idempotence, l'unicité et l'atomicité sont des règles d'état qui ne peuvent pas être prouvées par JSON Schema.

`examples/experimental/admission-command-v1-cases.json` contient des données synthétiques et un verdict structurel attendu, pas des commandes réelles. Chaque futur validateur C#, Python et TypeScript doit exécuter les mêmes cas en Draft 2020-12, sans coercition, puis comparer ses résultats. Vérifier séparément la conservation des octets et les comparaisons Unicode ; un verdict de schéma ne la prouve pas. Les nombres exacts, dates et champs optionnels ne sont pas présents dans cette commande et demanderont leurs propres jeux de conformité lorsqu'un contrat les utilisera.

Le contrat reste proposé et non qualifié. Aucun validateur n'est choisi ni installé par ces fichiers ; les références distantes ne doivent pas être résolues implicitement. Voir [le protocole d'admission](../docs/WALKING_SKELETON_ADMISSION.md).
