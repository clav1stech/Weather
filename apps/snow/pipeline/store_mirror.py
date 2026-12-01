# -*- coding: utf-8 -*-
"""Écriture des flux neige dans le magasin externe (« sortie de git »).

Point d'entrée unique des pipelines neige : lie snow_config à la mécanique
générique core/store/mirror.py.

Contrairement au canicule (double écriture, git source de vérité), la neige
écrit DIRECTEMENT dans le magasin, qui en est la seule source de vérité : la
CI ne committe plus les parquets neige. Ceux restés dans git sont FIGÉS à la
date de la bascule et ne servent plus qu'au repli de lecture du dashboard
(cf. apps/snow/app/data/store.py) — jamais au pipeline.

D'où la règle critique de `load_existing` ci-dessous : en CI (clone neuf), le
parquet sur disque est la copie gelée ; repartir de lui tronquerait
l'historique à chaque run. L'existant se lit donc TOUJOURS dans le magasin dès
que celui-ci est actif.

Activé uniquement si WEATHER_STORE_WRITE est positionné (CI) ; absent →
pipelines strictement inchangés (lecture et écriture sur le parquet local)."""

import os
import tempfile

import pandas as pd

from apps.snow import snow_config as SC
from core.store import (
    GitHubReleaseStore, concat_partitions, mirror_to_store, parse_partition_name,
)
from core.store.window import load_window


def store_write_active() -> bool:
    """True si le magasin est la cible d'écriture (et la source de l'existant)."""
    return os.environ.get("WEATHER_STORE_WRITE", "").strip().lower() \
        not in ("", "0", "false")


def _store():
    """Magasin d'ÉCRITURE via la CLI `gh` (les pipelines tournent en CI, où gh
    est disponible et authentifié)."""
    return GitHubReleaseStore(repo=SC.STORE_REPO, tag=SC.STORE_TAG)


def load_existing(db_path, schema, fallback):
    """Base existante d'un flux, SOURCE DE VÉRITÉ comprise : depuis le magasin
    s'il est actif, sinon via `fallback` (lecture du parquet local, comportement
    de dev inchangé).

    Un magasin injoignable lève : contrairement à la lecture du dashboard, un
    pipeline ne doit JAMAIS se rabattre sur le parquet gelé de git — il
    réécrirait ensuite le magasin à partir d'un historique tronqué.

    Même exigence sur un listing VIDE, qui ne lève pas de lui-même : repartir
    d'une base nulle ferait ensuite réécrire la partition du mois courant avec
    le seul lot frais, effaçant l'historique du magasin. Un flux réellement
    NEUF doit pourtant pouvoir démarrer (un flux ajouté n'a par construction
    aucune partition, ex. PE-ARPEGE). Les deux cas se distinguent par le
    parquet local : un fichier non vide atteste d'un historique, donc un
    magasin muet est une anomalie ; aucun fichier = flux neuf, départ à vide
    légitime."""
    if not store_write_active():
        return fallback(db_path, schema)
    prefix = os.path.splitext(os.path.basename(db_path))[0]
    store = _store()
    frames = []
    with tempfile.TemporaryDirectory() as tmp:
        for a in sorted(store.list(prefix), key=lambda x: x.name):
            parsed = parse_partition_name(a.name)
            if not parsed or parsed[0] != prefix:  # préfixe EXACT
                continue
            dest = os.path.join(tmp, a.name)
            store.download(a.name, dest)
            frames.append(pd.read_parquet(dest))
    df = concat_partitions(frames)
    if df.empty:
        if not fallback(db_path, schema).empty:
            raise RuntimeError(
                f"magasin sans partition pour {prefix} alors que le parquet "
                f"local en porte : listing suspect, collecte interrompue "
                f"(resynchronisation via apps/snow/pipeline/seed_store.py)")
        return pd.DataFrame(columns=schema)
    return _align(df, schema)


def _align(df, schema):
    """Réaligne sur le schéma courant (colonne ajoutée après coup → NaN)."""
    for col in schema:
        if col not in df.columns:
            df[col] = float("nan")
    return df[schema]


def load_existing_window(db_path, schema, fallback, *, time_col, from_month,
                         ref_col, ref_values):
    """Variante BORNÉE de `load_existing` pour un flux volumineux (ensemble) :
    partitions entières des mois ≥ `from_month` + dernier run de chaque
    `ref_values` absent de ces mois (core/store/window.py).

    Renvoie (existant, borne d'écriture). Seuls les mois ≥ cette borne
    (`from_month`) peuvent être réécrits par le miroir
    (`mirror(..., writable_from=…)`) ; hors magasin, lecture intégrale via
    `fallback` et None (aucune restriction).

    Mêmes règles que `load_existing` : magasin injoignable ou téléchargement en
    échec → lève ; aucune partition listée alors que le parquet local porte un
    historique → lève. Une fenêtre vide malgré des partitions listées est
    légitime (séries toutes nouvelles) : rien ne peut alors être réécrit hors
    de `from_month` et suivants."""
    if not store_write_active():
        return fallback(db_path, schema), None
    prefix = os.path.splitext(os.path.basename(db_path))[0]
    df, n_parts = load_window(
        _store(), prefix, time_col=time_col, from_month=from_month,
        ref_col=ref_col, ref_values=ref_values)
    if n_parts == 0 and not fallback(db_path, schema).empty:
        raise RuntimeError(
            f"magasin sans partition pour {prefix} alors que le parquet "
            f"local en porte : listing suspect, collecte interrompue "
            f"(resynchronisation via apps/snow/pipeline/seed_store.py)")
    if df.empty:
        return pd.DataFrame(columns=schema), from_month
    return _align(df, schema), from_month


def mirror(existing, combined, db_path, time_col, *, writable_from=None):
    """Écrit dans le magasin les partitions modifiées d'un flux neige (collecte :
    rien n'est jamais retiré). No-op si le magasin n'est pas actif.
    `writable_from` : cf. `load_existing_window`."""
    if not store_write_active():
        return []
    return mirror_to_store(_store(), existing, combined, db_path, time_col,
                           writable_from=writable_from)

