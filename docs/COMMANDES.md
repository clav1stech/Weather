# Commandes du projet

Mémo unique des commandes utiles (lancement, pipelines, tests, non-régression,
archivage, export). Toutes se lancent depuis la **racine** du dépôt.
Environnement : dépendances dans `requirements.txt`
(`pip install -r requirements.txt`).

---

## Dashboards (Streamlit)

```sh
# Dashboard canicule (Paris) — point d'entrée : routage/sidebar, code dans app/
streamlit run meteo_app.py

# Dashboard neige (Megève) — point d'entrée : routage/sidebar, code dans apps/snow/app/
streamlit run snow_app.py
```

---

## Pipeline de collecte — canicule (racine)

> **Partie critique** : ces scripts alimentent `data/database_paris.parquet` et les xlsx
> legacy. Ne jamais les remanier à l'occasion d'un chantier dashboard.

```sh
# Source principale — fetch API Open-Meteo (le workflow le lance toutes les 2h)
python3 Forecast.py

# Scrape legacy Météociel — argument de cycle optionnel (défaut : cycle courant)
#   auto : 0Z / 12Z uniquement ; 6Z / 18Z réservés au déclenchement manuel (AIFS/GEFS)
python3 Forecast_legacy.py 0Z
python3 Forecast_legacy.py 12Z

# Contrôle croisé OM ↔ legacy (médiane-vs-médiane), même argument de cycle
python3 validate_cross_pipeline.py 0Z

# Orchestrateur manuel (Forecast + legacy + contrôle croisé selon le cycle)
#   n'est plus appelé par le workflow ; sert au lancement manuel (bouton dashboard)
python3 run_dual.py
```

---

## Pipeline de collecte — neige (apps/snow/pipeline/)

> Parquets dans `apps/snow/data/`, jamais dans `data/` (réservé canicule/Paris).
> En production, tout passe par `run_forecast.yml` (jobs `fetch-snow` toutes les 2 h,
> `fetch-snow-obs` horaire).

```sh
# Flux ensemble (membres + mean/spread Open-Meteo) → apps/snow/data/db_megeve.parquet
python3 apps/snow/pipeline/fetch_ensemble.py

# Flux maille fine (AROME France HD + ICON-D2) → apps/snow/data/db_megeve_hd.parquet
python3 apps/snow/pipeline/fetch_hd.py

# Observations Météo-France Alpes du Nord (DPPaquetObs dept 74, clé METEOFRANCE_API_KEY
# requise : secret CI, ou .env local `METEOFRANCE_API_KEY=<jwt>` — sans guillemets ni
# espace autour du =) → apps/snow/data/db_obs_alpes.parquet
python3 apps/snow/pipeline/fetch_observations.py

# Contrôle des identifiants stations contre le paquet API réel (AUCUNE écriture)
python3 apps/snow/pipeline/fetch_observations.py --list-stations
```

---

## Archivage hot/cold (rollover) — OBSOLÈTE

> Sans objet depuis que les données vivent dans le magasin externe, partitionné par
> mois : ces scripts n'agiraient que sur les copies gelées de git. Ne pas lancer
> d'écriture réelle. Détail : `CLAUDE.md`.

```sh
# Rapports seuls, sans aucune écriture dans les parquets du dépôt
python3 apps/snow/pipeline/rollover.py --dry-run
python3 tools/rollover_canicule.py
```

---

## Tests

```sh
# Suite complète (canicule + neige + core)
python3 -m pytest tests/ -q

# Chaque fichier est aussi exécutable seul, sans pytest
python3 tests/test_snow_pipeline.py
python3 tests/test_hot_cold.py

# Planificateur externe seul (Node, aucun réseau ; déjà inclus dans la suite)
node --test tools/scheduler/scheduler.test.mjs
```

---

## Non-régression (obligatoire pour tout refactor dashboard)

Deux harnais **en lecture seule** sur les données : calculs (canicule seul) et rendu
des pages (canicule, et neige avec l'argument `neige`). Protocole : `capture` **AVANT**
modification, puis `check` **APRÈS** → 100 % identique attendu (mêmes données, même
heure pleine ; références non versionnées).

```sh
# Calculs — capturer la référence avant modification
python3 tools/check_non_regression.py capture
# … puis vérifier après modification
python3 tools/check_non_regression.py check      # 'check' est le mode par défaut

# Rendu des pages (AppTest, sans navigateur) — même protocole
python3 tools/ui_snapshot.py capture
python3 tools/ui_snapshot.py check

# Idem pour le dashboard neige, si le chantier y touche
python3 tools/ui_snapshot.py capture neige
python3 tools/ui_snapshot.py check neige
```

---

## Export du projet

Trois profils. Artefacts dans `Export/` (**gitignoré** — jamais commité).

```sh
# Profil IA (défaut) — .txt curé : code + doc .md + manifeste (git, version, ~tokens, sommaire)
#   exclut tools/ et Forecast_legacy.py
python3 tools/export_project.py
python3 tools/export_project.py --ai

# Profil IA par application — app choisie + code/configuration/documentation communs utiles
python3 tools/export_project.py --canicule
python3 tools/export_project.py --snow       # alias français : --neige

# Profil outline — vue globale pour réfléchir avec un chat IA, sans corps de fonctions
python3 tools/export_project.py --outline
python3 tools/export_project.py --outline --canicule
python3 tools/export_project.py --outline --snow

# Profil sauvegarde — .zip complet et restaurable : tout le code (dont tools/ et docs/),
#   hors data/ et legacy/ ; rotation des 15 plus récents (BACKUP_KEEP)
python3 tools/export_project.py --backup
```

Le nom du `.txt`/`.zip` généré inclut le périmètre exporté (`full` par défaut, ou le tag
`canicule`, `snow`, `outline_*` ou `--only`), pour s'identifier sans avoir à l'ouvrir. Les
modes par application sont utilisables avec `--ai` (implicite) ou `--outline`, et ne se
combinent pas avec `--only`.
L'export neige reprend `SNOW_APP_VERSION` ; les autres profils reprennent `APP_VERSION`.

Le profil `--outline` conserve intégralement `CODEMAP.md` et `CONVENTIONS.md` ; toutes les
règles de `CLAUDE.md` restent présentes mais leurs longues justifications sont bornées. Pour
chaque module Python, il ne garde que le rôle du module, ses dépendances, les constantes et
l'API publiques, avec signatures et docstrings : les corps de fonctions et helpers privés
sont volontairement absents. Les workflows sont réduits à leurs jobs, étapes,
actions et cadences ; les autres documents à leurs titres et puces. C'est le profil adapté
pour discuter architecture, fonctionnalités, améliorations ou optimisations avec un chat qui
n'a pas besoin d'écrire lui-même le code.

### Export ciblé par domaine (`--only`)

Réduit le volume envoyé à l'IA quand la question ne porte que sur un domaine — `CLAUDE.md`
et `docs/` (CODEMAP, CONVENTIONS) restent toujours inclus en profil `--ai`. Cumulable
(répéter `--only` ou séparer par des virgules).

```sh
# Pipeline de collecte (racine)
python3 tools/export_project.py --only Forecast.py,Forecast_legacy.py,validate_cross_pipeline.py,run_dual.py,config.py

# Couche runtime / accès données (app/runtime.py, app/data/)
python3 tools/export_project.py --only apps/canicule/app/runtime.py,apps/canicule/app/data

# Couche stats (app/stats/)
python3 tools/export_project.py --only apps/canicule/app/stats

# Couche UI transverse (app/ui/)
python3 tools/export_project.py --only apps/canicule/app/ui

# Pages du dashboard (app/pages/) — ou une page précise
python3 tools/export_project.py --only apps/canicule/app/pages
python3 tools/export_project.py --only apps/canicule/app/pages/overview.py

# Domaine métier (app/domains/<nom>/) — ex. canicule
python3 tools/export_project.py --only apps/canicule/app/domains/heatwave

# Outils de non-régression / export (tools/) — hors périmètre du profil --ai par défaut
python3 tools/export_project.py --only tools

# Combiner plusieurs périmètres (ex. un domaine + la couche stats dont il dépend)
python3 tools/export_project.py --only apps/canicule/app/domains/heatwave,apps/canicule/app/stats

# App neige complète, ou code mutualisé core/
python3 tools/export_project.py --only apps/snow,snow_app.py
python3 tools/export_project.py --only core
```

### Vérifs rapides des artefacts

```sh
ls -1 Export/
head -30 "$(ls -t Export/*.txt | head -1)"        # manifeste + sommaire du dernier .txt
unzip -l "$(ls -t Export/*.zip | head -1)"          # contenu du dernier .zip
```

### Sauvegarde automatique (hook git, optionnel)

Zip à chaque commit via `.git/hooks/post-commit` (non versionné) :

```sh
#!/bin/sh
python3 tools/export_project.py --backup >/dev/null 2>&1 || true
```

> Le hook capture l'arbre **au moment du commit** ; le travail non commité n'est pas
> sauvegardé (utiliser `--backup` à la main pour figer un état en cours).

---

## Mesure des collectes (lecture seule, `gh` authentifié)

```sh
# Prévu, exécuté, créneaux servis, échecs et plus long intervalle sans succès, par flux
python3 tools/mesure_collectes.py --jours 7
# Fenêtre fixe (date de fin exclue, UTC), pour comparer avant et après
python3 tools/mesure_collectes.py --jours 7 --fin 2026-12-27
# Sortie JSON ; --sans-journaux saute le contrôle « miroir store échoué »
python3 tools/mesure_collectes.py --jours 7 --json
```

Déploiement et vérification du planificateur externe : `tools/scheduler/README.md`.

---

## Sauvegarde et restauration du magasin (`gh` authentifié)

```sh
# Copie complète et vérifiée sur ce PC (data/backups/magasin_<date>/, hors git)
python3 tools/sauvegarde_magasin.py --local
# Copie datée sur GitHub, comme le job quotidien
python3 tools/sauvegarde_magasin.py
# Copies disponibles
gh release view data-store-sauvegarde --json assets --jq '.assets[].name'
```

**Restaurer une partition disparue** (la collecte s'arrête sur « partition(s) perdue(s) ») :
retirer le préfixe de date, puis envoyer SANS `--clobber`. L'envoi échoue si la partition
existe encore.

```sh
gh release download data-store-sauvegarde --pattern '2026-12-27__database_paris_2026-12.parquet' --output database_paris_2026-12.parquet
gh release upload data-store database_paris_2026-12.parquet
```

---

## Utilitaires ponctuels

```sh
# One-off historique : rétro-remplissage du parquet depuis les xlsx (avant PIPELINE_LIVE_SINCE)
python3 tools/migrate.py
```
