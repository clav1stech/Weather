# -*- coding: utf-8 -*-
"""Couche données : lecture de la base plate unique produite par Forecast.py
(data/database_paris.parquet : [run_date, model, member, valid_time, t850…])
et conversions run_date ↔ cycle synoptique UTC.

Invariant : stockage en UTC tz-naïf, conversion vers l'heure de Paris SEULEMENT
à l'affichage (ici, dès load_db, car tout le dashboard est de l'affichage) ;
les cycles réels (0/6/12/18Z) se retrouvent via utc_cycle()."""

import ctypes
import gc
import os
from typing import NamedTuple

import pandas as pd
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq
import streamlit as st

import config as C
from app.runtime import LOCAL_TZ, VAR
from app.data.store import partitions_locales, store_active, store_signature
from core.ui.dates import date_fr


_SIG_EN_MEMOIRE = [None]  # signature de la base actuellement en cache


def db_signature():
    """Signature de la base ; nouvelle, elle libère AUSSITÔT l'ancienne :
    `max_entries=1` ne l'évincerait qu'une fois la nouvelle chargée, les deux
    tenant alors ensemble en mémoire. Jamais depuis la fonction cachée
    elle-même : `clear()` y jetterait le verrou du calcul en cours."""
    sig = _signature_source()
    if sig != _SIG_EN_MEMOIRE[0]:
        _SIG_EN_MEMOIRE[0] = sig
        _base.clear()
        _run_archive.clear()
        _rendre_memoire()
    return sig


def _rendre_memoire():
    """Sans cela les allocateurs gardent les pages de l'ancienne base et la
    nouvelle s'y ajoute (~100 Mio au process)."""
    gc.collect()
    pa.default_memory_pool().release_unused()
    try:
        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except (OSError, AttributeError):  # hors glibc
        pass


def _signature_source():
    """Signature (mtimes hot + archive) → invalide le cache au moindre nouveau
    run comme après un rollover hot/cold. Tant que l'archive n'existe pas
    (archivage canicule non activé), seule la composante hot varie — clé de
    cache opaque, aucun appelant n'en inspecte le contenu.

    En mode magasin externe (WEATHER_STORE, docs/DESIGN_sortie_git.md) : la
    signature devient l'ensemble des (nom, etag) des partitions — même rôle de
    clé opaque, invalidée dès qu'une partition change (mois courant re-uploadé).
    Magasin injoignable (erreur réseau/API) → repli silencieux sur la signature
    git ci-dessous, cohérent avec le repli de load_db (le parquet git reste le
    filet de sécurité derrière le magasin, jamais un crash de page)."""
    if store_active():
        try:
            sig = store_signature()
        except Exception:  # noqa: BLE001 — magasin injoignable, repli sur git
            sig = None
        if sig is not None:
            return sig
    sigs = []
    for path in (C.DB_PATH, C.DB_ARCHIVE_PATH):
        try:
            sigs.append(os.path.getmtime(path))
        except OSError:
            sigs.append(None)
    return None if sigs[0] is None else tuple(sigs)


class _Base(NamedTuple):
    """Une même source, vue sous trois angles : ses fichiers (runs archivés lus à
    la demande), l'index de TOUS ses runs et les lignes des runs récents."""
    chemins: list
    index: pd.DataFrame
    fenetre: pd.DataFrame


# Catégories FIXES : deux runs lus séparément se concatènent sans perdre le dtype.
_MODELE = pd.CategoricalDtype(sorted(C.MODEL_LABELS))
_COLS_INDEX = ["run_date", "model", "n_members", "first_vt", "last_vt",
               "last_vt_fut", "has_z500"]


def _sources():
    """Listes de fichiers parquet par priorité : magasin externe, puis git."""
    if store_active():
        try:
            yield partitions_locales()
        except Exception:  # noqa: BLE001 — magasin injoignable, repli sur git
            pass
    yield [p for p in (C.DB_ARCHIVE_PATH, C.DB_PATH) if os.path.exists(p)]


@st.cache_resource(show_spinner=False, max_entries=1)
def _base(sig):
    """Base partagée du dashboard : index complet + fenêtre des runs récents.

    `sig` (db_signature) est un paramètre HASHÉ, jamais préfixé d'un underscore :
    masqué du hachage, il figerait la base pour toute la vie du process.
    `cache_resource` et NON `cache_data`, qui désérialiserait une copie complète
    par appelant ; personne ne mute l'objet partagé, tous filtrent d'abord.

    Index, fenêtre et chemins viennent toujours de la MÊME source : un run listé
    est ainsi forcément lisible. Source illisible ou vide → source suivante."""
    if sig is not None:
        for chemins in _sources():
            try:
                index = _indexer(chemins)
                if index.empty:
                    continue
                depuis = (_run_utc_naive(index["run_date"].max())
                          - pd.Timedelta(days=C.DB_WINDOW_DAYS))
                return _Base(chemins, index, _lire(chemins, ("run_date", ">=", depuis)))
            except Exception:  # noqa: BLE001 — parquet illisible, source suivante
                if chemins and chemins[-1] == C.DB_PATH:
                    raise
    return _Base([], pd.DataFrame(columns=_COLS_INDEX), pd.DataFrame(columns=C.SCHEMA))


def load_db(sig):
    """Lignes des runs des C.DB_WINDOW_DAYS derniers jours (relatifs au dernier
    run stocké, jamais à l'horloge), run_date / valid_time en heure de Paris.
    Un run plus ancien se lit par `run_slice`, l'historique par `runs_index`."""
    return _base(sig).fenetre


def runs_index(sig):
    """Une ligne par (run_date, modèle) sur TOUT l'historique, triée par run :
    nb de membres, première/dernière échéance T850 valide, dernière échéance
    postérieure au cycle, présence de Z500. NaT/0 = aucune valeur valide."""
    return _base(sig).index


def _indexer(chemins):
    """Index des runs, agrégé groupe de lignes par groupe de lignes : la base
    entière n'est jamais en mémoire. L'agrégat intermédiaire garde le membre,
    un run pouvant chevaucher deux groupes.

    shortcut: recalculé en entier à chaque collecte (~0,5 s par mois
    d'historique), le cacher par partition si le chargement devient lent."""
    cles = ["run_date", "model", "member"]
    morceaux = []
    for chemin in chemins:
        fichier = pq.ParquetFile(chemin)
        cols = [c for c in (*cles, "valid_time", VAR, "z500")
                if c in fichier.schema_arrow.names]
        for i in range(fichier.metadata.num_row_groups):
            t = fichier.read_row_group(i, columns=cols, use_threads=False)
            vt, rien = t["valid_time"], pa.scalar(None, t["valid_time"].type)
            valide = pc.invert(pc.is_null(t[VAR], nan_is_null=True))
            futur = pc.and_(valide, pc.greater_equal(vt, t["run_date"]))
            z500 = (pc.invert(pc.is_null(t["z500"], nan_is_null=True))
                    if "z500" in cols else pa.array([False] * len(t)))
            morceaux.append(
                pa.table({**{c: t[c] for c in cles},
                          "vt": pc.if_else(valide, vt, rien),
                          "vt_fut": pc.if_else(futur, vt, rien), "z500": z500})
                .group_by(cles, use_threads=False)
                .aggregate([("vt", "min"), ("vt", "max"),
                            ("vt_fut", "max"), ("z500", "max")]).to_pandas())
    if not morceaux:
        return pd.DataFrame(columns=_COLS_INDEX)
    df = pd.concat(morceaux, ignore_index=True)
    df = df[df["model"].isin(C.MODEL_LABELS)]
    df["member"] = df["member"].where(df["vt_max"].notna())
    index = df.groupby(["run_date", "model"], as_index=False).agg(
        n_members=("member", "nunique"), first_vt=("vt_min", "min"),
        last_vt=("vt_max", "max"), last_vt_fut=("vt_fut_max", "max"),
        has_z500=("z500_max", "max"))
    index["model"] = index["model"].astype(_MODELE)
    return _to_paris(index, ("run_date", "first_vt", "last_vt", "last_vt_fut"))


def _lire(chemins, *filtres):
    """Lignes des fichiers sous `filtres` (forme pyarrow), poussés DANS la lecture
    parquet, modèles legacy orphelins (sans config) écartés, dtypes compactés."""
    filtres = [*filtres, ("model", "in", C.MODEL_LABELS)]
    # Un seul thread : chaque thread Arrow retient ses tampons après lecture, et la
    # mémoire du process gonfle alors à chaque « Rafraîchir ».
    tables = [pq.read_table(p, filters=filtres, read_dictionary=["model"],
                            use_threads=False, pre_buffer=False)
              for p in chemins]
    df = (pa.concat_tables([t for t in tables if t.num_rows] or tables[:1],
                           promote_options="permissive")
          .to_pandas(split_blocks=True, self_destruct=True))
    if C.DB_ARCHIVE_PATH in chemins:
        # Recouvrement archive/hot possible après un rollover interrompu : hot prioritaire.
        df = df.drop_duplicates(subset=["run_date", "model", "member", "valid_time"],
                                keep="last")
    # Conversions sans perte ; les variables restent en float64, au bit près.
    df["member"] = df["member"].astype("int16")
    # set_categories, pas astype : deux catégories non ordonnées sont « égales » pour
    # pandas, astype laisserait l'ordre du fichier (qui pilote les groupby).
    df["model"] = df["model"].cat.set_categories(_MODELE.categories)
    return _to_paris(df, ("run_date", "valid_time"))


def _to_paris(df, cols):
    for col in cols:
        s = pd.to_datetime(df[col])
        df[col] = s.dt.tz_localize("UTC").dt.tz_convert(LOCAL_TZ).dt.tz_localize(None)
    return df


def utc_cycle(local_run_date):
    """Reconvertit un run_date stocké en heure locale Paris vers son instant UTC
    réel — nécessaire pour retrouver le vrai cycle synoptique (0/6/12/18Z).

    Au passage à l'heure d'hiver, 02:00 locale existe deux fois : seule la
    lecture heure d'été (00Z) est un cycle, l'autre (01Z) ne l'est jamais —
    d'où `ambiguous=True`, sans quoi pandas lève et toute la page tombe."""
    return (pd.Timestamp(local_run_date)
            .tz_localize(LOCAL_TZ, ambiguous=True).tz_convert("UTC"))


def _run_utc_naive(local_run_date):
    """Cycle synoptique UTC (0/6/12/18Z), tz-naïf — même convention que le
    run_date legacy parsé depuis l'en-tête Météociel, donc directement comparable."""
    return utc_cycle(local_run_date).replace(tzinfo=None)


def run_label_text(local_run_date):
    """Nom du run d'après son vrai cycle UTC, ex. « 30 Jun 2026 — 06Z » — jamais
    l'heure locale, qui ne correspond à aucun cycle synoptique réel."""
    u = utc_cycle(local_run_date)
    return f"{date_fr(u, '%d %b %Y')} — {u.hour:02d}Z"


@st.cache_data(show_spinner=False)
def list_runs(sig):
    """Runs disponibles (run_date distinctes), du plus récent au plus ancien."""
    df = runs_index(sig)
    if df.empty:
        return pd.DataFrame(columns=["run_date", "label"])
    runs = pd.DataFrame({"run_date": sorted(df["run_date"].unique(), reverse=True)})
    runs["label"] = runs["run_date"].apply(run_label_text)
    return runs.reset_index(drop=True)


@st.cache_resource(show_spinner=False, max_entries=12)
def _run_archive(sig, run_date):
    """Un run antérieur à la fenêtre, lu seul dans la source de la base."""
    return _lire(_base(sig).chemins, ("run_date", "==", _run_utc_naive(run_date)))


def run_slice(sig, run_date, model=None):
    """Lignes d'un run (d'un seul modèle si `model`), quel que soit son âge."""
    df = load_db(sig)
    if df.empty:
        return df
    if run_date < df["run_date"].min():
        df = _run_archive(sig, run_date)
    masque = df["run_date"] == run_date
    return df[masque if model is None else masque & (df["model"] == model)]
