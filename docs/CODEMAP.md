# CODEMAP — carte du projet

> Pour un agent IA : lire ce fichier + `CLAUDE.md` (invariants) suffit à se
> repérer. Ne charger ensuite QUE les modules concernés par la tâche.

## Vue d'ensemble

Monorepo : le dashboard canicule (ci-dessous) + `core/` (code mutualisé) +
`apps/snow/` (app neige Megève complète, cf. « Autres emplacements »). Deux
sous-systèmes indépendants, reliés uniquement par `config.py` et le parquet :

```
┌── PIPELINE (racine, SENSIBLE — collecte des données) ──────────────────┐
│ Forecast.py            API Open-Meteo → data/database_paris.parquet    │
│ forecast_t2m_hd.py     API Forecast (Tx/Tn HD, flux annexe 7 j)        │
│                        → data/database_paris_t2m.parquet               │
│ fetch_observations.py  API Météo-France DPPaquetObs (paquet dép. 75,   │
│                        4 stations suivies, backfill/rattrapage auto,   │
│                        clé via env METEOFRANCE_API_KEY uniquement)     │
│                        → data/database_paris_observations.parquet      │
│ fetch_observations_6m.py  idem /paquet/infrahoraire-6m (fraîcheur 6 min, │
│                        4 stations, variables instantanées)             │
│                        → data/database_paris_observations_6m.parquet   │
│ fetch_montsouris_vintages.py  API Forecast minutely_15 @Montsouris     │
│                        (prévision 15 min ~48 h, meteofrance_seamless,   │
│                        vintages append-only (valid_time, fetched_at),   │
│                        compaction 48 h, backfill past_days)             │
│                        → data/database_paris_montsouris_vintages.parquet│
│ Forecast_legacy.py     scrape Météociel → legacy/*.xlsx (0Z/12Z)       │
│ validate_cross_pipeline.py   contrôle croisé OM ↔ legacy               │
│ run_dual.py            orchestrateur manuel (bouton dashboard)         │
│ .github/workflows/run_forecast.yml   cron 2h (API) ; legacy manuel       │
│                        + cron horaire (observations MF)                │
└─────────────────────────────────────────────────────────────────────────┘
                    │ écrit                         ▲ lit (lecture seule)
                    ▼                               │
        data/database_paris.parquet          legacy/*.xlsx
                    │ lit (lecture seule, sauf import ciblé encadré)
                    ▼
┌── DASHBOARD (package app/ dans apps/canicule/, refactorable librement) ─┐
│ meteo_app.py           point d'entrée Streamlit À LA RACINE (Streamlit  │
│                        Cloud, lanceurs et harnais UI y pointent) :      │
│                        set_page_config, feuille de style, navigation    │
│                        haute et panneau de contexte — RIEN d'autre      │
│                        + expose apps/canicule/ sur sys.path (`import    │
│                        app` inchangé partout)                           │
│ app/runtime.py         IS_LOCAL, LOCAL_TZ, VAR, user_tz                 │
│ app/data/              accès parquet + sélections de runs               │
│ app/stats/             ADAPTATEURS (lient config/VAR à core/stats)      │
│ app/ui/                thème (ré-export core/ui) + graphiques + composants │
│ app/domains/<nom>/     UN PHÉNOMÈNE MÉTIER = un sous-package            │
│ app/pages/             pages transverses                                │
└─────────────────────────────────────────────────────────────────────────┘
                                   │ importe (jamais l'inverse)
                                   ▼
┌── CORE (racine, mutualisé entre apps, CONFIG-AGNOSTIQUE) ───────────────┐
│ core/stats/            ensemble.py (stats paramétrées var/seuil/labels) │
│                        climato.py (formule cosinus)                     │
│ core/ui/               DESIGN SYSTEM partagé : tokens.py (palette       │
│                        sémantique clair/sombre, échelle de risque,      │
│                        mesures), design.py (feuille de style `wx-*`),   │
│                        components.py (en-tête, bandeau, carte KPI,      │
│                        badge, calendrier, grille, état vide, tableaux), │
│                        nav.py (navigation haute + panneau de contexte), │
│                        plotly_theme.py (templates + apply_layout),      │
│                        theme.py (clair/sombre), auth.py, pipeline.py    │
│ core/services/         cooldown.py, github_dispatch.py, openmeteo.py    │
│                        (client API générique : fetch_json, multi-points,│
│                        Metadata API, repli horloge), http_retry.py      │
│                        (relances bornées sur erreur transitoire)        │
│ core/io/atomic.py      écriture parquet atomique (pipelines d'apps —    │
│                        le pipeline canicule garde son inline)           │
│ core/pipeline/         ensemble_runs.py : persistance générique des     │
│                        runs d'ensemble (fraîcheur empirique, portée     │
│                        contiguë, anti-régression, fusion (run, modèle)) │
│                        — consommée par apps/snow/pipeline/              │
│ core/testing/          harnais de non-régression, PARAMÉTRÉS PAR APP    │
│                        (wrappers dans tools/) + apptest_nav.py          │
│                        (navigation AppTest, partagée avec tests/)       │
└─────────────────────────────────────────────────────────────────────────┘
```

**Règle de sécurité absolue** : le pipeline (racine) est la partie critique —
si la collecte casse à un instant T, les données de cet instant sont perdues à
jamais. On ne le modifie qu'avec une raison forte, jamais « au passage » d'un
refactor du dashboard. Le dashboard, lui, peut être réorganisé : les données
restent intactes.

**Autres emplacements** :
- `apps/canicule/app/` — emplacement physique du package `app` (voir schéma) ;
  `apps/snow/` — app neige Megève COMPLÈTE : pipeline de collecte
  (`pipeline/fetch_ensemble.py` flux Ensemble + Ensemble Mean →
  `data/db_megeve.parquet` ; `pipeline/fetch_hd.py` flux maille fine AROME
  HD/ICON-D2 → `data/db_megeve_hd.parquet` ; config dans `snow_config.py` —
  nom distinct du config.py racine, jamais de collision sys.path) + dashboard
  (`apps/snow/app/` : data/db.py — `members_db` 2 j en mémoire, `run_slice`,
  `membres_par_run`, `index_membres` pour les 10 j — + runsets.py + quality.py, domaine
  `domains/neige/` — logic/charts/page, weather_type, contrat (contrat par
  événement du bulletin : fenêtres, couverture, sources, états), bulletin
  (page d'accueil « Bulletin neige » : bandeau de la date active, grille
  7/15 j + tableau, évolution par édition et coupe par altitude en créneaux
  de 6 h — `creneaux_phase` ; lecture du seul contrat, plus la coupe maille
  fine déterministe `page.profil_maille_fine` partagée avec la Vue
  d'ensemble), revisions (évolution de la proba d'une date fixe,
  reconstruite par cycle depuis l'agrégat des membres) —, pages explore, convergence,
  contrôle des runs et lancement local, thème ré-exporté de core/). Point
  d'entrée `snow_app.py` à la racine ; le dashboard s'importe
  sous le namespace explicite `apps.snow.app`, distinct du package canicule
  top-level `app`, afin que les deux cohabitent dans un même processus.
  Parquets dans `apps/snow/data/`, jamais dans `data/` (réservé canicule/Paris). Job CI
  unique `fetch-snow` (run_forecast.yml, cron 2 h à :35, flux relançables
  isolément via workflow_dispatch snow-ensemble/snow-hd). S'y ajoutent :
  `pipeline/fetch_observations.py` (observations Météo-France Alpes du Nord,
  DPPaquetObs dept 74 → `data/db_obs_alpes.parquet`, mécanique générique
  `core/pipeline/observations.py`, domaine `domains/observations/`, job CI
  horaire `fetch-snow-obs` à :30) et `pipeline/rollover.py` (archivage
  hot/cold, mécanique `core/pipeline/hot_cold.py`) — OBSOLÈTE pour les deux
  apps depuis le magasin externe partitionné par mois, comme
  `tools/rollover_canicule.py` et le job manuel `rollover-canicule` : ne pas
  activer (cf. `CLAUDE.md`)). Versioning séparé :
  `SNOW_APP_VERSION` dans `snow_app.py`, changelog `apps/snow/docs/CHANGELOG.md`,
  tags `snow-vX.Y`.
- `apps/snow/site/` — pilote du site statique neige (pages Prévision, Observations, Modèles et Fiabilité) : `export_json.py`, `apercu.py`, `observations.py`, `modeles.py`, `fiabilite.py`
  (réutilise contrat, révisions, repondération et coupe du dashboard →
  `public/donnees/*.json`, un par page, non versionnés) et `public/` (HTML/CSS/JS natifs, `commun.js` et `graphes.js` partagés entre pages).
  Export et publication toutes les 2 h en saison : `.github/workflows/site_neige.yml`.
  Lancement, publication et retour arrière : `docs/PILOTE_SITE_STATIQUE.md`.
- `tools/` — utilitaires hors exploitation : harnais de non-régression
  (`check_non_regression.py`, `ui_snapshot.py` — wrappers fins de
  `core/testing/`, mêmes commandes qu'avant), `export_project.py` (snapshot
  texte du code pour analyse externe), `migrate.py` (one-off historique de
  rétro-remplissage xlsx → parquet, conservé comme référence — ne plus lancer,
  passer par l'import ciblé du dashboard), `mesure_collectes.py` (collectes
  prévues et exécutées par flux, lecture seule via `gh`), `sauvegarde_magasin.py`
  (copies datées du magasin, sur GitHub ou sur le PC), `scheduler/`
  (planificateur externe Cloudflare Workers : `planning.mjs` table et logique
  pure, `declencheur.mjs` appel de `workflow_dispatch`, `fraicheur.mjs` alerte
  sur l'âge des flux du magasin, `worker.mjs` entrée).
- `magasin_partitions.py` — remplacement sûr des partitions du magasin, importé par les
  5 pipelines racine ; copie identique dans `core/store/` pour la neige
  (`docs/DESIGN_remplacement_partitions.md`).
- `lancer_dashboard_PC.bat` / `lancer_dashboard_Mac.command` — lanceurs
  double-clic locaux (forcent `WEATHER_LOCAL=1`).
- `data/backups/` — copies datées du parquet créées avant tout import legacy
  (gitignoré : locales + OneDrive, jamais poussées sur GitHub).

## Carte des modules du dashboard

Le package `app` vit dans `apps/canicule/app/` mais s'importe toujours
`from app...` (chemin exposé par `meteo_app.py`, les harnais et `tests/`).
`app/stats/ensemble.py`, `app/stats/climato.py`, `app/services/github_dispatch.py`
sont des ADAPTATEURS : signatures historiques conservées, calculs délégués à
`core/` (qui reçoit var/seuil/labels/chemins en paramètres). `app/ui/theme.py`
et `app/services/cooldown.py` sont de purs ré-exports de `core/`.

| Module | Responsabilité | Fonctions clés |
|---|---|---|
| `meteo_app.py` | entrée : page config, feuille de style, navigation haute, panneau de contexte, `APP_VERSION` | `main` |
| `app/runtime.py` | contexte : local/cloud, fuseaux, variable principale | `IS_LOCAL`, `LOCAL_TZ`, `VAR`, `user_tz` |
| `app/data/db.py` | lecture parquet bornée : `load_db` = runs des `DB_WINDOW_DAYS` derniers jours, `runs_index` = une ligne par run×modèle sur TOUT l'historique, `run_slice` = un run de n'importe quel âge (lu à la demande hors fenêtre) ; conversion TZ | `load_db`, `runs_index`, `list_runs`, `run_slice`, `utc_cycle`, `run_label_text` |
| `app/data/runsets.py` | POLITIQUES de sélection de runs (3, volontairement distinctes) + backfill convergence | `latest_complete_run_sub`, `latest_run_sub`, `previous_runs_sub`, `completed_pooled_sub`, `trend_daily_medians`, `main_labels_expected_at`, `latest_refresh_status` |
| `app/data/presence.py` | diagnostic présence OM & legacy (lecture seule) | `openmeteo_presence`, `legacy_presence`, `_missing_by_run`, `legacy_signature` |
| `app/data/legacy_import.py` | import ciblé xlsx → parquet (seule ÉCRITURE, ultra-encadrée) | `legacy_import_candidates`, `import_legacy_run` |
| `app/data/t2m.py` | lecture du parquet Tx/Tn HD (flux annexe, dégradation silencieuse) | `t2m_signature`, `load_t2m`, `txtn_by_day` |
| `app/data/observations.py` | lecture du parquet observations MF (flux annexe, dégradation silencieuse) | `obs_signature`, `load_obs`, `latest_obs`, `obs_window`, `daily_txtn_obs` |
| `app/data/observations_6m.py` | lecture du parquet observations 6 min (fraîcheur cartes temps réel, les 4 stations) | `obs_6m_signature`, `load_obs_6m`, `latest_obs_6m` |
| `app/stats/ensemble.py` | stats génériques tolérantes NaN sur un pool de membres | `super_ensemble`, `model_data`, `model_medians`, `divergence`, `daily_aggregate`, `daily_risk`, `var_median` |
| `app/stats/tables.py` | tables d'export larges (onglet 🧾) | `enriched_super_table`, `model_table` |
| `app/stats/climato.py` | normale saisonnière cosinus (ajustable en session) | `clim_normal`, `clim_params`, `clim_z500_normal` |
| `app/ui/theme.py` | ré-export du thème partagé (couleurs, feuille de style) | `stylesheet`, `_plotly_template`, `_ink`, `_rgba`, `GLOBAL_CSS` (alias historique) |
| `app/ui/charts.py` | graphiques Plotly génériques | `fan_chart`, `spaghetti_chart`, `models_median_chart`, `divergence_chart`, `spread_chart`, `z500_median_chart` |
| `app/ui/components.py` | ADAPTATEUR de la carte KPI partagée (y lie la climato) + légende des runs | `_kpi_card`, `complete_runs_caption` |
| `app/domains/__init__.py` | REGISTRE des domaines (navigation) | `DOMAIN_PAGES` |
| `app/domains/heatwave/` | domaine canicule : `logic.py` (paliers/labels), `charts.py`, `page.py` | `page_grand_public`, `tendance_recente`, `signal_synoptique` |
| `app/domains/observations/` | domaine observations MF : ICU inter-stations, prévu vs observé | `page_observations`, `ecart_icu_series`, `comparaison_prevu_observe` |
| `app/pages/overview.py` | Vue d'ensemble (KPI config-driven `KPI_*`) | `page_overview` |
| `app/pages/explore.py` | Explorer un run (onglets + tables d'export) | `page_explore` |
| `app/pages/convergence.py` | Révisions & convergence run-à-run | `page_convergence` |
| `app/pages/diagnostic.py` | Contrôle de présence des modèles | `page_diagnostic` |
| `app/pages/pipeline.py` | Lancer le pipeline (local), import legacy, log croisé | `page_run` |

**Sens des dépendances** (jamais l'inverse) :
`core` ← `runtime` ← `data/db` ← `stats` ← `data/runsets` ← {`ui/charts`, `pages`, `domains`}.
`config.py` est importable partout dans `app/` — mais JAMAIS dans `core/`
(config-agnostique : les réglages arrivent en paramètres via les adaptateurs) ;
`pages`/`domains` n'importent jamais entre eux ; le pipeline racine n'importe
jamais `core/`.

## Design system (core/ui/) — commun aux deux apps

Une seule source de vérité visuelle, config-agnostique comme tout `core/` :
aucune couleur métier (modèle, station, altitude) n'y entre, elles restent
dans `config.py` / `snow_config.py` et arrivent en paramètres.

| Module | Rôle | Points d'entrée |
|---|---|---|
| `core/ui/tokens.py` | palette SÉMANTIQUE (deux jeux clair/sombre à clés identiques), échelle de risque `risk_0..3`, espacements, rayons, hauteurs de graphique | `tokens`, `risk_color`, `anomaly_color`, `SPACE`, `RADIUS`, `CHART_H` |
| `core/ui/design.py` | feuille de style générée depuis les jetons (variables `--wx-*`, classes `wx-*`) | `stylesheet` |
| `core/ui/components.py` | composants rendus à partir des seules classes `wx-*` | `page_header`, `status_banner`, `kpi_card`/`kpi_html`/`kpi_row`, `badge`, `risk_calendar` (jour `actif` marqué), `cell_grid` (matrice lignes × colonnes teintées), `empty_state`, `table_style` |
| `core/ui/nav.py` | registre sectionné de pages (barre du HAUT) + panneau de contexte de la sidebar | `build_navigation`, `context_panel`, `page_slug` |
| `core/ui/dates.py` | dates en français, indépendantes de la locale système (les formats `%{x\|…}` de Plotly restent numériques) | `date_fr` |
| `core/ui/plotly_theme.py` | templates `weather_light`/`weather_dark` + gabarit unique de mise en page des figures | `apply_layout`, `template_name` |

Règles :
- **Aucun style inline dans les pages.** Un composant pose une classe `wx-*` ;
  la seule exception est une variable CSS portant une DONNÉE (teinte d'un
  niveau, couleur d'un jour de calendrier), jamais une règle de mise en forme.
- **Aucune hauteur ni marge de figure au cas par cas** : `apply_layout` avec
  une clé du registre `CHART_H` (`strip`/`compact`/`standard`/`tall`) ; les
  hauteurs proportionnelles (une ligne par run) restent explicites, commentées.
- **Une couleur = un signal.** La teinte d'une case de calendrier ou d'un
  bandeau ne porte qu'un seul critère (probabilité T850 côté canicule, palier
  d'intensité côté neige) ; toute réserve passe par un glyphe ou l'infobulle.
- **Navigation** : `st.navigation(position="top")`, sections
  Suivi / Analyse / Données. Le contrat des pages ne change pas —
  `page_xxx(runs, sig)`, arguments figés par `functools.partial` sur chaque
  `st.Page` (qui n'accepte qu'un callable sans argument). La sidebar ne porte
  plus que l'état des données.
- Sous AppTest, une page construite à partir d'un callable ne s'atteint ni par
  `switch_page` ni par `query_params` : passer par
  `core/testing/apptest_nav.aller_a` (hash de l'`url_path`).

## Flux de données (dashboard)

1. `db_signature()` (mtime du parquet) sert de clé de cache : tout
   `@st.cache_data` prend `_sig` en 1er argument → un nouveau run invalide tout.
2. `load_db(sig)` charge les runs récents de la base plate (index complet : `runs_index`) et convertit UTC → heure de Paris
   (tz-naïf). Tout le dashboard travaille en heure de Paris ; `utc_cycle()`
   restitue le vrai cycle synoptique quand il faut raisonner en 0/6/12/18Z.
3. Une page choisit un POOL de runs via `app/data/runsets.py` (3 politiques,
   voir CLAUDE.md § Vues combinées), puis passe le pool aux stats
   (`super_ensemble`…), puis aux graphiques (`app/ui/charts.py` ou
   `app/domains/<x>/charts.py`).
4. Contrat d'une page : `page_xxx(runs, sig)` — `runs` = `list_runs(sig)`.

## Ajouter un domaine météo (ex. neige/ski) — checklist

1. **Config** : ajouter les paramètres physiques dans `config.py` (section
   dédiée, ex. `SEUIL_NEIGE_*`) et, si nouvelle variable, une ligne dans
   `VARIABLES` (le pipeline et le schéma parquet suivent tout seuls).
2. **Créer** `app/domains/<nom>/` avec :
   - `logic.py` — seuils d'interprétation, labels, calculs propres au domaine
     (réutiliser `app/stats/` au maximum : `daily_risk(sub, seuil)` est
     générique, seuls les seuils/labels sont du domaine) ;
   - `charts.py` — graphiques propres au domaine (thème via `app/ui/theme.py`) ;
   - `page.py` — `page_<nom>(runs, sig)`, qui choisit son pool de runs dans
     `app/data/runsets.py`.
3. **Enregistrer** la page dans `app/domains/__init__.py` (`DOMAIN_PAGES`,
   une entrée). C'est la SEULE modification hors du nouveau sous-package.
4. **Ne pas** modifier les domaines existants, `app/pages/`, ni le pipeline.
5. Vérifier la non-régression des pages existantes (voir ci-dessous) —
   le nouveau domaine, lui, s'ajoute au golden UI à la prochaine capture.

Ajouter un modèle ou une variable = une ligne dans `config.py`
(`MODELS`/`VARIABLES`) — aucune logique à toucher (invariant config-driven).

## Invariants & pièges

**La source de vérité des invariants est `CLAUDE.md`** (intégrité des données,
historique des runs, runs partiels/fraîcheur, vues combinées, NaN, cohérence
temporelle). Correspondance code :

| Invariant (CLAUDE.md) | Où il vit |
|---|---|
| Fusion (run_date, modèle), écriture atomique, anti-régression | `Forecast.py` (`persist`, `_drop_regressions`) |
| Fraîcheur empirique échéance par échéance | `Forecast.py` (`mask_stale_tail`, `FRESHNESS_EPS`) |
| Portée réelle CONTIGUË, persistance conditionnée | `Forecast.py` (`_contiguous_reach_h`, `filter_fresh_rows`) |
| Horizon plein empirique (vues combinées) | `app/data/runsets.py` (`latest_complete_run_sub`) |
| Backfill modèles principaux seulement, échéances à venir | `app/data/runsets.py` (`completed_pooled_sub`) |
| `cycles` ≠ `expected_cycles` (alerte vs capacité) | `config.py` + `app/data/runsets.py` (`main_labels_expected_at`) |
| Import legacy = absence avérée uniquement | `app/data/legacy_import.py` |
| Tables d'export volontairement larges | `app/stats/tables.py` |
| Clé API MF via env only, paquet départemental (backfill/rattrapage), dédup (station, validity_time), K→°C au parsing | `fetch_observations.py` |
| Fraîcheur 6 min (les 4 stations, instrumentation inégale), flux/parquet séparé, réutilise clé + `_convert` du flux horaire, freshest-par-champ à l'affichage | `fetch_observations_6m.py`, `app/data/observations_6m.py` |
| Prévision Montsouris 15 min : vintages append-only clé (valid_time, fetched_at), compaction 48 h à deux régimes, `source` bootstrap/live, backfill past_days adaptatif | `fetch_montsouris_vintages.py`, `app/data/vintages.py` |
| Obs : dégradation silencieuse, groupes ICU explicites, prévu-vs-observé jours complets | `app/data/observations.py`, `app/domains/observations/` |

## Non-régression — comment vérifier

Deux harnais en lecture seule, à exécuter depuis la racine (`.venv` du repo) —
le code vit dans `core/testing/`, les commandes passent par les wrappers
`tools/` inchangés :

```
python tools/check_non_regression.py capture   # AVANT une modification : fige la référence
python tools/check_non_regression.py check     # APRÈS : 35+ sorties de calcul identiques ?
python tools/ui_snapshot.py capture            # idem pour le RENDU des pages (AppTest)
python tools/ui_snapshot.py check
python tools/ui_snapshot.py capture neige     # même harnais sur le dashboard neige
python tools/ui_snapshot.py check neige
python tools/mesure_rss_dashboards.py neige    # RSS du process : 2 sessions, sélecteurs, Rafraîchir, nouveau run
```

`mesure_rss_dashboards.py` parcourt les premières options de chaque sélecteur et la
dernière (le run le plus ancien), au bulletin chaque lieu × horizon × date, puis
simule l'arrivée d'un run (etag changé, caches pleins). Il affiche le nombre de
lignes de la fenêtre : un pic ne se compare qu'à fenêtre équivalente. Il lit le MAGASIN dans les conditions d'en ligne
(`--git` pour les parquets gelés) et donne durée, mémoire de fin et pic par
étape. La cible Streamlit Cloud (pic < 800 Mio) se juge sous Linux ;
Windows/macOS donnent un ordre de grandeur. Depuis Windows : conteneur
`python:3.14-slim` (Podman), dépôt monté en LECTURE SEULE (`-v <repo>:/repo:ro`),
versions alignées sur le `.venv`. Le jeton passe par l'ENTRÉE STANDARD, jamais
par `-e` ni dans une image : il resterait en clair dans la configuration du
conteneur et dans toute image qui en serait tirée.
Si Podman refuse `--memory` (« memory.max »), le mode sans privilège n'a pas de
cgroup mémoire : ajouter `--connection podman-machine-default-root`.

```
gh auth token | podman run -i --memory 1g --memory-swap 1g -v <repo>:/repo:ro -w /repo <image> \
  sh -c 'read -r GITHUB_DISPATCH_TOKEN; export GITHUB_DISPATCH_TOKEN; exec python tools/mesure_rss_dashboards.py neige'
```

Les références (`tools/golden/*.json`) dépendent du contenu de la base au
moment de la capture : **capture et check doivent encadrer la modification
sans exécution du pipeline entre les deux** (sinon re-capturer). Elles ne sont
pas versionnées. Les KPI dépendant de l'heure courante, éviter de franchir une
heure pleine entre capture et check (sinon quelques diffs d'horodatage
légitimes à inspecter à la main).
