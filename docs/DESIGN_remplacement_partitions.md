# Design — Remplacement sûr des partitions du magasin

> Statut : **réalisé en 3.2.1** (`magasin_partitions.py`, `tools/sauvegarde_magasin.py`),
> essayé sur un release jetable. Préalable au déploiement du planificateur externe
> (`tools/scheduler/`), qui multiplie par environ 7 le nombre de remplacements.

## 1. Problème

`gh release upload --clobber` supprime l'asset existant **avant** d'envoyer le nouveau.
La documentation de `gh` le dit : si l'envoi échoue, l'original est perdu.

Le scénario redouté se déroule en deux temps :

1. un envoi échoue (réseau, 502, job tué) : la partition du mois en cours a disparu ;
2. la collecte suivante lit les autres mois, ne voit aucune anomalie et crée une partition
   du mois avec son seul lot frais.

Le premier temps est visible depuis la 3.1.20 (job en échec). Le second reste
**silencieux** : les gardes actuelles ne lèvent que si le flux n'a **aucune** partition.

## 2. Appels concernés

| Emplacement | Flux |
|---|---|
| `Forecast.py`, `mirror_to_store` | `database_paris` |
| `forecast_t2m_hd.py`, `mirror_to_store` | `database_paris_t2m` |
| `fetch_montsouris_vintages.py`, `mirror_to_store` | `database_paris_montsouris_vintages` |
| `fetch_observations.py`, `mirror_to_store` | `database_paris_observations` |
| `fetch_observations_6m.py`, `mirror_to_store` | `database_paris_observations_6m` |
| `core/store/github.py`, `GitHubReleaseStore.upload` | tous les flux neige, via `core/store/mirror.py` : `db_megeve`, `_hd`, `_mf_local`, `_mf_summary`, `_arpege_pe`, `db_obs_alpes` |
| idem, via `tools/seed_store.py` et `apps/snow/pipeline/seed_store.py` | amorçage |

Les `gh release download … --clobber` n'écrasent qu'un fichier local : non concernés. Sur
`dev/ui`, l'amorçage envoie déjà sans `--clobber` et refuse un flux présent : à conserver.

## 3. Principe : envoyer à côté, vérifier, puis renommer

Trois noms par partition, `N` étant le nom canonique `<flux>_<AAAA-MM>.parquet` :

| Nom | Rôle |
|---|---|
| `N` | partition en service, la seule que lisent les pipelines |
| `N.nouveau` | version envoyée, en attente de vérification puis de bascule |
| `N.ancien` | version précédente, gardée jusqu'à la fin de la bascule |

**Invariant : à tout instant, au moins une copie complète et vérifiée existe sur le release.**

| Étape | Action | Présents ensuite |
|---|---|---|
| 0 | Reprise d'une bascule interrompue (§4), avant de lire l'existant | `N` |
| 1 | Envoi de `N.nouveau`, sans `--clobber` | `N`, `N.nouveau` |
| 2 | Re-téléchargement et comparaison à la tranche attendue | `N`, `N.nouveau` |
| 3 | Contrôle que `N` n'a pas changé depuis sa lecture (id et `digest`) | `N`, `N.nouveau` |
| 4 | Renommage `N` → `N.ancien` | `N.ancien`, `N.nouveau` |
| 5 | Renommage `N.nouveau` → `N` | `N`, `N.ancien` |
| 6 | Relecture de la liste : `N` porte l'id et le `digest` vérifiés à l'étape 2 | `N`, `N.ancien` |
| 7 | Suppression de `N.ancien` | `N` |

- **Renommage** : `PATCH /repos/{dépôt}/releases/assets/{id}` avec `name`. Il ne transfère
  aucune donnée ; l'absence de `N` entre les étapes 4 et 5 devrait durer une seconde
  environ, contre toute la durée de l'envoi aujourd'hui (29 Mo pour `db_megeve`).
- **Première partition d'un mois** : étapes 1, 2, 5, 6 et témoin (§6).
- **Échec réseau d'un renommage** : il a pu aboutir. On relit la liste et on décide sur
  l'état constaté, jamais par un nouvel essai aveugle.
- **Étape 3** : `concurrency` empêche deux jobs d'un même flux, pas un script lancé à la
  main. Si `N` a changé, on abandonne en supprimant `N.nouveau`.
- **Nom déjà pris** : GitHub ne documente pas ce que fait un renommage vers un nom
  existant. La procédure vérifie donc toujours que le nom visé est libre.

## 4. Reprise après interruption

Menée par le **seul pipeline du flux**, sous son groupe `concurrency`, avant toute lecture.
L'état se déduit des seuls noms présents :

| `N` | `.nouveau` | `.ancien` | Interruption | Reprise |
|---|---|---|---|---|
| ✔ | | | aucune | rien |
| ✔ | ✔ | | étapes 1 à 3 | supprimer `.nouveau` : rien ne prouve qu'il est complet, et la collecte se rejoue |
| | ✔ | ✔ | entre 4 et 5 | `.nouveau` a été vérifié avant l'étape 4 : le relire, puis le renommer en `N` ; illisible → renommer `.ancien` en `N` |
| ✔ | | ✔ | étapes 6 ou 7 | relire `N`, puis supprimer `.ancien` ; `N` illisible → arrêt en erreur, rien n'est supprimé |
| ✔ | ✔ | ✔ | anormal | supprimer `.nouveau`, puis comme la ligne précédente |
| | | ✔ | anormal | renommer `.ancien` en `N`, avec avertissement |
| | ✔ | | première partition du mois, ou anormal | seule copie : lisible → renommer en `N` ; illisible → arrêt en erreur, **jamais** de suppression |
| | | | mois neuf ou perdu | voir §6 |

Deux règles couvrent tous les cas :

- **ne jamais supprimer un asset sans avoir relu avec succès celui qui le remplace** ;
- un asset dont l'état n'est pas `uploaded` (reste d'un envoi coupé) est un débris, jamais
  une copie.

La reprise est rejouable : interrompue à son tour, elle repart du nouvel état constaté.

## 5. Noms temporaires et filtrage

Le suffixe suit `.parquet`, ce qui rend les noms invisibles des filtres **actuels** :

| Filtre | `N.nouveau`, `N.ancien` |
|---|---|
| `core/store/partition.parse_partition_name` (se termine par `.parquet`) | ignorés |
| `_store_partition_names` des 5 scripts racine (`endswith(".parquet")`) | ignorés |
| Sentinelle `check-snow-freshness` (`[.]parquet$`) | ignorés |
| `gh release download --pattern N` (nom exact) | ignorés |

Un préfixe ou un infixe (`tmp_…`, `…_tmp_2026-12.parquet`) est exclu : il produirait un nom
de partition valide pour un flux inexistant. Des tests figeront ces quatre lignes.

## 6. Partition du mois anormalement absente

L'absence de `N` en début de mois est normale. Il faut donc une **preuve que la partition a
existé** : un petit asset témoin `N.temoin`, créé une fois après la première écriture
réussie du mois et jamais réécrit.

| `N` | `N.temoin` | Conclusion |
|---|---|---|
| ✔ | ✔ | normal |
| ✔ | | créer le témoin (migration des partitions existantes, ou coupure juste avant) |
| | | mois neuf : première écriture autorisée |
| | ✔ | **partition perdue : arrêt en erreur, aucune écriture** |

- Contrôle fait **avant** de lire l'existant, après la reprise du §4, puis confirmé par
  deux relectures espacées de quelques secondes (la liste peut avoir du retard).
- Le témoin contient la liste des mois connus du flux : un mois clos perdu se voit aussi,
  alors qu'un mois sans aucune donnée (PE-ARPEGE sous quota) reste normal. Seuls les
  témoins des deux derniers mois sont conservés, soit 22 assets
  au plus pour 11 flux (limite GitHub : 1 000 assets par release, 64 aujourd'hui).
- **Toute consultation doit être stricte** : une erreur réseau ne doit pas passer pour une
  liste vide. `GitHubReleaseStore.list` renvoie `[]` sur erreur ; l'option `strict=True`
  de `dev/ui` devient obligatoire côté pipeline.
- Sortie de l'erreur : intervention humaine seulement (restaurer une copie, ou supprimer
  le témoin pour accepter la perte).

## 7. Dashboard pendant la bascule

Le dashboard ne répare rien et n'écrit rien. Aujourd'hui, un téléchargement en 404 pendant
un envoi le fait basculer sur le parquet **gelé** de git, donc sur des données anciennes.

1. **`N` absent, `N.ancien` présent** : lire `N.ancien` à la place de `N`. Il est complet et
   n'a qu'une collecte de retard.
2. **404 au téléchargement** (liste mémorisée 30 s, donc périmée) : vider cette mémoire,
   relire la liste, réessayer une fois. Le repli sur git ne vient qu'ensuite.
3. **Cache** : la signature reste le couple (nom, `updated_at`). Si la lecture passe par
   `N.ancien`, sa signature diffère de celle de `N` : le rerun suivant recharge la version
   en service.

Un dashboard non mis à jour ne se comporterait pas plus mal qu'aujourd'hui. L'ordre de
livraison reste : lecture d'abord, écriture ensuite.

## 8. Où placer le code

Les scripts racine n'importent jamais `core/`. Deux options :

- **A, recommandée : un module racine unique**, `magasin_partitions.py`, importé par les
  5 scripts, et son équivalent dans `core/store/`. La procédure est trop délicate pour
  exister en 6 exemplaires.
- **B : copie inline** dans chaque script, comme le miroir actuel : 5 copies identiques à
  maintenir, garanties par un test.

Retenu : l'option A, avec deux fichiers identiques vérifiés par un test. `persist`, la fraîcheur et la complétude ne changent pas.

## 9. Preuves exigées avant livraison

1. **Coupure à chaque opération** : sur un magasin simulé, arrêter la procédure après la
   première opération, puis la deuxième, jusqu'à la dernière, de même pendant la reprise.
   Après chaque coupure : une copie complète existe, et la collecte suivante retrouve
   toutes les lignes.
2. **Variante** : l'opération coupée a abouti côté serveur, mais sa réponse s'est perdue.
3. Mois neuf, partition perdue, liste en erreur, asset à l'état de débris, `N` modifié entre
   la lecture et la bascule.
4. Dashboard : lecture à chaque état intermédiaire, sans repli sur git.
5. **Essai réel sur un release jetable** (`data-store-essai`), avec accord préalable, pour
   lever ce que la documentation ne dit pas : renommage vers un nom existant, évolution de
   `updated_at` et du `digest` au renommage, délai de mise à jour de la liste, liste
   complète au-delà de 100 assets.
6. **Copie locale de toutes les partitions** avant la première exécution réelle.

## 10. Limites

- Une collecte interrompue avant l'étape 5 perd son lot, comme aujourd'hui. Les flux à
  fenêtre glissante se rattrapent ; un vintage manqué ne se rattrape pas.
- Environ 10 appels à l'API par écriture au lieu de 4. Avec le planificateur, l'ordre de
  grandeur est de 100 à 150 par heure, pour une limite de 1 000 par dépôt.
- Les *releases immuables* de GitHub ne doivent pas être activées sur `data-store` (elles ne
  le sont pas) : elles visent à figer les assets.
- Une suppression manuelle de `N`, de ses copies **et** de son témoin reste indétectable.

## 11. Constats de l'essai réel (27/12/2026)

- Renommer conserve l'identifiant et l'empreinte, et change `updated_at`. Un nom occupé
  est refusé (422), au renommage comme à l'envoi.
- **L'adresse publique d'un nom peut servir l'ancien contenu quelques secondes** après un
  remplacement. Pipelines : lecture par identifiant. Dashboard : empreinte contrôlée.
- Sans jeton, la liste du release peut avoir 60 s de retard. Le dashboard demande une liste
  fraîche quand un fichier ne correspond plus.
- Au-delà de 100 assets, les trois façons de lister sont complètes.
- Durée d'une lecture suivie d'un remplacement : 7 à 22 s, et 28 s pour 31 Mo.

## 12. Garde-fous ajoutés

- Refus d'écrire un lot où manquent un run, une heure ou une station déjà stockés, ou un flux
  qui n'a pas été lu dans le magasin.
- Sauvegarde quotidienne dans `data-store-sauvegarde` : une version par jour et par partition
  modifiée, 14 jours, puis la dernière de chaque mois. Alerte si une partition disparaît ou
  perd plus de la moitié de sa taille.
