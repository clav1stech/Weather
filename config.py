# -*- coding: utf-8 -*-
"""Point de configuration central — partagé par le pipeline (Forecast.py) et le
dashboard (meteo_app.py).

Toute donnée susceptible de changer ou d'être étendue se déclare ICI :
ajouter un modèle = une ligne dans MODELS, ajouter une variable = une ligne dans
VARIABLES. La logique de parsing / stockage / affichage n'a pas à être touchée.
"""

import os
import tempfile

# --------------------------------------------------------------------------- #
#  Localisation & API
# --------------------------------------------------------------------------- #
LATITUDE = 48.8534
LONGITUDE = 2.3488
TIMEZONE = "UTC"               # jamais "auto" : "auto" applique un unique offset
                                # local (Europe/Paris) à toute la fenêtre de 16 j,
                                # ce qui décale d'1 h les échéances après un
                                # changement d'heure (DST) tombant dans la fenêtre —
                                # bug confirmé empiriquement sur l'API. En UTC pur,
                                # aucune notion de DST : alignement toujours correct.
FORECAST_DAYS = 16             # horizon (résolution horaire native)
API_URL = "https://ensemble-api.open-meteo.com/v1/ensemble"
# Metadata API : renvoie last_run_initialisation_time exact par modèle,
# sans quota. Slug différent du paramètre `api` (cf. champ meta_slug de MODELS).
META_API_URL_TPL = "https://api.open-meteo.com/data/{slug}/static/meta.json"
HTTP_TIMEOUT = 60              # secondes
# Relances des collectes sur erreur transitoire : jamais 400/401/403, qu'un
# nouvel essai ne corrige pas.
HTTP_RETRY_STATUS = frozenset({429, 502, 503, 504})
HTTP_RETRY_WAITS_S = (5, 15, 45)   # la somme couvre un quota Open-Meteo à la minute
HTTP_RETRY_AFTER_MAX_S = 60        # au-delà, échec immédiat : le poll suivant reprendra
HTTP_RETRY_BUDGET_S = 180          # plus aucune relance passé ce délai cumulé
# Seuil d'audit : si metadata et heuristique divergent de plus de N heures,
# un avertissement est loggé (le pipeline n'est pas bloqué pour autant).
META_HEURISTIC_DIVERGENCE_WARN_H = 6

# Décalage entre l'heure synoptique d'un run (0/6/12/18Z) et le moment où il est
# publié/exploitable. Le workflow tourne à 04:15/10:15/16:15/22:15 UTC pour
# « chasser » chaque cycle ~4 h après son initialisation.
PUBLICATION_LAG_HOURS = 4

# --------------------------------------------------------------------------- #
#  Modèles d'ensemble
# --------------------------------------------------------------------------- #
# api       : identifiant Open-Meteo (paramètre `models`)
# label     : nom court affiché / stocké dans la colonne `model`
# main      : modèle « principal » attendu à chaque run (sert au contrôle de
#             divergence inter-modèles). Mettre False pour un modèle d'appoint.
# color     : couleur d'affichage (dashboard)
# cycles    : heures UTC où le modèle publie RÉELLEMENT un run (fait connu, propre
#             à chaque modèle — pas une heuristique). Ex. GEM ne tourne qu'à
#             0Z/12Z ; à 6Z/18Z son « run » n'existe pas.
# meta_slug : slug de la Metadata API (GET META_API_URL_TPL.format(slug=…)), qui
#             renvoie last_run_initialisation_time exact — peut différer du param
#             `api` (ex. ncep_gefs_seamless → ncep_gefs025). None = pas d'endpoint
#             connu ; le pipeline replie sur l'heuristique infer_run_date.
# meta_base_url : domaine de base pour la Metadata API si différent de
#             META_API_URL_TPL (ex. ensemble-api.open-meteo.com pour GEM/GEPS).
# desc      : description courte affichée dans le dashboard (page « Indicateur de
#             canicule » → expander explicatif).
# horizon_h (OPTIONNEL) : horizon nominal du cycle PRINCIPAL (0Z/12Z), en heures.
#          Sert UNIQUEMENT à désambiguïser l'étiquette de run à partir de la
#          dernière échéance publiée (cf. Forecast.infer_run_date) — ce n'est PAS
#          une table de troncature bloquante. L'inférence n'est retenue que si
#          elle tombe net sur un cycle ET reste à portée du cycle horloge ; sinon
#          (run partiel/tronqué, off-cycle 6Z/18Z plus court que son nominal)
#          repli sur la détection horloge. Un modèle SANS horizon_h (ex. GEM, dont
#          l'horizon réel n'est pas connu de façon fiable) utilise directement ce
#          repli — c'est le choix sûr quand on ignore si le modèle publie partiel.
#
# La distinction « échéances réellement renouvelées » vs « queue collée de l'ancien
# cycle » reste empirique au pipeline (cf. Forecast.mask_stale_tail) : horizon_h
# ne fige rien, il ne fait que lever l'ambiguïté 06Z-servi-comme-12Z.
MODELS = [
    {"api": "ecmwf_ifs025_ensemble",   "label": "ECMWF", "main": True,  "color": "#1F618D",
     "cycles": [0, 6, 12, 18], "expected_cycles": [0, 12], "horizon_h": 360, "meta_slug": "ecmwf_ifs025",
     "desc": "modèle *physique* du Centre européen (Reading, Royaume-Uni), référence "
             "mondiale de la prévision à moyenne échéance"},
    {"api": "ecmwf_aifs025_ensemble",  "label": "AIFS",  "main": True,  "color": "#1E8449",
     "cycles": [0, 6, 12, 18], "horizon_h": 360, "meta_slug": "ecmwf_aifs025_ensemble",
     "desc": "le modèle d'**intelligence artificielle** du même Centre européen, récent, "
             "très rapide et désormais très performant"},
    {"api": "ncep_gefs_seamless",      "label": "GEFS",  "main": True,  "color": "#B9770E",
     "cycles": [0, 6, 12, 18], "horizon_h": 384, "meta_slug": "ncep_gefs025",
     "desc": "l'ensemble américain de la **NOAA** (États-Unis)"},
    {"api": "gem_global_ensemble",     "label": "GEM",   "main": False, "color": "#16A085",
     "cycles": [0, 12], "meta_slug": "cmc_gem_geps",
     "meta_base_url": "https://ensemble-api.open-meteo.com/data/{slug}/static/meta.json",
     "desc": "l'ensemble canadien d'**Environnement Canada** (ECCC)"},
]

# --------------------------------------------------------------------------- #
#  Variables
# --------------------------------------------------------------------------- #
# api : nom Open-Meteo (paramètre `hourly`)
# col : nom de la colonne « valeur » dans la base plate
# Chaque variable = une colonne dans le schéma [run_date, model, member,
# valid_time, <col>…]. Le pipeline (fetch/parse/persist) est générique : une
# ligne ici suffit. Les lignes stockées AVANT l'ajout d'une variable restent
# valides (colonne absente du parquet historique → NaN, schéma rétro-compatible ;
# le pipeline et le dashboard tolèrent tous deux cette absence).
#
# z500 : géopotentiel à 500 hPa (contexte synoptique — dorsale/talweg), en
# mètres géopotentiels (~5 500-5 900 m). Le nom API exact est
# `geopotential_height_500hPa` (vérifié : `geopotential_500hPa` → HTTP 400) ;
# exposé par les 4 modèles avec le même pattern de clés membre que t850 et la
# même couverture temporelle. Variable de CONTEXTE uniquement : la détection
# canicule et toutes les sélections de runs restent pilotées par PRIMARY_VAR.
VARIABLES = [
    {"api": "temperature_850hPa", "col": "t850"},
    {"api": "geopotential_height_500hPa", "col": "z500"},
]

# Variable principale (KPI, panache, risque). Première de la liste par défaut.
PRIMARY_VAR = VARIABLES[0]["col"]

# --------------------------------------------------------------------------- #
#  Tx/Tn haute résolution (API Forecast standard, PAS l'API Ensemble)
# --------------------------------------------------------------------------- #
# Flux ANNEXE en lecture seule (cf. forecast_t2m_hd.py) : température 2 m
# max/min journalière à très haute résolution locale, affichée en appui dans le
# calendrier du risque de canicule. N'influence NI la détection canicule, NI la
# sélection des runs, NI les KPI — t850 (PRIMARY_VAR) reste l'unique pilote.
# api   : identifiant Open-Meteo (paramètre `models` de l'API Forecast). Les
#         « seamless » combinent les grilles du fournisseur (ex. AROME→ARPEGE) ;
#         il n'y a donc PAS de cycle unique identifiable — le flux est daté par
#         instant de collecte (fetched_at), pas par run synoptique.
# label : nom stocké dans la colonne `model` du parquet T2m.
# L'ORDRE de la liste est l'ordre de PRIORITÉ à l'affichage : pour chaque jour,
# le premier modèle disposant d'une valeur l'emporte, le suivant ne sert que de
# secours — jamais les deux à la fois pour un même jour.
T2M_API_URL = "https://api.open-meteo.com/v1/forecast"
T2M_MODELS = [
    {"api": "meteofrance_seamless", "label": "Météo-France"},
    {"api": "dwd_icon_seamless",    "label": "DWD ICON"},
]
# Horizon 7 jours : Météo-France (AROME/ARPEGE seamless) ne publie que J à J+3
# (null au-delà, constaté empiriquement) ; DWD ICON couvre les 7 jours. On
# collecte donc 7 j pour exploiter la valeur qu'ICON apporte au-delà de MF —
# sur J+4 à J+6, ICON est seul (MF prioritaire tant qu'il existe, cf. T2M_MODELS)
# et l'affichage le SIGNALE comme valeur indicative (source unique, pas de
# recoupement). Ce flux reste un appui d'affichage, jamais un critère de risque.
T2M_FORECAST_DAYS = 7

# --------------------------------------------------------------------------- #
#  Prévision Montsouris — vintages 15 min (API Forecast, flux annexe)
# --------------------------------------------------------------------------- #
# Flux ANNEXE de TRÈS COURT TERME (cf. fetch_montsouris_vintages.py) : température
# 2 m, humidité relative et précipitations au pas de 15 MINUTES sur les prochaines
# ~48 h (endpoint minutely_15), au point de Montsouris (station de référence).
# Troisième granularité temporelle du projet, à ne PAS fusionner avec les autres :
# ensemble T850 (horaire, 16 j, synoptique), Tx/Tn HD (journalier, 7 j), et ici
# l'infra-horaire 15 min court terme. Affichage/contexte uniquement — n'influence
# NI la détection canicule, NI la sélection des runs, NI les KPI (t850 reste
# l'unique pilote).
#
# VINTAGES : à la différence de l'ancien flux « instant » (upsert sur validtime,
# une seule valeur par échéance), on CONSERVE ici l'historique borné des
# révisions successives d'une même échéance — chaque poll fige un « vintage »
# (couple valid_time + fetched_at). Un futur graphique compare la courbe observée
# (obs 6 min) aux prévisions émises il y a 6/12/18/24 h pour visualiser la
# convergence à l'approche de l'échéance. Clé (valid_time, fetched_at),
# append-only ; une étape de compaction (VINTAGE_RETENTION_H) borne la table
# (cf. fetch_montsouris_vintages.compact).
#
# Point Montsouris (station de référence, cf. OBS_STATIONS) et non le point Paris
# générique LATITUDE/LONGITUDE : le graphique confronte ces prévisions aux
# observations de CETTE station.
VINTAGE_API_URL = "https://api.open-meteo.com/v1/forecast"
VINTAGE_MODEL = "meteofrance_seamless"
VINTAGE_LAT = 48.821667   # Montsouris (= entrée "Montsouris" de OBS_STATIONS)
VINTAGE_LON = 2.337833
# api : nom Open-Meteo (paramètre `minutely_15`) ; col : colonne parquet.
# Unités renvoyées directement exploitables (vérifié) : °C, %, mm — aucun
# recalcul au parsing, contrairement aux observations MF (Kelvin/Pa).
VINTAGE_VARIABLES = [
    {"api": "temperature_2m",      "col": "temperature"},
    {"api": "relative_humidity_2m", "col": "humidite"},
    {"api": "precipitation",       "col": "precip"},
]
# Rétention à deux régimes (compaction à chaque run). Fenêtre ± cette durée
# autour de l'instant du run : tous les vintages d'une échéance dedans sont
# conservés ; passé la fenêtre, une échéance ne garde QUE le vintage dont
# fetched_at est le plus proche du valid_time (dernière estimation avant
# réalisation). Borne la croissance de la table sans perdre la trace historique.
VINTAGE_RETENTION_H = 48
# Backfill via past_days : au TOUT PREMIER run (parquet absent), on amorce
# l'historique avec plusieurs jours d'un coup (source="bootstrap", approximation
# proche de l'observé — PAS un vrai vintage figé) ; aux runs suivants, un
# past_days modeste comble un éventuel trou de cron (source="live"). La fenêtre
# future ~48 h est de toute façon toujours renvoyée.
VINTAGE_BACKFILL_PAST_DAYS_INIT = 7   # premier run (base vide) : contexte utile
VINTAGE_BACKFILL_PAST_DAYS = 1        # runs suivants : rattrapage de trou de cron

# --------------------------------------------------------------------------- #
#  Observations temps réel Météo-France (API DPObs — flux annexe séparé)
# --------------------------------------------------------------------------- #
# Flux ANNEXE d'OBSERVATIONS de surface (cf. fetch_observations.py) : 4 stations
# parisiennes choisies pour leur contraste d'exposition à l'îlot de chaleur
# urbain (ICU). Affichage/contexte uniquement — n'influence NI la détection
# canicule, NI la sélection des runs, NI les KPI (t850 reste l'unique pilote).
#
# Authentification : header "apikey" (pas d'OAuth2), clé lue EXCLUSIVEMENT via
# la variable d'environnement METEOFRANCE_API_KEY (secret GitHub Actions en CI,
# .env gitignoré en local) — jamais en dur ici ni ailleurs dans le code.
#
# Endpoint « Paquet Observation » (contexte DPPaquetObs/v2 — la clé couvre v2,
# PAS v1 qui répond 403) : un seul GET /paquet/horaire?id-departement=…
# renvoie les observations horaires de TOUTES les stations du département sur
# une fenêtre glissante de plusieurs jours (~5 j constatés, ≥ 24 h garantis
# par la doc). Préféré au mono-station DPObs /station/horaire (une seule obs
# par appel) : amorçage/réamorçage de l'historique en un poll, et rattrapage
# automatique des heures manquées si le cron saute (panne CI, quota).
OBS_API_BASE = "https://public-api.meteofrance.fr/public/DPPaquetObs/v2"
OBS_DEPARTEMENT = "75"                    # département couvert par le paquet
OBS_API_KEY_ENV = "METEOFRANCE_API_KEY"   # nom de la variable d'env portant la clé

# id        : id_station DPObs (8 chiffres, vérifié via /liste-stations)
# nom       : nom court affiché
# reseau    : RADOME (instrumentation complète) ou ETENDU (température/pluie seules)
# reference : True = station de référence (Montsouris) — seule station dont
#             humidité/vent/pression sont affichés (les stations ETENDU ne
#             publient pas ces variables : absence STRUCTURELLE, pas un bug).
# icu       : exposition à l'îlot de chaleur — "urbain" (tissu dense, retient
#             la chaleur la nuit), "aere" (parc/bois, se refroidit bien) ou
#             "neutre" (exclue du calcul d'écart ICU : Montsouris, malgré son
#             profil de parc, reste en pratique proche des stations urbaines
#             la nuit — cf. écart observé empiriquement en juillet 2026 — donc
#             ni franchement urbaine ni franchement aérée pour cette mesure).
#             Champ EXPLICITE : ne pas le déduire du réseau (la coïncidence
#             ETENDU=urbain / RADOME=aéré est propre à CES 4 stations).
# profil    : exposition ICU en toutes lettres, affichée pour situer la station.
# color     : couleur d'affichage (comparaison inter-stations).
OBS_STATIONS = [
    {"id": "75114001", "nom": "Montsouris",   "lat": 48.821667, "lon": 2.337833,
     "alt": 75, "reseau": "RADOME", "reference": True,  "icu": "neutre",
     "color": "#1F618D",
     "profil": "parc du sud de Paris — station de référence historique"},
    {"id": "75110001", "nom": "Lariboisière", "lat": 48.882833, "lon": 2.352000,
     "alt": 55, "reseau": "ETENDU", "reference": False, "icu": "urbain",
     "color": "#C0392B",
     "profil": "nord de Paris, tissu urbain dense (ICU marqué)"},
    {"id": "75106001", "nom": "Luxembourg",   "lat": 48.844833, "lon": 2.338500,
     "alt": 50, "reseau": "ETENDU", "reference": False, "icu": "urbain",
     "color": "#B9770E",
     "profil": "rive gauche, proche Saint-Germain-des-Prés (urbain)"},
    {"id": "75116008", "nom": "Longchamp",    "lat": 48.854833, "lon": 2.233667,
     "alt": 27, "reseau": "RADOME", "reference": False, "icu": "aere",
     "color": "#1E8449",
     "profil": "bois de Boulogne, très végétalisé et aéré"},
]

# Variables collectées depuis /station/horaire — api = champ JSON DPObs,
# col = colonne parquet, conv = conversion appliquée AU PARSING (avant stockage,
# pour que le parquet soit directement comparable aux données Open-Meteo) :
#   "kelvin"    : K → °C (t/td/tx/tn sont renvoyés en Kelvin par l'API) ;
#   "pa_to_hpa" : Pa → hPa (pres/pmer) ;
#   None        : valeur stockée telle quelle (u en %, dd en °, ff en m/s,
#                 rr1 en mm, ray_glo01 en J/m²).
# Une variable absente/null (stations ETENDU : humidité, vent, pression) reste
# NaN — jamais de valeur inventée, jamais d'erreur.
OBS_VARIABLES = [
    {"api": "t",         "col": "t",         "conv": "kelvin"},
    {"api": "td",        "col": "td",        "conv": "kelvin"},
    {"api": "tx",        "col": "tx",        "conv": "kelvin"},
    {"api": "tn",        "col": "tn",        "conv": "kelvin"},
    {"api": "u",         "col": "humidite",  "conv": None},
    {"api": "dd",        "col": "vent_dir",  "conv": None},
    {"api": "ff",        "col": "vent_ff",   "conv": None},
    {"api": "rr1",       "col": "precip_1h", "conv": None},
    {"api": "pres",      "col": "pression",  "conv": "pa_to_hpa"},
    {"api": "pmer",      "col": "pression_mer", "conv": "pa_to_hpa"},
    {"api": "ray_glo01", "col": "rayonnement",  "conv": None},
]

# --------------------------------------------------------------------------- #
#  Observations INFRA-HORAIRES 6 min (DPPaquetObs — flux annexe séparé)
# --------------------------------------------------------------------------- #
# Flux ANNEXE de FRAÎCHEUR : même API, même clé, même déduplication
# (station_id, valid_time), mais endpoint /paquet/infrahoraire-6m — une mesure
# toutes les 6 min au lieu d'une par heure (cf. fetch_observations_6m.py →
# parquet séparé data/database_paris_observations_6m.parquet). SEUL usage :
# rafraîchir la dernière température (et les valeurs INSTANTANÉES : humidité,
# vent, pression) des cartes « temps réel » — le flux horaire reste l'unique
# source de la comparaison inter-stations et des Tx/Tn journaliers (grille
# horaire indispensable à JOUR_COMPLET_MIN_H). Affichage/contexte uniquement,
# n'influence NI la détection canicule, NI la sélection des runs, NI les KPI.
#
# ACCÈS : endpoint /paquet/infrahoraire-6m servi par le contexte v2 (OBS_API_BASE),
# mais interrogé PAR STATION (paramètre `id_station`, un appel par station) — le
# filtre `id-departement` du flux horaire y renvoie 400. Constaté en conditions
# réelles : chaque appel renvoie ~4,4 j de points 6 min (fenêtre bien plus large
# que les 24 h documentés → backfill initial naturel en un poll).
#
# STRUCTUREL : les 4 stations répondent au 6 min, mais l'INSTRUMENTATION diffère.
# RADOME (Montsouris, Longchamp) publie t/td/u/vent/rafales/rr_per (+ pression
# à Montsouris seule, Longchamp ne la publiant pas, comme en horaire) ; ETENDU
# (Lariboisière, Luxembourg) ne publie QUE t et rr_per — le reste est null par
# niveau d'instrumentation, jamais une panne → NaN, jamais une valeur inventée.
# Uniquement des grandeurs INSTANTANÉES converties AU PARSING comme l'horaire
# (jamais tx/tn ni rr1 horaire ; rr_per est le cumul 6 min de la période, pas
# rr1). Noms de champs DPPaquetObs 6 min propres à ce flux : rafales ddraf10/raf10
# (≠ ddraf/raf), précipitation rr_per (≠ rr1).
OBS_6M_ENDPOINT = "/paquet/infrahoraire-6m"
OBS_6M_VARIABLES = [
    {"api": "t",       "col": "t",            "conv": "kelvin"},
    {"api": "td",      "col": "td",           "conv": "kelvin"},
    {"api": "u",       "col": "humidite",     "conv": None},
    {"api": "dd",      "col": "vent_dir",     "conv": None},
    {"api": "ff",      "col": "vent_ff",      "conv": None},
    {"api": "ddraf10", "col": "raf_dir",      "conv": None},
    {"api": "raf10",   "col": "raf",          "conv": None},
    {"api": "rr_per",  "col": "precip_6m",    "conv": None},
    {"api": "pres",    "col": "pression",     "conv": "pa_to_hpa"},
    {"api": "pmer",    "col": "pression_mer", "conv": "pa_to_hpa"},
]

# --------------------------------------------------------------------------- #
#  Stockage
# --------------------------------------------------------------------------- #
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
DB_PATH = os.path.join(DATA_DIR, "database_paris.parquet")
# Parquet COLD de l'archivage hot/cold (docs/DESIGN_archivage_pipeline.md,
# mécanique core/pipeline/hot_cold.py) — NON ACTIVÉ tant que l'utilisateur n'a
# pas validé la bascule : le fichier n'existe pas encore, le dashboard le relit
# de façon transparente dès qu'il apparaîtra (app/data/db.py lit hot + archive).
# Le rollover se lance via tools/rollover_canicule.py (workflow_dispatch
# manuel uniquement, jamais un cron tant que non validé).
DB_ARCHIVE_PATH = os.path.join(DATA_DIR, "database_paris_archive.parquet")
# Jours de runs tenus en mémoire par le dashboard, comptés depuis le DERNIER run
# stocké ; un run plus ancien est lu à la demande (app/data/db.py).
DB_WINDOW_DAYS = 10
# Jours de runs de la page Convergence : au-delà de l'horizon de 16 j, un run ne
# porte plus aucune date à venir ; 1 j de marge garde le run précédent du plus ancien.
CONVERGENCE_WINDOW_DAYS = 17
# Runs antérieurs comparés au run de référence (barres de révision).
CONVERGENCE_N_PRECEDENTS = 5
HOT_RETENTION_DAYS = 35   # fenêtre HOT (design §3 : horizon 16 j + convergence + marge)
# Parquet SÉPARÉ pour le flux Tx/Tn HD : pas un ensemble (aucun `member`), le
# mélanger à DB_PATH casserait la sémantique de la base plate principale.
DB_T2M_PATH = os.path.join(DATA_DIR, "database_paris_t2m.parquet")
# Parquet SÉPARÉ pour les observations Météo-France (une ligne par
# (station, heure d'observation), append-only) — même principe d'isolement.
DB_OBS_PATH = os.path.join(DATA_DIR, "database_paris_observations.parquet")
# Parquet SÉPARÉ pour les observations infra-horaires 6 min (fraîcheur des
# cartes temps réel, les 4 stations d'OBS_STATIONS avec une instrumentation
# inégale) — jamais mélangé au flux horaire.
DB_OBS_6M_PATH = os.path.join(DATA_DIR, "database_paris_observations_6m.parquet")
# Parquet SÉPARÉ pour la prévision Montsouris vintages 15 min (une ligne par
# couple (échéance quart-horaire, instant de collecte), append-only) — flux
# distinct, jamais mélangé.
DB_VINTAGE_PATH = os.path.join(DATA_DIR, "database_paris_montsouris_vintages.parquet")

# --- Magasin de données externe (« sortie de git ») — docs/DESIGN_sortie_git.md.
# Constantes déclarées mais INACTIVES par défaut : le dashboard lit le parquet git
# tant que la variable d'environnement WEATHER_STORE n'est pas positionnée
# (comportement strictement inchangé). Backend swappable via l'adaptateur
# app/data/store.py (LocalDirStore pour tests/dev, GitHubReleaseStore en prod).
STORE_REPO = "clav1stech/Weather"    # owner/nom du dépôt portant le release
STORE_TAG = "data-store"             # release dédié aux assets de données (hors versions)
STORE_BACKUP_TAG = "data-store-sauvegarde"   # copies datées (tools/sauvegarde_magasin.py)
STORE_BACKUP_DAYS = 14               # au-delà, seule la dernière copie de chaque mois reste
STORE_PREFIX = "database_paris"      # préfixe des partitions du flux d'ensemble principal
# Cache local des partitions téléchargées, clé par etag : un mois clos (immuable)
# n'est téléchargé qu'une fois ; seul le mois courant se re-télécharge à chaque
# changement. Dossier temporaire (écrivable partout, y compris Streamlit Cloud).
STORE_CACHE_DIR = os.path.join(tempfile.gettempdir(), "weather_store_cache")
# Registre des flux canicule sortis de git : (chemin parquet, colonne temporelle
# de partition). Le préfixe d'asset se déduit du basename (database_paris_t2m…).
# Le principal partitionne par run_date (un run = une partition), les annexes
# append-only par leur instant de référence. Source unique pour l'amorçage
# (tools/seed_store.py) et la double écriture des pipelines.
STORE_FLUX = [
    (DB_PATH, "run_date"),
    (DB_T2M_PATH, "fetched_at"),
    (DB_OBS_PATH, "valid_time"),
    (DB_OBS_6M_PATH, "valid_time"),
    (DB_VINTAGE_PATH, "valid_time"),
]

# --------------------------------------------------------------------------- #
#  Déclenchement à distance du workflow (page « Lancer le pipeline » du cloud)
# --------------------------------------------------------------------------- #
# Le dashboard déployé ne collecte JAMAIS lui-même : il se contente de
# déclencher (workflow_dispatch) le job CI existant, qui reste l'unique
# écrivain des données — un sous-processus lancé sur Streamlit Cloud
# n'écrirait que sur un disque éphémère, sans aucun effet. Le lancement est
# protégé par mot de passe (PIPELINE_PASSWORD_SECRET ci-dessous).
# Dépôt visé — jamais en dur ailleurs que config.
GITHUB_DISPATCH_OWNER = "clav1stech"
GITHUB_DISPATCH_REPO = "Weather"
GITHUB_DISPATCH_WORKFLOW = "run_forecast.yml"
# Nom du secret st.secrets portant le PAT fine-grained (Actions: write only,
# scopé à ce seul dépôt) — jamais versionné, à configurer manuellement dans les
# secrets Streamlit Cloud, cf. CLAUDE.md.
GITHUB_DISPATCH_TOKEN_SECRET = "GITHUB_DISPATCH_TOKEN"
# Cooldown mini entre deux déclenchements publics, tous flux confondus —
# calé sur la limite secondaire (anti-abus) de l'API GitHub, pas sur la
# cadence d'un flux en particulier : cette limite tolère largement plus qu'un
# clic manuel occasionnel, 60 s suffit à écarter tout script d'appels en
# rafale par un public anonyme non authentifié.
GITHUB_DISPATCH_COOLDOWN_S = 60  # 1 min
# Fichier d'horodatage du dernier déclenchement, partagé par tous les visiteurs
# tant que le conteneur Streamlit Cloud vit (PAS st.session_state seul, trivial
# à contourner par un simple refresh) — mais ne survit pas à un redémarrage du
# conteneur (limite documentée, acceptable : pire cas = un cooldown remis à
# zéro, jamais un abus permanent). Hors data/ : jamais un parquet de données.
GITHUB_DISPATCH_STATE_PATH = os.path.join(BASE_DIR, ".runtime_state", "obs6m_dispatch_last.txt")

# Nom du secret st.secrets portant le mot de passe de la page « Lancer le
# pipeline ». La page elle-même est VISIBLE de tous (historique du contrôle
# croisé, état du stock legacy — lecture seule) ; seul le DÉCLENCHEMENT d'une
# collecte est protégé. Secret absent → aucun déclenchement possible (jamais
# de valeur par défaut, jamais de repli permissif : un mot de passe non
# configuré ferme la porte, il ne l'ouvre pas).
PIPELINE_PASSWORD_SECRET = "PIPELINE_PASSWORD"
# Cibles proposées au déclenchement distant : (libellé, input `target` du
# workflow, aide). Sous-ensemble VOLONTAIRE des targets du workflow — le
# scrape legacy et les rollovers n'ont rien à faire dans une page publique.
PIPELINE_DISPATCH_TARGETS = [
    ("Prévisions d'ensemble (Open-Meteo)", "api",
     "Interroge l'API Ensemble et met à jour la base principale."),
    ("Tx/Tn haute résolution", "t2m",
     "Flux annexe Météo-France/DWD ICON (7 jours)."),
    ("Observations Météo-France (horaires)", "obs",
     "Paquet horaire des 4 stations parisiennes."),
    ("Observations 6 min", "obs6m",
     "Flux infra-horaire des cartes temps réel."),
    ("Prévision Montsouris (vintages 15 min)", "vintages",
     "Flux annexe minutely_15 au point de Montsouris."),
]

# --------------------------------------------------------------------------- #
#  Snapshot EN DIRECT du bouton « Rafraîchir » (page Observations)
# --------------------------------------------------------------------------- #
# Le bouton interroge l'API Météo-France 6 min À LA DEMANDE et affiche le
# résultat une seule fois (aperçu de la session en cours) — il n'écrit JAMAIS
# dans data/database_paris_observations_6m.parquet (dashboard toujours en
# lecture seule) : la base réelle ne se réactualise qu'au prochain cycle du
# cron GitHub Actions habituel (10,25,40,55). Nécessite le secret st.secrets
# METEOFRANCE_API_KEY (même nom que OBS_API_KEY_ENV ci-dessus, mais lu depuis
# st.secrets côté dashboard — le pipeline, lui, le lit d'un .env/secret CI).
# Cooldown court : protège seulement l'API Météo-France d'un abus de clics
# d'un public anonyme, pas un système CI à préserver (pas de quota Actions ici).
OBS_LIVE_REFRESH_COOLDOWN_S = 60
OBS_LIVE_REFRESH_STATE_PATH = os.path.join(BASE_DIR, ".runtime_state", "obs6m_live_last.txt")

# Une série (model, member) entièrement NaN (modèle indisponible ce run) n'est
# pas stockée. Les modèles qui s'arrêtent tôt gardent en revanche leurs lignes
# NaN de queue jusqu'à 16 j (grille horaire uniforme).
DROP_EMPTY_SERIES = True

# Seuil de fraîcheur empirique (cf. Forecast.mask_stale_tail) : l'API Open-Meteo
# ne publie aucune métadonnée d'initialisation par modèle ni d'horizon nominal
# fiable par cycle. À CHAQUE échéance, on compare la moyenne des écarts absolus
# (sur tous les membres comparables) à la valeur déjà stockée pour ce modèle au
# run précédent. Écart moyen ≤ ce seuil → échéance jugée non renouvelée (copie de
# l'ancien cycle, NaN-ifiée) ; au-dessus → échéance fraîche, conservée. Seuil
# volontairement strict : des membres d'ensemble indépendants (perturbations
# aléatoires) ne tombent quasiment jamais sous ce seuil par coïncidence.
FRESHNESS_EPS = 0.05  # °C — écart moyen abs. minimal, PAR ÉCHÉANCE, pour la juger fraîche

# --- Inférence du run pilotée par la donnée (cf. Forecast.infer_run_date) ----- #
# L'identité du cycle vit dans la DERNIÈRE échéance publiée (init + horizon), pas
# dans la première (rebouchée par l'API depuis 00:00 local). On rétro-calcule
# init = dernière_échéance − horizon_h et on le cale sur la grille de cycles.
# Deux garde-fous, pour ne JAMAIS dégrader le comportement horloge actuel :
RUN_SNAP_TOLERANCE_H = 3   # init calé doit tomber à ≤ 3 h d'un cycle (sinon repli)
RUN_INFER_MAX_SHIFT_H = 9  # …et à ≤ 9 h du cycle horloge : l'inférence ne peut que
                           # corriger vers un cycle VOISIN (ex. 12Z→06Z), jamais
                           # téléporter. Au-delà (run tronqué, off-cycle court) → repli.

# --- Garde-fou de persistance : ne stocker un run frais que s'il est COMPLET -- #
# Un cycle fraîchement détecté (mask_stale_tail dit « a_du_neuf ») peut rester
# court pour deux raisons bien distinctes, et dans les deux cas on ne veut PAS
# le persister comme dernier run du modèle (il écraserait, dans l'usage — ex.
# Explorer un run, qui prend le run le plus récent par modèle sans revérifier sa
# portée —, un run PLEIN déjà en base par un run tronqué non comparable) :
#   1. Modèle qui tourne à horizon plein 4×/j (AIFS, GEFS) : un run court au
#      moment du poll est simplement ENCORE EN COURS DE CALCUL côté Open-Meteo ;
#      il finira par atteindre son horizon_h nominal → on retente au poll suivant.
#   2. Modèle dont certains cycles sont NATIVEMENT plus courts par construction
#      (ex. ECMWF ENS à 6Z/18Z ≈ 144 h, contre 360 h à 0Z/12Z — cf.
#      `expected_cycles` en commentaire de MODELS) : ce n'est pas un calcul en
#      cours, ce run ne dépassera JAMAIS ~150 h — il ne sera donc simplement
#      jamais persisté (cohérent avec la volonté de ne comparer les modèles
#      principaux qu'à horizon plein).
# Dans les deux cas le traitement est identique : on exige que la portée réelle
# du run frais (dernière échéance valide − run_date) atteigne un seuil minimal
# avant persistance ; sinon il est laissé de côté (comme un cycle inchangé :
# l'ancien run complet reste en base).
#   • modèle avec `horizon_h` connu (ECMWF/AIFS/GEFS) : seuil = horizon_h − tolérance ;
#   • modèle sans `horizon_h` (ex. GEM) : seuil fixe MIN_PERSIST_HORIZON_H.
PERSIST_HORIZON_TOLERANCE_H = 24
MIN_PERSIST_HORIZON_H = 360  # °h — ~15 jours, portée minimale pour être comparable

# La portée réelle se mesure sur la CHAÎNE CONTIGUË d'échéances valides depuis
# run_date : tout trou entre deux échéances valides successives (ou entre
# run_date et la première) supérieur à ce seuil termine la chaîne. Sans cela,
# une réponse creuse de l'API (quelques heures rebouchées en tête + un point
# parasite isolé en queue) simule une portée pleine : elle passerait le seuil de
# persistance ET, une fois en base, bloquerait le vrai run via la garde
# anti-régression (sa « portée » naïve dépassant celle du run sain). Le pas de
# temps natif le plus lâche observé est 6 h (AIFS en fin d'horizon) : 24 h laisse
# une marge large sans jamais enjamber un trou d'une journée.
PERSIST_MAX_GAP_H = 24

# --------------------------------------------------------------------------- #
#  Climatologie & seuils (à 850 hPa)
# --------------------------------------------------------------------------- #
# Normale climatique T850 JOURNALIÈRE réelle (365 valeurs, index 0 = 1er
# janvier, 29 février fusionné au 28 — cf. core.stats.climato.doy365) :
# moyenne des 4 échéances synoptiques/jour (00/06/12/18 UTC) sur 1991-2020,
# ERA5 (Copernicus CDS, reanalysis-era5-pressure-levels, interpolation
# bilinéaire au point exact 48,8534°N/2,3488°E), lissée par moyenne glissante
# circulaire de 21 jours pour absorber le bruit d'un échantillon de 30 ans.
# C'est la table utilisée par défaut (core.stats.climato.daily_table_normal,
# un simple indexage, calculée une fois pour toutes — jamais recalculée à
# l'affichage). CLIM_MEAN/AMPLITUDE/PEAK_DOY ci-dessous restent le modèle
# cosinus 1 harmonique fitté sur cette même table (RMSE 0,48 °C — l'écart
# vient de l'asymétrie réelle du cycle annuel, non capturée par 1 harmonique) :
# ils ne servent plus qu'à la normale AJUSTABLE (page Réglages avancés).
CLIM_T850_DAILY_NORMAL = [
    0.20, 0.12, 0.05, -0.03, -0.03, 0.01, -0.03, -0.06, -0.11, -0.20,
    -0.27, -0.28, -0.25, -0.25, -0.29, -0.33, -0.41, -0.49, -0.54, -0.56,
    -0.54, -0.52, -0.55, -0.63, -0.63, -0.65, -0.70, -0.73, -0.76, -0.78,
    -0.79, -0.81, -0.85, -0.92, -0.95, -0.92, -0.88, -0.88, -0.86, -0.89,
    -0.94, -1.03, -1.09, -1.11, -1.07, -1.04, -1.06, -1.11, -1.11, -1.08,
    -1.07, -1.03, -0.99, -1.02, -0.99, -0.95, -0.89, -0.82, -0.72, -0.61,
    -0.50, -0.40, -0.27, -0.12, 0.05, 0.20, 0.29, 0.36, 0.49, 0.57,
    0.66, 0.78, 0.86, 0.92, 1.01, 1.07, 1.11, 1.08, 1.09, 1.10,
    1.11, 1.17, 1.19, 1.16, 1.09, 1.03, 0.97, 0.92, 0.97, 1.01,
    1.06, 1.08, 1.05, 1.05, 1.10, 1.16, 1.25, 1.30, 1.34, 1.41,
    1.53, 1.65, 1.72, 1.85, 2.03, 2.18, 2.24, 2.32, 2.42, 2.50,
    2.57, 2.68, 2.80, 2.94, 3.07, 3.18, 3.34, 3.51, 3.67, 3.87,
    4.00, 4.03, 4.06, 4.09, 4.09, 4.13, 4.22, 4.33, 4.40, 4.51,
    4.63, 4.72, 4.81, 4.95, 5.12, 5.28, 5.41, 5.51, 5.57, 5.67,
    5.72, 5.81, 5.97, 6.09, 6.21, 6.35, 6.47, 6.59, 6.72, 6.86,
    6.98, 7.03, 7.11, 7.17, 7.24, 7.29, 7.31, 7.38, 7.48, 7.60,
    7.69, 7.80, 7.85, 7.86, 7.94, 8.04, 8.19, 8.31, 8.40, 8.50,
    8.61, 8.73, 8.86, 8.99, 9.13, 9.20, 9.22, 9.27, 9.28, 9.28,
    9.30, 9.32, 9.35, 9.41, 9.47, 9.52, 9.61, 9.63, 9.65, 9.71,
    9.77, 9.78, 9.77, 9.82, 9.88, 9.90, 9.97, 10.11, 10.20, 10.31,
    10.38, 10.42, 10.51, 10.60, 10.66, 10.71, 10.78, 10.82, 10.87, 10.89,
    10.87, 10.86, 10.88, 10.91, 10.86, 10.81, 10.79, 10.76, 10.71, 10.73,
    10.72, 10.70, 10.69, 10.67, 10.64, 10.61, 10.61, 10.57, 10.51, 10.39,
    10.27, 10.16, 10.06, 9.93, 9.80, 9.74, 9.70, 9.61, 9.53, 9.45,
    9.37, 9.32, 9.27, 9.21, 9.10, 8.99, 8.88, 8.75, 8.62, 8.49,
    8.42, 8.37, 8.35, 8.34, 8.35, 8.34, 8.28, 8.17, 8.09, 8.03,
    7.98, 7.91, 7.82, 7.73, 7.61, 7.52, 7.41, 7.34, 7.24, 7.11,
    7.05, 7.00, 6.97, 6.96, 6.88, 6.83, 6.76, 6.70, 6.67, 6.59,
    6.48, 6.35, 6.21, 6.07, 5.96, 5.92, 5.90, 5.88, 5.83, 5.81,
    5.81, 5.75, 5.68, 5.61, 5.51, 5.41, 5.31, 5.17, 5.04, 4.94,
    4.86, 4.74, 4.61, 4.47, 4.36, 4.23, 4.06, 3.88, 3.74, 3.62,
    3.44, 3.26, 3.07, 2.89, 2.70, 2.50, 2.34, 2.23, 2.14, 2.02,
    1.88, 1.78, 1.74, 1.69, 1.64, 1.57, 1.51, 1.45, 1.35, 1.20,
    1.12, 1.09, 1.04, 1.06, 1.07, 1.04, 1.01, 0.94, 0.83, 0.74,
    0.71, 0.71, 0.68, 0.61, 0.58, 0.62, 0.66, 0.67, 0.65, 0.63,
    0.65, 0.59, 0.56, 0.56, 0.53, 0.45, 0.36, 0.30, 0.29, 0.28,
    0.30, 0.30, 0.29, 0.25, 0.22,
]

# Normale climatique saisonnière AJUSTABLE, modélisée par un cosinus :
#   normale(jour) = MEAN + AMPLITUDE * cos(2π (doy - PEAK_DOY) / 365.25)
# Fit cosinus 1 harmonique sur CLIM_T850_DAILY_NORMAL ci-dessus (RMSE 0,48 °C).
# Sert de repli/override manuel (page Réglages avancés) — le calcul par
# défaut utilise la table journalière, plus précise (asymétrie réelle du
# cycle annuel non capturée par 1 seule harmonique).
CLIM_MEAN = 4.38         # °C — moyenne annuelle
CLIM_AMPLITUDE = 5.59    # °C — demi-amplitude saisonnière
CLIM_PEAK_DOY = 213.5    # jour de l'année du maximum (~1er août)

SEUIL_CHALEUR_850 = 14.0   # °C — ligne de repère « chaleur notable »
SEUIL_CANICULE_850 = 18.0  # °C — seuil de canicule exceptionnelle (pilote le risque)

# --------------------------------------------------------------------------- #
#  Climatologie Z500 (géopotentiel 500 hPa, mètres géopotentiels)
# --------------------------------------------------------------------------- #
# Même modèle cosinus que la T850 (normale = MEAN + AMPLITUDE·cos(…)), valeurs
# ESTIMÉES pour la région parisienne (~5 560 m en janvier, ~5 760 m fin juillet)
# — pas une normale officielle. Sert uniquement à calculer l'ANOMALIE de Z500
# (dorsale/talweg) pour le signal de contexte synoptique : la valeur brute en
# mètres ne veut rien dire seule, seul l'écart à la saison est interprétable.
CLIM_Z500_MEAN = 5660.0      # m — moyenne annuelle
CLIM_Z500_AMPLITUDE = 100.0  # m — demi-amplitude saisonnière
CLIM_Z500_PEAK_DOY = 203     # jour de l'année du maximum (~22 juillet)

# --------------------------------------------------------------------------- #
#  KPI de la Vue d'ensemble (cartes en tête de page)
# --------------------------------------------------------------------------- #
# Horizon de confiance : première échéance où le spread P90−P10 du super-ensemble
# dépasse ce seuil — au-delà, les scénarios divergent trop pour être exploités
# individuellement (le panache reste informatif, pas le scénario central seul).
KPI_SPREAD_CONF_MAX_C = 6.0
# Jour « à risque » = probabilité × sévérité, deux portes d'entrée :
#   • proba journalière (membres poolés du jour ≥ SEUIL_CANICULE_850) ≥ PROB_MIN ;
#   • OU dépassement attendu E[max(T − seuil, 0)] ≥ EXCESS_MIN — capte les queues
#     chaudes (proba modeste mais sévérité forte) qu'un seuil de proba seul rate.
KPI_RISK_PROB_MIN = 0.50       # probabilité journalière qualifiante
KPI_RISK_EXCESS_MIN_C = 1.0    # °C — dépassement attendu qualifiant
# Fenêtre (jours) de l'anomalie moyenne vs la normale climatique (cosinus).
KPI_ANOMALIE_FENETRE_J = 7
# Nb de cycles proposés par le sélecteur « Vu depuis » (versions antérieures).
KPI_MAX_VERSIONS = 12

# --------------------------------------------------------------------------- #
#  Contrôle croisé Open-Meteo vs legacy (Météociel) — cf. validate_cross_pipeline.py
# --------------------------------------------------------------------------- #
# Objectif du contrôle : détecter un BUG pipeline (offset constant, corruption,
# mauvais cycle), PAS la divergence-modèle légitime. À courte échéance un bug se
# traduit par un écart constant ; à longue échéance, deux ensembles distincts
# (versions de modèle, post-traitement, échantillon de membres, résolution
# horaire vs 6-horaire) divergent de 1-2 °C sans anomalie. La tolérance s'élargit
# donc avec l'échéance : tol(lead) = BASE + PER_DAY·jours, plafonnée à CAP.
CROSS_CHECK_TOLERANCE_BASE_C = 0.5     # °C — seuil à échéance ~0
CROSS_CHECK_TOLERANCE_PER_DAY_C = 0.2  # °C — élargissement par jour d'échéance
CROSS_CHECK_TOLERANCE_CAP_C = 3.0      # °C — plafond (au-delà = vraie anomalie)
# Comparaison de médianes : exiger un minimum de membres valides des DEUX côtés,
# sinon la médiane n'est pas représentative (ex. queue AIFS NaN-ifiée, 1-2 membres).
CROSS_CHECK_MIN_MEMBERS = 5
# Tolérance d'alignement run : si le run_date Météociel (xlsx) et le run_date
# Open-Meteo (parquet) diffèrent de plus de N heures, les deux sources ne
# représentent pas le même cycle — le modèle est ignoré dans ce contrôle.
CROSS_CHECK_RUN_ALIGN_TOL_H = 3
CROSS_CHECK_LOG_PATH = os.path.join(DATA_DIR, "cross_check_log.csv")
# Date de bascule « pipeline réel » (UTC). AVANT cette date, la base Open-Meteo a
# été rétro-remplie depuis les xlsx Météociel (migrate.py) : la comparer au legacy
# est circulaire (mêmes données) et GEM / les cycles 6Z-18Z n'existent pas encore.
# La page « Contrôle des runs » ne confronte donc OM ↔ legacy qu'à partir d'ici.
# (La détection d'absence de modèle, elle, se cale sur la 1re apparition réelle de
# CHAQUE modèle — pas besoin de dater GEM en dur.)
PIPELINE_LIVE_SINCE = "2026-06-30"
LEGACY_MODELS = {"ECMWF": "ECMWF", "AIFS": "AIFS", "GEFS": "GEFS"}  # label -> feuille xlsx
LEGACY_DET_NAMES = {"DET", "GFS"}  # nom de la colonne contrôle selon le modèle
LEGACY_FORECASTS_DIR = os.path.join(BASE_DIR, "legacy")

# Stratégie de comparaison par modèle :
#   • "median" : médiane des membres d'ensemble des deux côtés. Stratégie par
#                défaut pour TOUS les modèles, car la colonne « DET »/« GFS »
#                scrapée sur Météociel est en réalité le run déterministe HAUTE
#                RÉSOLUTION (HRES pour ECMWF, GFS-det pour GEFS), un produit
#                SÉPARÉ du membre de contrôle (member 0) de l'API ensemble.
#                Vérifié empiriquement : sur ECMWF à J+13, « DET » Météociel ≈
#                +4 °C vs sa propre médiane (bord chaud du HRES) tandis que le
#                member 0 Open-Meteo ≈ −6 °C vs sa médiane (bord froid de l'ENS
#                control) → la comparaison det-vs-det confronte deux produits aux
#                bords opposés du panache et fabrique ~7 °C d'écart artificiel. La
#                médiane-vs-médiane le ramène à 1-2 °C (les deux sources poolent
#                le même ensemble).
#   • "det"    : colonne DET/GFS legacy vs member 0 Open-Meteo — conservé pour
#                mémoire/usage explicite, mais NON recommandé (produits distincts,
#                cf. ci-dessus).
LEGACY_COMPARE_STRATEGY = {"ECMWF": "median", "AIFS": "median", "GEFS": "median"}

# --------------------------------------------------------------------------- #
#  Dérivés (ne pas éditer)
# --------------------------------------------------------------------------- #
MODEL_LABELS = [m["label"] for m in MODELS]
MAIN_LABELS = [m["label"] for m in MODELS if m["main"]]
# Cycles où chaque modèle est ATTENDU (absence = alerte). Distinct de `cycles`
# (cycles où il CAN publier) : ex. ECMWF tourne à 0/6/12/18Z mais n'est requis
# complet qu'à 0Z et 12Z ; une absence à 6Z/18Z n'est pas une anomalie.
EXPECTED_CYCLES_BY_LABEL = {m["label"]: m.get("expected_cycles", m["cycles"]) for m in MODELS}
LABEL_BY_API = {m["api"]: m["label"] for m in MODELS}
COLOR_BY_LABEL = {m["label"]: m["color"] for m in MODELS}
API_BY_LABEL = {m["label"]: m["api"] for m in MODELS}
VAR_COLS = [v["col"] for v in VARIABLES]
VAR_API_BY_COL = {v["col"]: v["api"] for v in VARIABLES}
SCHEMA = ["run_date", "model", "member", "valid_time"] + VAR_COLS
# Flux Tx/Tn HD — l'ordre de T2M_LABELS EST l'ordre de priorité d'affichage.
T2M_LABELS = [m["label"] for m in T2M_MODELS]
T2M_SCHEMA = ["fetched_at", "model", "target_date", "tx", "tn"]
# Flux observations Météo-France. valid_time = validity_time de l'API (heure de
# l'observation, UTC tz-naïf) — PAS reference_time, qui est l'heure de
# production du lot côté Météo-France (identique pour toutes les stations et
# renouvelée à chaque poll pour une même observation : en faire la clé
# dupliquerait chaque obs à chaque poll). Clé de déduplication :
# (station_id, valid_time).
OBS_STATION_IDS = [s["id"] for s in OBS_STATIONS]
OBS_NOM_BY_ID = {s["id"]: s["nom"] for s in OBS_STATIONS}
OBS_COLOR_BY_NOM = {s["nom"]: s["color"] for s in OBS_STATIONS}
OBS_STATION_BY_ID = {s["id"]: s for s in OBS_STATIONS}
OBS_VAR_COLS = [v["col"] for v in OBS_VARIABLES]
OBS_SCHEMA = ["valid_time", "station_id", "station_nom"] + OBS_VAR_COLS
OBS_6M_VAR_COLS = [v["col"] for v in OBS_6M_VARIABLES]
OBS_6M_SCHEMA = ["valid_time", "station_id", "station_nom"] + OBS_6M_VAR_COLS
# Flux prévision Montsouris vintages 15 min. Clé (valid_time, fetched_at),
# APPEND-ONLY : chaque poll fige un vintage supplémentaire d'une même échéance
# (prévision révisable), on conserve l'historique borné des révisions (compaction
# au-delà de VINTAGE_RETENTION_H). `source` distingue le comblement initial
# ("bootstrap", proche de l'observé) des vrais polls ("live").
VINTAGE_VAR_COLS = [v["col"] for v in VINTAGE_VARIABLES]
VINTAGE_SCHEMA = ["valid_time", "fetched_at"] + VINTAGE_VAR_COLS + ["source"]
