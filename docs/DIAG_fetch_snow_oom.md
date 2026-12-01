# Diagnostic — panne du flux ensemble neige (`fetch-snow`) par manque de mémoire

État au 2026-12-01 : **points 1 et 6 codés en v3.1.14, points 2, 3 et 5 en v3.2.0-rc.7 ; point 4 et isolement du flux en job dédié non retenus à ce stade.**
Suivi : issue #43 « Neige · Flux ensemble en panne depuis le 01/10 (OOM du runner) ».

## Symptômes

- Le job `fetch-snow` échoue de façon quasi systématique dans le groupe « Ensemble Megève » :
  « The runner has received a shutdown signal » 40 à 47 s après l'entrée dans le groupe (quelques
  cas à 4-5 min). Quelques échecs à ~45 min sans aucune étape ni journal (`BlobNotFound`) : runner
  perdu, signature d'une VM figée par manque de mémoire.
- Les journaux du script sont vides avant le kill : stdout bufferisé (pas de `PYTHONUNBUFFERED`).
- Dernier succès normal : **2026-10-01 09:22 UTC** (job 110304113058). Premier échec :
  **2026-10-01 17:07 UTC** (job 110486443875). Succès isolé le 17/10 à 00:44 (job 117263012933).
  Le « succès » du 07/11 n'en est pas un pour l'ensemble : timeout de l'API Open-Meteo à 60 s
  avant le chargement de l'existant.
- Conséquence : **aucun run ensemble persisté depuis début octobre** (pas de partition
  `db_megeve_2026-11` dans le magasin). Les membres bruts n'étant retenus que ~3 j par l'API,
  ce trou n'est pas rattrapable.

## Ce qui a été écarté

- Code et dépendances identiques entre le dernier succès et le premier échec (pandas 3.0.6,
  pyarrow 25.0.1, aucun commit de code).
- Image du runner (20260920 → 20260927) : non déterminante, le succès du 17/10 et un échec du
  25/10 tournaient sur la même famille d'image (20261012).
- Réseau : téléchargement des 4 partitions en ~3 s.
- Dépôt public : `ubuntu-latest` = 4 vCPU / **16 Go**.

## Mesure

Run réel rejoué en local (Mac) sur une copie du magasin, payloads API du jour, écriture
confinée à un dossier de travail — outil : `tools/diag_snow_ensemble_memory.py`. Mémoire =
`phys_footprint` échantillonné par étape (la RSS macOS est trompeuse sous compression/swap).

Base : 17,34 M lignes, **2,5 Go en mémoire** (97 % de lignes membres ; `model`/`kind`/`site` en
`str`, non catégoriels). Partitions : 2026-07 0,49 M lignes, 2026-08 7,8 M, 2026-09 8,7 M,
2026-10 0,18 M.

| Étape | Durée | Mémoire au pic | Mémoire en fin |
|---|---|---|---|
| `load_existing` (magasin, toutes partitions) | 3,6 s | 5,6 Go | 5,6 Go |
| `filter_fresh_rows` | 4,4 s | 5,6 Go | 4,2 Go |
| `persist` (fusion + tri + écriture) | 18 s | 8,4 Go | 5,8 Go |
| **`core/store/mirror.changed_months`** | **98 s** | **19,5 Go** | 10 Go |

Pic du process : **20,4 Go** (« peak memory footprint » de `/usr/bin/time -l`).

`changed_months` concatène existant + combiné (~34,7 M lignes) puis fait un
`drop_duplicates(keep=False)` sur toutes les colonnes : **+13 Go à elle seule**. La chronologie
concorde avec les journaux CI (chargement/filtre/fusion ~30-40 s, puis kill).

Interprétation (inférence, non mesurée sur le runner) : le pic croît avec la base
(~+290 000 lignes par jour collecté) ; fin septembre il a dépassé la mémoire réellement
disponible du runner. Le succès isolé du 17/10 indique une zone limite plutôt qu'un seuil net.

## Correctif proposé (ordre de priorité, à valider avant codage)

1. **`changed_months` sans copie pleine base** — le gain majeur. Comparer, par mois, des
   empreintes de lignes (`pd.util.hash_pandas_object`, 8 o/ligne, multiensembles triés) au lieu
   d'un `drop_duplicates` sur la concaténation : ~140 Mo au lieu de ~13 Go, reste générique pour
   tous les flux. Garde-fou complémentaire pour un flux d'ensemble : les mois modifiés sont
   nécessairement ceux des `run_date` du lot frais.
   **Codé** (`core/store/mirror.py`, test d'équivalence avec l'ancienne implémentation dans
   `tests/test_store_sync.py`). Banc synthétique de 2 M lignes (schéma proche, libellés `str`) :
   +246 Mo / 9 s contre +1 348 Mo / 16 s → extrapolé à 17 M lignes ≈ **+2 Go au lieu de
   ~13 Go**. Le surcoût restant vient surtout du hachage des libellés `str` (le point 4 le
   réduit). Le pic du process devrait retomber vers celui de `persist` (~8,4 Go) — à confirmer
   en rejouant `tools/diag_snow_ensemble_memory.py`.
2. **Lecture bornée par partitions ENTIÈRES** (`store_mirror.load_existing`) : charger en entier
   les mois des `run_date` du lot candidat (seuls réécrivables) ; pour un modèle dont le dernier
   run est dans un mois plus ancien (référence de `mask_stale_tail`), parcourir les partitions de
   la plus récente à la plus ancienne et n'extraire que ce dernier run (lecture pyarrow filtrée
   sur `model`). Divise ~par 2 le volume en fin de mois et stoppe la croissance non bornée.
3. **`mirror_to_store(..., allowed_months=...)`** : si un mois modifié n'a pas été chargé en
   entier → refus de TOUT le miroir (aucun upload). Preuve qu'un mois non chargé n'est jamais
   réécrit.
4. **Libellés `model`/`kind`/`site` en catégories** dès la lecture (~÷2 sur l'existant).
   Piège : le lot frais reste en `str`, le `concat` de `persist` repasserait la base fusionnée
   en `object` (plus lourd) ; il faut aligner les catégories des deux côtés et revoir
   `same_rows` (compare les dtypes) — touche `core/pipeline/ensemble_runs.py`.
5. **En mode magasin, `persist()` écrit dans un fichier temporaire**, jamais sur le parquet gelé
   suivi par git (sinon il le tronquerait à la fenêtre chargée).
6. **CI** : `PYTHONUNBUFFERED=1`, `timeout` par flux dans `run_flux`, `timeout-minutes` sur le
   job ; isoler l'ensemble dans son propre job pour qu'une VM tuée ne prive plus les autres flux.
   **Codé** (v3.1.14) sauf l'isolement en job dédié : `PYTHONUNBUFFERED=1`, `timeout 15m` par
   flux, `timeout-minutes: 100`.

Inchangé : magasin injoignable / listing vide / téléchargement en échec → le pipeline lève.

Cible estimée (à vérifier après codage) : pic ~20 Go → **3-4 Go** avec 1+2+4, y compris en fin
de mois (partition pleine ~8,7 M lignes) ; ~8,4 Go (pic de `persist`) avec le seul point 1.

## Lecture bornée (v3.2.0-rc.7)

- `core/store/window.load_window` : partitions ENTIÈRES des mois ≥ mois du plus ancien
  `run_date` candidat (tout mois postérieur compris), plus, pour chaque modèle absent de ces
  mois, son seul dernier run, extrait des partitions antérieures par filtres pyarrow (référence
  de `mask_stale_tail`). `apps/snow/pipeline/store_mirror.load_existing_window` lie cette
  lecture au flux ensemble ; `load_existing` (lecture intégrale) reste celle des autres flux.
- `mirror_to_store(..., writable_from=…)` : un mois modifié antérieur à la borne → refus de
  TOUT le miroir, aucun upload. Un mois sans partition encore (premier poll du mois) est
  réécrivable : il est vide par définition.
- `persist()` écrit dans un fichier jetable en mode magasin, jamais sur le parquet gelé.
- `same_rows` tente d'abord l'égalité ordonnée (un round-trip parquet conserve l'ordre), plus
  exigeante que l'égalité ensembliste, avant le repli canonique inchangé : la vérification de
  chaque partition uploadée n'est pas affaiblie, elle évite seulement deux tris complets.

Mesure (Linux, 4 vCPU / 15 Go, RSS échantillonnée 20 ms + `ru_maxrss`), instantané du
magasin du 2026-12-01 (17,44 M lignes), lot synthétique de 98 640 lignes
(`--synthetic`, l'API étant injoignable depuis l'environnement de mesure) :

| Scénario | Avant | Après |
|---|---|---|
| Run du 01/12 06Z (partition du mois quasi vide) | 7,0 Go | **0,37 Go** |
| Run du 30/09 18Z (réécriture d'une partition pleine, 8,8 M lignes) | 11,7 Go | **7,1 Go** |

Le second scénario borne le pire cas : la fenêtre ne dépasse jamais un mois plein et les
mois suivants. Le pic restant (miroir de la partition pleine : écriture, relecture,
comparaison) ne croît plus avec l'historique. Magasins de travail avant/après comparés
partition par partition : mêmes lignes, même ordre, mêmes partitions réécrites.

## Tests prévus (sans réseau, `LocalDirStore`)

- Aucune partition hors fenêtre écrite ; refus du miroir par `allowed_months` ; round-trip
  `same_rows`.
- Nouvelle `changed_months` == ancienne sur des jeux synthétiques (ajout, remplacement d'un
  couple, aucun changement, mois clos intact).
- Essai à blanc : fusion bornée == fusion complète sur les couples (run_date, modèle) concernés.
- Rejouer `tools/diag_snow_ensemble_memory.py` avant/après sur le même instantané et les mêmes
  payloads : pic attendu largement sous 16 Go.

## Reprendre la mesure

```bash
W=<dossier de travail hors dépôt>
gh release download data-store --pattern 'db_megeve_20??-??.parquet' -D "$W/store_snapshot"
pip install psutil   # hors macOS
PYTHONUNBUFFERED=1 python tools/diag_snow_ensemble_memory.py "$PWD" "$W"
# sans réseau, pire cas (partition pleine réécrite) :
PYTHONUNBUFFERED=1 python tools/diag_snow_ensemble_memory.py "$PWD" "$W" --synthetic=2026-09-30T18:00
```

Le premier passage appelle l'API et met les réponses en cache (`$W/payloads.json`) ; les
suivants rejouent le même lot. Espacer les passages qui appellent l'API (HTTP 429 en rafale).
Sur une machine à 8 Go, le pic actuel déborde en swap : lire le pic, pas la mémoire finale.
