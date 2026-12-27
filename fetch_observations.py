# -*- coding: utf-8 -*-
"""Pipeline ANNEXE d'observations de surface — API Météo-France DPPaquetObs
→ parquet séparé data/database_paris_observations.parquet (config.DB_OBS_PATH).

Flux indépendant des autres pipelines (Forecast.py, forecast_t2m_hd.py) : il ne
touche à AUCUN autre fichier de données. Quatre stations parisiennes (cf.
config.OBS_STATIONS), choisies pour leur contraste d'exposition à l'îlot de
chaleur urbain — collectées via l'endpoint « Paquet Observation »
(/paquet/horaire, contexte DPPaquetObs/v2) : UN seul appel renvoie les
observations horaires de toutes les stations du département sur une fenêtre
glissante de plusieurs jours (~5 j constatés). Deux bénéfices sur le
mono-station /station/horaire (une observation par appel) : l'historique
s'amorce/se réamorce en un poll, et un cron manqué (panne CI, quota) est
rattrapé automatiquement au poll suivant — aucune heure n'est perdue tant que
l'interruption reste plus courte que la fenêtre du paquet. Les stations du
département hors config sont ignorées silencieusement.

Sécurité (règle absolue) : la clé API vit UNIQUEMENT dans la variable
d'environnement METEOFRANCE_API_KEY (secret GitHub Actions en CI, fichier .env
gitignoré en local — parsé ici sans dépendance externe). Jamais en dur, jamais
de valeur par défaut, jamais loguée — même partiellement — dans les
print/erreurs. Absente → échec explicite immédiat.

Particularités de l'API constatées en conditions réelles (2026-07) :
  • la réponse paquet est une LISTE PLATE d'observations — une entrée par
    (station, heure), mêmes champs que le mono-station /station/horaire,
    station identifiée par `geo_id_insee` ; aucun doublon (station,
    validity_time) constaté dans un même paquet ;
  • températures (t/td/tx/tn) en KELVIN, pressions (pres/pmer) en Pa —
    converties AU PARSING (°C, hPa) pour un parquet directement comparable aux
    données Open-Meteo (cf. config.OBS_VARIABLES, champ conv) ;
  • l'heure de l'observation est `validity_time` (UTC, suffixe Z) ;
    `reference_time` est l'heure de production du lot (renouvelée à chaque
    poll pour une même obs) — inutilisable comme clé. Déduplication :
    (station_id, valid_time), append-only — elle absorbe naturellement le
    recouvrement massif entre deux polls (la quasi-totalité des points du
    paquet sont déjà en base ; seuls les points réellement nouveaux, ou ceux
    qui comblent un trou après une panne, sont ajoutés) ;
  • les stations du réseau ETENDU (Lariboisière, Luxembourg) ne publient QUE
    t/tx/tn/rr1 — humidité, vent, pression restent null par construction
    (niveau d'instrumentation, pas un bug) → NaN, jamais une valeur inventée ;
    la pression n'existe qu'à Montsouris (Longchamp RADOME ne la publie pas).

Panne partielle = cas normal : une station absente ou raréfiée dans le paquet
est simplement moins alimentée à ce poll (les autres sont persistées, le
paquet suivant comblera rétroactivement) ; seule la panne TOTALE (l'appel
département échoue) interrompt la collecte de ce poll — sortie en erreur,
parquet intact. Écriture atomique (tmp + os.replace), jamais de perte
d'historique.
"""

import os
import sys
import time
import subprocess
import tempfile
import datetime as dt
from email.utils import parsedate_to_datetime

import requests
import pandas as pd

import config as C


# --------------------------------------------------------------------------- #
#  Clé API — env d'abord, .env local en repli ; jamais en dur, jamais loguée
# --------------------------------------------------------------------------- #
def _load_dotenv_key():
    """Renseigne os.environ depuis le fichier .env local (gitignoré) si la
    variable n'est pas déjà dans l'environnement — parsing minimal KEY=VALUE,
    sans dépendance externe (python-dotenv serait surdimensionné pour un champ).
    """
    if os.environ.get(C.OBS_API_KEY_ENV):
        return
    dotenv = os.path.join(C.BASE_DIR, ".env")
    if not os.path.exists(dotenv):
        return
    with open(dotenv, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line.startswith(f"{C.OBS_API_KEY_ENV}=") and not line.startswith("#"):
                os.environ[C.OBS_API_KEY_ENV] = line.split("=", 1)[1].strip()
                return


def api_key():
    """Clé API, ou échec EXPLICITE si absente — jamais de repli silencieux qui
    laisserait le cron « réussir » sans rien collecter. Le message n'expose
    jamais la valeur de la clé."""
    _load_dotenv_key()
    key = os.environ.get(C.OBS_API_KEY_ENV, "").strip()
    if not key:
        raise SystemExit(
            f"❌ Variable d'environnement {C.OBS_API_KEY_ENV} absente ou vide. "
            "En CI : secret GitHub Actions ; en local : fichier .env à la racine "
            "(gitignoré) avec la ligne METEOFRANCE_API_KEY=<clé>."
        )
    return key


# --------------------------------------------------------------------------- #
#  Relances HTTP — bloc INLINE identique dans les pipelines racine
# --------------------------------------------------------------------------- #
def _retry_after_s(resp):
    """Délai demandé par le serveur (secondes ou date HTTP), 0 si absent."""
    brut = resp.headers.get("Retry-After", "").strip()
    if brut.isdigit():
        return float(brut)
    try:
        cible = parsedate_to_datetime(brut)
        return max((cible - dt.datetime.now(dt.timezone.utc)).total_seconds(), 0.0)
    except (TypeError, ValueError, IndexError):
        return 0.0


def _get_with_retry(url, *, debut=None, **kwargs):
    """GET relancé sur erreur TRANSITOIRE seulement (config.HTTP_RETRY_*), sinon
    dernière réponse ou exception rendue telle quelle : l'échec reste explicite."""
    debut = time.monotonic() if debut is None else debut
    for attente in (*C.HTTP_RETRY_WAITS_S, None):
        resp = erreur = None
        try:
            resp = requests.get(url, **kwargs)
            if resp.status_code not in C.HTTP_RETRY_STATUS:
                return resp
            motif = f"HTTP {resp.status_code}"
        except (requests.exceptions.Timeout, requests.exceptions.ConnectionError,
                requests.exceptions.ChunkedEncodingError) as exc:
            erreur, motif = exc, type(exc).__name__
        demande = _retry_after_s(resp) if resp is not None else 0.0
        pause = max(attente or 0.0, demande)
        # Budget total : un job tué par son délai max pourrait l'être en plein envoi.
        if (attente is None or demande > C.HTTP_RETRY_AFTER_MAX_S
                or time.monotonic() - debut + pause > C.HTTP_RETRY_BUDGET_S):
            break
        # Motif seul : ni URL ni en-têtes, la clé API ne doit jamais être journalisée.
        print(f"   🔁 {motif} — nouvel essai dans {pause:.0f} s")
        time.sleep(pause)
    if erreur is not None:
        raise erreur
    return resp


# --------------------------------------------------------------------------- #
#  Requête API — un seul appel paquet pour tout le département
# --------------------------------------------------------------------------- #
def fetch_paquet(key):
    """Observations horaires de TOUTES les stations du département (liste
    plate d'entrées (station, heure) sur la fenêtre glissante du paquet,
    ~5 j constatés). Le paquet département est préféré au mono-station
    /station/horaire pour deux raisons : l'historique s'amorce en un poll
    (backfill naturel) et un cron manqué est rattrapé automatiquement au poll
    suivant (les heures intermédiaires sont toutes dans le paquet, rien n'est
    perdu). L'échec de CET appel est une panne totale : SystemExit propre,
    parquet intact — les messages d'erreur n'incluent jamais la clé (le
    header n'est pas répercuté dans les exceptions requests)."""
    url = f"{C.OBS_API_BASE}/paquet/horaire"
    try:
        resp = _get_with_retry(url, headers={"apikey": key},
                               params={"id-departement": C.OBS_DEPARTEMENT,
                                       "format": "json"},
                               timeout=C.HTTP_TIMEOUT)
        resp.raise_for_status()
        payload = resp.json()
    except requests.exceptions.Timeout:
        raise SystemExit(f"❌ Timeout DPPaquetObs après {C.HTTP_TIMEOUT} s — "
                         "API lente ou injoignable, relancer plus tard.")
    except requests.exceptions.HTTPError as exc:
        raise SystemExit(f"❌ Erreur HTTP DPPaquetObs {exc.response.status_code} — "
                         "clé/abonnement invalide (403), quota atteint (429) ou "
                         "panne API. Parquet laissé intact.")
    except (requests.exceptions.RequestException, ValueError) as exc:
        raise SystemExit(f"❌ Erreur réseau/JSON DPPaquetObs : {type(exc).__name__}. "
                         "Parquet laissé intact.")
    if not isinstance(payload, list):
        raise SystemExit("❌ Réponse DPPaquetObs inattendue (liste attendue). "
                         "Parquet laissé intact.")
    return payload


# --------------------------------------------------------------------------- #
#  Normalisation JSON → lignes plates (conversions faites ICI, avant stockage)
# --------------------------------------------------------------------------- #
def _convert(value, conv):
    """Applique la conversion d'unité déclarée en config (K→°C, Pa→hPa) ;
    None/valeur non numérique → NaN (absence structurelle sur les stations
    ETENDU : jamais une valeur inventée, jamais une erreur)."""
    v = pd.to_numeric(pd.Series([value]), errors="coerce").iloc[0]
    if pd.isna(v):
        return float("nan")
    if conv == "kelvin":
        return float(v) - 273.15
    if conv == "pa_to_hpa":
        return float(v) / 100.0
    return float(v)


def parse_observations(payload):
    """Liste plate DPPaquetObs → DataFrame plat OBS_SCHEMA.

    Filtre sur les 4 stations de config.OBS_STATIONS (`geo_id_insee`) — les
    autres stations du département sont ignorées silencieusement — puis parse
    TOUTES les heures de la fenêtre du paquet, pas seulement la plus récente
    (c'est ce qui donne le backfill et le rattrapage de cron manqué). Une
    entrée sans validity_time exploitable ou sans la moindre valeur valide est
    écartée sans bruit (le paquet en contient des centaines, l'entrée voisine
    dit déjà tout). Timestamps stockés en UTC tz-naïf (l'API renvoie un
    suffixe Z), conversion vers l'heure de Paris à l'affichage seulement."""
    station_by_id = C.OBS_STATION_BY_ID
    rows = []
    for obs in payload:
        station = station_by_id.get(str(obs.get("geo_id_insee", "")))
        if station is None:
            continue
        valid_time = pd.to_datetime(obs.get("validity_time"), errors="coerce", utc=True)
        if pd.isna(valid_time):
            continue
        row = {"valid_time": valid_time.tz_localize(None),
               "station_id": station["id"], "station_nom": station["nom"]}
        for var in C.OBS_VARIABLES:
            row[var["col"]] = _convert(obs.get(var["api"]), var["conv"])
        if all(pd.isna(row[c]) for c in C.OBS_VAR_COLS):
            continue
        rows.append(row)
    if not rows:
        return pd.DataFrame(columns=C.OBS_SCHEMA)
    # Un même paquet n'a jamais montré de doublon (station, heure), mais la clé
    # d'unicité du parquet ne doit pas dépendre de cette bonne conduite : on
    # dédoublonne défensivement (première entrée conservée).
    return (pd.DataFrame(rows)[C.OBS_SCHEMA]
              .drop_duplicates(subset=["station_id", "valid_time"], keep="first")
              .reset_index(drop=True))


# --------------------------------------------------------------------------- #
#  Persistance — append-only, dédup (station_id, valid_time), écriture atomique
# --------------------------------------------------------------------------- #
def load_existing():
    """Base observations existante, réalignée sur le schéma courant (colonne
    ajoutée après coup → NaN) — même principe que les autres pipelines.

    Source de vérité : le magasin externe dès que WEATHER_STORE_SOURCE est
    positionné (le parquet du disque n'est alors qu'une copie potentiellement
    gelée), sinon le disque comme avant. Le branchement vit ICI et non dans
    main() pour couvrir aussi le rechargement interne de persist()."""
    if _store_source_active():
        return load_existing_from_store(C.DB_OBS_PATH, C.OBS_SCHEMA)
    if os.path.exists(C.DB_OBS_PATH):
        df = pd.read_parquet(C.DB_OBS_PATH)
        for col in C.OBS_SCHEMA:
            if col not in df.columns:
                df[col] = pd.NA
        return df[C.OBS_SCHEMA]
    return pd.DataFrame(columns=C.OBS_SCHEMA)


def persist(fresh, existing=None):
    """Append des seules observations nouvelles — un couple (station_id,
    valid_time) déjà stocké n'est JAMAIS remplacé ni modifié (une observation
    est un fait acquis, pas une prévision révisable) — puis écriture atomique
    (tmp + os.replace). Retourne (base combinée, nb de lignes ajoutées)."""
    if existing is None:
        existing = load_existing()
    if not existing.empty:
        known = pd.MultiIndex.from_frame(existing[["station_id", "valid_time"]])
        fresh_idx = pd.MultiIndex.from_frame(fresh[["station_id", "valid_time"]])
        fresh = fresh[~fresh_idx.isin(known)].reset_index(drop=True)
    if fresh.empty:
        return existing, 0

    combined = pd.concat([existing, fresh], ignore_index=True) \
                 .sort_values(["valid_time", "station_id"]).reset_index(drop=True)

    os.makedirs(C.DATA_DIR, exist_ok=True)
    tmp = C.DB_OBS_PATH + ".tmp"
    combined.to_parquet(tmp, index=False)
    os.replace(tmp, C.DB_OBS_PATH)
    return combined, len(fresh)


# --------------------------------------------------------------------------- #
#  Miroir vers le magasin externe — double écriture (« sortie de git »)
# --------------------------------------------------------------------------- #
# Bloc INLINE identique dans chaque pipeline racine (n'importe jamais core/ ni
# app/, cf. CLAUDE.md — duplication du motif assumée). Échec PROPAGÉ si
# WEATHER_STORE_SOURCE est actif (magasin seule copie), sinon journalisé. Activé par WEATHER_STORE_WRITE (CI
# post-merge) ; absent → pipeline strictement inchangé.

def _gh(args):
    """`gh <args> --repo STORE_REPO`, stdout capturé, lève sur échec."""
    return subprocess.run(["gh", *args, "--repo", C.STORE_REPO],
                          check=True, text=True, capture_output=True).stdout


def _ensure_store_release():
    """Crée le release porteur des partitions s'il manque (idempotent)."""
    try:
        _gh(["release", "view", C.STORE_TAG, "--json", "tagName"])
    except subprocess.CalledProcessError:
        _gh(["release", "create", C.STORE_TAG,
             "--title", "Données — partitions parquet (hors git)",
             "--notes", "Magasin de données du pipeline météo (cf. "
                        "docs/DESIGN_sortie_git.md). Ne pas supprimer.",
             "--latest=false"])


def _same_rows(a, b):
    """True si a et b portent exactement les mêmes lignes (ordre indifférent)."""
    if sorted(a.columns) != sorted(b.columns):
        return False
    cols = sorted(a.columns)
    return (a[cols].sort_values(cols, na_position="last").reset_index(drop=True)
            .equals(b[cols].sort_values(cols, na_position="last").reset_index(drop=True)))


def mirror_to_store(existing, combined, db_path, time_col):
    """Uploade vers data-store les partitions mensuelles dont l'ensemble de
    lignes a CHANGÉ entre existing et combined (append, et compaction pour les
    vintages), chacune re-vérifiée. Un échec n'est bloquant que si le magasin
    est la source de vérité. Signature identique à tous les pipelines racine."""
    try:
        changed = pd.concat([existing, combined]).drop_duplicates(keep=False)
        if changed.empty:
            return
        months = sorted(pd.to_datetime(changed[time_col]).dt.strftime("%Y-%m").unique())
        prefix = os.path.splitext(os.path.basename(db_path))[0]
        c_month = pd.to_datetime(combined[time_col]).dt.strftime("%Y-%m").to_numpy()
        _ensure_store_release()
        with tempfile.TemporaryDirectory() as tmp:
            for m in months:
                sub = combined[c_month == m]
                if sub.empty:
                    continue
                name = f"{prefix}_{m}.parquet"
                path = os.path.join(tmp, name)
                sub.to_parquet(path, index=False)
                _gh(["release", "upload", C.STORE_TAG, path, "--clobber"])
                back = os.path.join(tmp, "back_" + name)
                _gh(["release", "download", C.STORE_TAG, "--pattern", name,
                     "--output", back, "--clobber"])
                if not _same_rows(pd.read_parquet(back), sub):
                    raise RuntimeError(f"partition {name} divergente après upload")
                print(f"   🪞 miroir store : {name} ({len(sub):,} lignes) vérifié")
    except Exception as exc:  # noqa: BLE001
        # Magasin source de vérité : un succès masquerait une collecte perdue.
        if _store_source_active():
            raise RuntimeError(f"miroir store échoué, collecte non enregistrée : {exc}") from exc
        print(f"   ⚠️  miroir store échoué (git intact, source de vérité) : {exc}")


# --------------------------------------------------------------------------- #
#  Lecture de l'EXISTANT depuis le magasin (bascule « magasin source de vérité »)
# --------------------------------------------------------------------------- #
# Étape préalable au débranchement des commits de parquet : dès que la CI cesse
# de committer, le fichier du clone est une copie GELÉE — repartir de lui
# tronquerait l'historique à chaque run, et la fusion réécrirait ensuite le
# magasin à partir de cette base amputée. L'existant doit donc venir du magasin.
#
# Activé par WEATHER_STORE_SOURCE, indépendant de WEATHER_STORE_WRITE : le
# miroir (écriture) et la source de l'existant (lecture) se basculent
# séparément, ce qui permet de valider la lecture en CI réelle alors que git
# reste committé et source de vérité.
#
# Cette lecture est BLOQUANTE : un magasin injoignable
# doit faire échouer le run, jamais se rabattre sur le parquet du disque (cf.
# apps/snow/pipeline/store_mirror.load_existing, même règle). Bloc INLINE
# identique dans chaque pipeline racine (n'importe jamais core/ ni app/).

def _store_source_active():
    """True si l'existant doit être lu dans le magasin plutôt que sur le disque."""
    return os.environ.get("WEATHER_STORE_SOURCE", "").strip().lower() \
        not in ("", "0", "false")


def _store_partition_names(prefix):
    """Assets du flux `prefix`, triés par mois. Filtrage par préfixe
    STRICTEMENT ÉGAL (parse du nom) et jamais un startswith : `database_paris`
    attraperait sinon `database_paris_t2m` et mélangerait deux flux."""
    sortie = _gh(["release", "view", C.STORE_TAG, "--json", "assets",
                  "--jq", ".assets[].name"])
    noms = []
    for nom in sortie.split():
        if not nom.endswith(".parquet"):
            continue
        prefixe, _, mois = nom[:-len(".parquet")].rpartition("_")
        if prefixe != prefix or len(mois) != 7 or mois[4] != "-":
            continue
        if mois[:4].isdigit() and mois[5:].isdigit():
            noms.append(nom)
    return sorted(noms)


def load_existing_from_store(db_path, schema):
    """Base existante reconstituée depuis les partitions mensuelles du magasin,
    réalignée sur `schema` (colonne ajoutée après coup → NaN, comme la lecture
    disque). Toute erreur (magasin injoignable, asset illisible) se propage.

    Un magasin SANS aucune partition pour ce flux lève également : l'amorçage
    est le rôle explicite de tools/seed_store.py, jamais l'effet de bord d'un
    poll. Sans cette garde, un listing vide ferait repartir la collecte d'une
    base nulle, puis réécrirait la partition du mois courant avec le seul lot
    frais — l'historique du magasin y serait perdu."""
    prefix = os.path.splitext(os.path.basename(db_path))[0]
    noms = _store_partition_names(prefix)
    if not noms:
        raise RuntimeError(
            f"magasin sans partition pour {prefix} — amorçage attendu via "
            f"tools/seed_store.py, jamais par une collecte")
    frames = []
    with tempfile.TemporaryDirectory() as tmp:
        for nom in noms:
            dest = os.path.join(tmp, nom)
            _gh(["release", "download", C.STORE_TAG, "--pattern", nom,
                 "--output", dest, "--clobber"])
            frames.append(pd.read_parquet(dest))
    df = pd.concat(frames, ignore_index=True)
    for col in schema:
        if col not in df.columns:
            df[col] = pd.NA
    print(f"   📦 existant lu du magasin : {len(df):,} lignes "
          f"({len(noms)} partition(s))")
    return df[schema]



# --------------------------------------------------------------------------- #
#  Entrée
# --------------------------------------------------------------------------- #
def main():
    key = api_key()
    print(f"⏳ Requête Météo-France DPPaquetObs (paquet horaire, département "
          f"{C.OBS_DEPARTEMENT})…")
    payload = fetch_paquet(key)

    fresh = parse_observations(payload)
    if fresh.empty:
        print("ℹ️  Aucune observation exploitable pour les stations suivies — "
              "base laissée telle quelle.")
        return
    absentes = [s["nom"] for s in C.OBS_STATIONS
                if s["nom"] not in set(fresh["station_nom"])]
    if absentes:
        print(f"   ⚠️  Station(s) absente(s) du paquet à ce poll (les autres sont "
              f"persistées, le paquet suivant comblera) : {', '.join(absentes)}")

    existing = load_existing()
    combined, n_new = persist(fresh, existing)
    if n_new == 0:
        print("ℹ️  Toutes les observations du paquet déjà en base — rien à écrire.")
        return
    # Détail par station des points réellement AJOUTÉS (pas ceux du paquet, déjà
    # connus pour la plupart) : dans les logs CI, un nombre > 1 après un cron
    # manqué est la preuve visible que le rattrapage a fonctionné.
    added = combined.merge(existing[["station_id", "valid_time"]],
                           on=["station_id", "valid_time"], how="left",
                           indicator=True)
    added = added[added["_merge"] == "left_only"]
    for nom, g in added.groupby("station_nom"):
        print(f"   {nom} : +{len(g)} point(s), de {g['valid_time'].min():%d %b %H:%M} "
              f"à {g['valid_time'].max():%d %b %H:%M} UTC")
    print(f"✅ Base observations mise à jour : +{n_new} ligne(s) · {len(combined):,} au total")
    print(f"   → {C.DB_OBS_PATH}")
    if os.environ.get("WEATHER_STORE_WRITE", "").strip().lower() not in ("", "0", "false"):
        mirror_to_store(existing, combined, C.DB_OBS_PATH, "valid_time")


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception as exc:  # noqa: BLE001
        sys.exit(f"❌ Échec du pipeline observations : {exc}")
