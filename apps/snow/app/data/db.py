# -*- coding: utf-8 -*-
"""Couche données du dashboard neige : lecture des parquets produits par
apps/snow/pipeline/ (ensemble global, PNT Météo-France local et maille fine),
en LECTURE SEULE.

Invariants : stockage en UTC tz-naïf, conversion vers l'heure de Paris
SEULEMENT à l'affichage (ici, dès la lecture — tout le dashboard est de
l'affichage) ; les cycles réels (0/6/12/18Z) se retrouvent via utc_cycle().
Parquet absent/vide/corrompu → DataFrame vide, dégradation silencieuse
(jamais un crash, jamais une alerte intrusive)."""

from typing import Callable, NamedTuple

import pandas as pd
import streamlit as st

from apps.snow import snow_config as SC
from apps.snow.app.data.store import (flux_signature as _signature, read_flux,
                                      ouvrir_flux)
from ..runtime import LOCAL_TZ
from core.ui.dates import date_fr


_SIG_EN_MEMOIRE = [None]  # signature des bases ensemble actuellement en cache


def db_signature():
    """Signature combinée hot + cold (rollover hot/cold) : le cache s'invalide
    aussi bien après une collecte qu'après une bascule d'archive.

    Une signature nouvelle libère AUSSITÔT les anciennes bases : `max_entries=1`
    ne les évincerait qu'une fois les nouvelles chargées, les deux tenant alors
    ensemble en mémoire. Jamais depuis la fonction cachée elle-même : `clear()`
    y jetterait le verrou du calcul en cours."""
    sig = (_signature(SC.DB_ENS_PATH), _signature(SC.DB_ENS_COLD_PATH))
    if sig != _SIG_EN_MEMOIRE[0]:
        _SIG_EN_MEMOIRE[0] = sig
        members_db.clear()
        mean_spread_db.clear()
        _run_archive.clear()
    return sig


def hd_signature():
    return _signature(SC.DB_HD_PATH)


def mf_local_signature():
    return _signature(SC.DB_MF_LOCAL_PATH)


def mf_regional_signature():
    return _signature(SC.DB_MF_REGIONAL_PATH)


def mf_summary_signature():
    return _signature(SC.DB_MF_SUMMARY_PATH)


def _to_paris(df, cols):
    for col in cols:
        s = pd.to_datetime(df[col])
        df[col] = s.dt.tz_localize("UTC").dt.tz_convert(LOCAL_TZ).dt.tz_localize(None)
    return df


def _align_schema(df, schema):
    """Réaligne une base historique sur le schéma courant sans la réécrire.

    Une variable ajoutée après le début de la collecte reste ``NaN`` sur
    l'historique : absence explicite, jamais zéro inventé ni migration
    rétroactive des parquets.

    Le DataFrame reçu sort d'une lecture parquet et n'appartient qu'à
    l'appelant : il est complété EN PLACE, sans copie préalable — sur le flux
    ensemble, cette copie doublait à elle seule le pic mémoire du chargement.
    """
    for col in schema:
        if col not in df.columns:
            df[col] = float("nan")
    return df[schema]


# Colonnes suffisantes pour situer la fenêtre des membres (passe 1 de la
# lecture en deux temps) — quelques Mo au lieu du flux entier.
_SONDE_ENS = ("run_date", "kind", "model")


def _filtres_membres_recents(sonde):
    """Filtres pyarrow (forme DNF : liste de conjonctions) ne gardant que les
    lignes MEMBRES des ``ENS_MEMBERS_WINDOW_DAYS`` derniers jours de collecte.

    La borne se calcule sur le dernier run MEMBRE réellement stocké, jamais
    sur l'horloge : une base qui date de la veille reste lisible en entier.
    Aucun run membre dans la sonde (partition d'un flux mean seul) → None :
    ouvrir_flux sonde alors le mois précédent."""
    membres = sonde.loc[sonde["kind"] == "member", "run_date"]
    if membres.empty:
        return None
    depuis = (pd.Timestamp(membres.max())
              - pd.Timedelta(days=SC.ENS_MEMBERS_WINDOW_DAYS))
    return [[("kind", "==", "member"), ("run_date", ">=", depuis)]]


# Colonnes converties en CATÉGORIES dès la lecture Arrow (jamais après coup :
# un recast a posteriori construirait un second exemplaire de la table).
# Ces trois colonnes ne prennent qu'une poignée de libellés, mais une chaîne
# stockée par ligne y coûte à elle seule un quart de la table.
_CATEGORIES_ENS = {"model": SC.ENS_LABELS + SC.MEAN_LABELS,
                   "kind": ["member", "mean", "spread"], "site": SC.SITE_CODES}


def _compact_dtypes(df):
    """Dtypes minimaux à information CONSTANTE — le flux ensemble tient
    entièrement en mémoire et pèse à lui seul l'essentiel de l'empreinte du
    dashboard. Complète les catégories déjà posées à la lecture.

    Conversion STRICTEMENT sans perte, les valeurs restant au bit près celles
    du parquet : ``member`` est un indice d'ensemble à deux chiffres. Les
    colonnes de variables restent en float64 : le float32 les couvrirait
    largement en précision physique, mais introduirait un écart numérique que
    les tests compareraient à jamais à des références divergentes. La colonne
    est réaffectée seule, jamais via un astype de tout le DataFrame — qui en
    recopierait chaque colonne pour n'en changer qu'une."""
    if "member" in df.columns:
        df["member"] = df["member"].astype("int16")
    return df


def _finaliser_ens(df, colonnes=SC.ENS_SCHEMA):
    """Lignes brutes du flux ensemble → colonnes du schéma, labels de config
    seuls, dtypes compacts et heure de Paris. None/vide → vide."""
    if df is None or df.empty:
        return pd.DataFrame(columns=list(colonnes))
    df = _align_schema(df, list(colonnes))
    # Modèles retirés de la config : lignes orphelines écartées. Le masque
    # n'est appliqué que s'il retire vraiment quelque chose — un filtrage
    # booléen recopie tout le DataFrame, prix inutile dans le cas courant où
    # aucune ligne n'est orpheline.
    connus = df["model"].isin(SC.ENS_LABELS + SC.MEAN_LABELS)
    if not connus.all():
        df = df[connus].reset_index(drop=True)
    # Catégories FIXES : deux runs lus séparément se concatènent sans perdre le dtype.
    for col, valeurs in _CATEGORIES_ENS.items():
        if col in df.columns:
            df[col] = df[col].astype("category").cat.set_categories(valeurs)
    return _to_paris(_compact_dtypes(df), ("run_date", "valid_time"))


def _read_mean(path):
    """Lignes mean/spread d'un parquet au schéma ensemble, membres exclus dès la
    lecture. Absent/corrompu → vide, dégradation silencieuse."""
    return _finaliser_ens(read_flux(path, filters=[[("kind", "!=", "member")]],
                                    categories=tuple(_CATEGORIES_ENS)))


class _Membres(NamedTuple):
    """Fenêtre des membres SITUÉE, pas chargée : une ligne par (run_date,
    modèle), run_date en UTC naïf, et la lecture liée à sa source."""
    index: pd.DataFrame
    lire: Callable


@st.cache_resource(show_spinner=False, max_entries=1)
def _membres(sig):
    """Source des membres et index des runs des ENS_MEMBERS_WINDOW_DAYS derniers
    jours ; None si aucune source n'est exploitable."""
    ouvert = ouvrir_flux(SC.DB_ENS_PATH, _SONDE_ENS, _filtres_membres_recents,
                         categories=tuple(_CATEGORIES_ENS))
    if ouvert is None:
        return None
    sonde, lire = ouvert
    index = sonde[["run_date", "model"]].drop_duplicates()
    index = index[index["model"].isin(SC.ENS_LABELS)].sort_values("run_date")
    return _Membres(index.reset_index(drop=True), lire)


def _lire_membres(m, *conditions, colonnes=SC.ENS_SCHEMA):
    """Membres sous `conditions` (triplets pyarrow), finalisés, origine conservée."""
    brut = m.lire([[("kind", "==", "member"), *conditions]], list(colonnes))
    origine = brut.attrs["origine"]
    df = _finaliser_ens(brut, colonnes)
    df.attrs["origine"] = origine
    return df


# Runs décodés ensemble par `membres_par_run` (un jour) : un groupe de lignes du
# parquet en porte une douzaine, le relire pour chacun serait six fois plus long.
_RUNS_PAR_LECTURE = 4


def membres_par_run(sig, colonnes=SC.ENS_SCHEMA):
    """Membres de toute la fenêtre, UN RUN À LA FOIS (générateur) : les calculs
    sur 10 jours n'ont jamais plus d'un jour de runs en mémoire."""
    m = _membres(sig)
    runs = list(m.index["run_date"].unique()) if m else []
    for i in range(0, len(runs), _RUNS_PAR_LECTURE):
        bloc = runs[i:i + _RUNS_PAR_LECTURE]
        df = _lire_membres(m, ("run_date", ">=", bloc[0]),
                           ("run_date", "<=", bloc[-1]), colonnes=colonnes)
        for _, run in df.groupby("run_date", sort=False):
            yield run


def index_membres(sig):
    """Une ligne par (run_date, modèle) de la fenêtre ENS_MEMBERS_WINDOW_DAYS,
    run_date en heure de Paris — tous les runs connus, chargés ou non."""
    m = _membres(sig)
    if m is None:
        return pd.DataFrame(columns=["run_date", "model"])
    return _to_paris(m.index.copy(), ("run_date",))


# Quatre runs : un run archivé et le précédent de chacun des trois modèles.
@st.cache_resource(show_spinner=False, max_entries=4)
def _run_archive(sig, run_date):
    """Un run antérieur à la base en mémoire, lu seul dans la même source."""
    return _lire_membres(_membres(sig),
                         ("run_date", "==", utc_cycle(run_date).tz_localize(None)))


def run_slice(sig, run_date, model=None):
    """Membres d'un run (d'un seul modèle si `model`), quel que soit son âge."""
    df = members_db(sig)
    if df.empty:
        return df
    if run_date < df["run_date"].min():
        df = _run_archive(sig, run_date)
    masque = df["run_date"] == run_date
    return df[masque if model is None else masque & (df["model"] == model)]


def _read_mf_local(path):
    """Parquet PNT Météo-France local, tolérant au schéma progressif."""
    df = read_flux(path)
    if df is None:
        return pd.DataFrame(columns=SC.MF_LOCAL_SCHEMA)
    df = _align_schema(df, SC.MF_LOCAL_SCHEMA)
    return _to_paris(df, ("run_date", "valid_time"))


def _read_mf_regional(path):
    """Parquet PE-ARPEGE dédié, absent tant que le flux n'a pas tourné."""
    df = read_flux(path)
    if df is None:
        return pd.DataFrame(columns=SC.MF_REGIONAL_SCHEMA)
    df = _align_schema(df, SC.MF_REGIONAL_SCHEMA)
    return _to_paris(df, ("run_date", "valid_time"))


def _read_mf_summary(path):
    """Archive moyenne compacte, tolérante aux futures colonnes ajoutées."""
    df = read_flux(path)
    if df is None:
        return pd.DataFrame(columns=SC.MF_SUMMARY_SCHEMA)
    df = _align_schema(df, SC.MF_SUMMARY_SCHEMA)
    return _to_paris(df, ("run_date", "valid_time"))


def _concat(frames):
    """Recollement de flux au schéma ensemble, les DataFrames VIDES écartés.

    Un flux absent est représenté par un DataFrame vide construit sur le seul
    schéma, donc à colonnes `object` : le concaténer dégraderait le dtype des
    colonnes du flux réel (des dates redeviendraient des objets, et toute
    arithmétique de temps en aval échouerait). Tous vides → le schéma seul."""
    frames = [f for f in frames if not f.empty]
    if not frames:
        return pd.DataFrame(columns=SC.ENS_SCHEMA)
    if len(frames) == 1:
        return frames[0]
    return pd.concat(frames, ignore_index=True)


@st.cache_resource(show_spinner=False, max_entries=1)
def members_db(sig):
    """Lignes MEMBRES des runs récents (flux Ensemble API) — le pool des vues
    probabilistes, et de très loin la partie volumineuse de la base.

    `sig` (db_signature) est un paramètre HASHÉ, jamais préfixé d'un underscore :
    c'est lui — et lui seul — qui fait entrer une nouvelle collecte dans le
    dashboard. Masqué du hachage, il figerait la base pour toute la vie du
    process, le `st.cache_data.clear()` du bouton « Rafraîchir » ne touchant
    pas le cache RESSOURCE (que le bouton vide bien, lui aussi).
    `max_entries=1` borne la contrepartie : seule la signature courante est
    retenue en mémoire.

    Cachée en `cache_resource` et NON en `cache_data` : cette dernière
    sérialise (pickle) la valeur retournée et en désérialise une COPIE
    COMPLÈTE à chaque appel — soit, pour une base de plusieurs centaines de
    Mo, autant de copies que de fonctions cachées qui l'appellent (pools de
    runs, page Explorer, fraîcheur de la sidebar), au-delà du quota mémoire de
    Streamlit Cloud (le process est alors tué sans trace dans les logs
    applicatifs). `cache_resource` partage UNE instance : le dashboard étant
    strictement en lecture seule sur la base (tous les appelants filtrent
    immédiatement, et un filtrage pandas renvoie une copie), aucun appelant ne
    peut muter l'objet partagé.

    Bornée à ENS_MEMBERS_RAM_DAYS : c'est la seule partie du flux qui croît sans
    limite depuis la sortie de git (plus de rollover pour retailler le parquet).
    Un run plus ancien se lit par `run_slice`, un calcul sur toute la fenêtre
    passe par `membres_par_run`, la liste des runs par `index_membres` : une
    sélection écrite sur cette seule base ignorerait les runs plus anciens. Le
    magasin, lui, conserve tout."""
    m = _membres(sig)
    if m is None:
        return _finaliser_ens(None)
    depuis = m.index["run_date"].max() - pd.Timedelta(days=SC.ENS_MEMBERS_RAM_DAYS)
    return _lire_membres(m, ("run_date", ">=", depuis))


@st.cache_resource(show_spinner=False, max_entries=1)
def mean_spread_db(sig):
    """Lignes mean/spread du flux Ensemble Mean, hot + cold et SANS fenêtre :
    rétention API longue, c'est l'historique de la convergence. ~1 % du volume
    du flux, d'où l'absence de borne temporelle.

    Recouvrement archive/hot (crash de rollover) résolu par sans_recouvrement."""
    return sans_recouvrement(_read_mean(SC.DB_ENS_COLD_PATH),
                             _read_mean(SC.DB_ENS_PATH))


def sans_recouvrement(cold, hot):
    """Recolle archive et hot, le hot prioritaire PAR COUPLE (run_date, modèle)
    — la règle de fusion du pipeline : un couple présent des deux côtés est
    celui du hot, en entier.

    Jamais un dédoublonnage sur `valid_time` : converti en heure de Paris
    naïve, il porte deux fois 02:00 le jour du passage à l'heure d'hiver
    (deux heures UTC distinctes), et en perdrait une. `run_date`, lui, tombe
    toujours sur un cycle synoptique, jamais sur l'heure ambiguë."""
    if not cold.empty and not hot.empty:
        cles = ["run_date", "model"]
        dans_hot = pd.MultiIndex.from_frame(
            hot[cles].astype({"model": str}).drop_duplicates())
        garde = ~pd.MultiIndex.from_frame(
            cold[cles].astype({"model": str})).isin(dans_hot)
        if not garde.all():
            cold = cold[garde]
    return _concat([cold, hot])


def mean_db(sig, kind="mean"):
    """Lignes mean (ou spread) du flux Ensemble Mean — support de
    l'historique/convergence."""
    df = mean_spread_db(sig)
    return df[df["kind"] == kind]


@st.cache_data(show_spinner=False)
def load_hd(sig):
    """Base maille fine (append-only). fetched_at / target_datetime convertis
    UTC → heure de Paris (naïf)."""
    df = read_flux(SC.DB_HD_PATH) if sig is not None else None
    if df is None:
        return pd.DataFrame(columns=SC.HD_SCHEMA)
    df = _align_schema(df, SC.HD_SCHEMA)
    return _to_paris(df, ("fetched_at", "target_datetime"))


@st.cache_data(show_spinner=False)
def load_mf_local(sig):
    """Runs locaux/régionaux HOT ; l'absence du nouveau parquet est normale."""
    return _read_mf_local(SC.DB_MF_LOCAL_PATH)


@st.cache_data(show_spinner=False)
def load_mf_regional(sig):
    """Runs PE-ARPEGE HOT ; le parquet dédié peut ne pas encore exister."""
    return _read_mf_regional(SC.DB_MF_REGIONAL_PATH)


@st.cache_data(show_spinner=False)
def load_mf_summary(sig):
    """Historique compact des moyennes PI/IFS/PE-AROME/PE-ARPEGE."""
    return _read_mf_summary(SC.DB_MF_SUMMARY_PATH)


def mf_local_members(sig):
    """Membres PE-AROME au village, sans les déterministes PI/IFS futurs."""
    df = load_mf_local(sig)
    return df[(df["kind"] == "member") & (df["model"] == SC.PE_AROME_MODEL)]


def latest_mf_local_members(sig):
    """Dernier cycle PE-AROME complet stocké, sans mélanger les runs."""
    df = mf_local_members(sig)
    if df.empty:
        return df
    return df[df["run_date"] == df["run_date"].max()].reset_index(drop=True)


def latest_mf_regional_members(sig):
    """Dernier cycle PE-ARPEGE complet stocké, sans mélanger les runs."""
    df = load_mf_regional(sig)
    df = df[(df["kind"] == "member") & (df["model"] == SC.PE_ARPEGE_MODEL)]
    if df.empty:
        return df
    return df[df["run_date"] == df["run_date"].max()].reset_index(drop=True)


def latest_mf_local_deterministic(sig, model):
    """Dernier cycle d'un modèle local déterministe, sans mélanger les runs.

    Le filtre de fraîcheur météorologique reste à la logique du domaine :
    cette couche de lecture ne transforme jamais un vieux cycle en prévision
    courante et ne substitue jamais silencieusement un autre modèle.
    """
    if model not in SC.MF_LOCAL_MODELS:
        raise ValueError(f"Modèle Météo-France local inconnu : {model}")
    df = load_mf_local(sig)
    df = df[(df["kind"] == "deterministic") & (df["model"] == model)]
    if df.empty:
        return df
    return df[df["run_date"] == df["run_date"].max()].reset_index(drop=True)


def utc_cycle(local_run_date):
    """Reconvertit un run_date affiché (heure de Paris) vers son instant UTC
    réel — nécessaire pour retrouver le vrai cycle synoptique (0/6/12/18Z).

    Au passage à l'heure d'hiver, 02:00 locale existe deux fois : seule la
    lecture heure d'été (00Z) est un cycle, l'autre (01Z) ne l'est jamais —
    d'où `ambiguous=True`, sans quoi pandas lève et toute la page tombe."""
    return (pd.Timestamp(local_run_date)
            .tz_localize(LOCAL_TZ, ambiguous=True).tz_convert("UTC"))


def run_label_text(local_run_date):
    """Nom du run d'après son vrai cycle UTC (jamais l'heure locale)."""
    u = utc_cycle(local_run_date)
    return f"{date_fr(u, '%d %b %Y')} — {u.hour:02d}Z"


@st.cache_data(show_spinner=False)
def list_runs(sig):
    """Runs membres disponibles (run_date distinctes), du plus récent au plus
    ancien — les runs _MEAN ne pilotent pas la navigation (flux d'appui)."""
    df = index_membres(sig)
    if df.empty:
        return pd.DataFrame(columns=["run_date", "label"])
    runs = pd.DataFrame({"run_date": sorted(df["run_date"].unique(), reverse=True)})
    runs["label"] = runs["run_date"].apply(run_label_text)
    return runs.reset_index(drop=True)
