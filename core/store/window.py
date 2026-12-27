# -*- coding: utf-8 -*-
"""Lecture BORNÉE d'un flux partitionné par mois (« sortie de git »).

Config-agnostique comme tout core/ : magasin, préfixe, colonnes et bornes
arrivent en paramètres.

Un pipeline de collecte n'a pas besoin de tout l'historique d'un flux : il ne
peut réécrire que les mois de ses propres clés de partition, et ne compare son
lot frais qu'au DERNIER run stocké de chaque série. Charger toute la base fait
croître la mémoire sans borne (une partition par mois, jamais retaillée — cf.
docs/DIAG_fetch_snow_oom.md). La fenêtre se compose donc :
  • des partitions ENTIÈRES des mois ≥ `from_month` — les seules qu'un lot dont
    les clés commencent à `from_month` peut modifier ; tout mois postérieur est
    inclus, si bien que le dernier run d'une série présente dans la fenêtre y
    est nécessairement ;
  • pour chaque valeur de `ref_col` absente de ces partitions, de ses SEULES
    lignes au `time_col` maximal, cherchées dans les partitions antérieures de
    la plus récente à la plus ancienne (filtres poussés dans pyarrow).

Seuls les mois ≥ `from_month` peuvent ensuite être réécrits par le miroir
(`mirror_to_store(..., writable_from=from_month)`) : leurs partitions sont
chargées en entier, et un mois sans partition encore (premier poll du mois)
est vide par définition. Une partition antérieure, partiellement lue, ne doit
JAMAIS être ré-uploadée — elle remplacerait le mois complet du magasin par un
extrait.

Un asset listé mais impossible à télécharger lève (jamais d'historique tronqué
en silence)."""

import os
import tempfile

import pandas as pd

from core.store.partition import concat_partitions, parse_partition_name


def _partitions(store, prefix) -> dict:
    """{clé mois: nom d'asset} du flux, à préfixe STRICTEMENT égal
    (`db_megeve` ne doit pas attraper `db_megeve_hd`)."""
    out = {}
    for a in store.prepare(prefix):
        parsed = parse_partition_name(a.name)
        if parsed and parsed[0] == prefix:
            out[parsed[1]] = a.name
    return out


def load_window(store, prefix, *, time_col, from_month, ref_col=None,
                ref_values=(), tmp_dir=None):
    """Charge la fenêtre décrite en tête de module.

    Renvoie (DataFrame, nombre de partitions listées). Le nombre de partitions
    permet à l'appelant de distinguer un flux neuf (aucune partition) d'une
    fenêtre simplement vide."""
    parts = _partitions(store, prefix)
    full_keys = sorted(k for k in parts if k >= from_month)
    older = sorted((k for k in parts if k < from_month), reverse=True)
    frames = []
    with tempfile.TemporaryDirectory(dir=tmp_dir) as tmp:
        def _fetch(key):
            dest = os.path.join(tmp, parts[key])
            store.download(parts[key], dest)
            return dest

        for key in full_keys:
            path = _fetch(key)
            frames.append(pd.read_parquet(path))
            os.remove(path)

        missing = set(ref_values) if ref_col else set()
        if missing:
            for df in frames:
                missing -= set(df[ref_col].unique())
        for key in older:
            if not missing:
                break
            path = _fetch(key)
            keys = pd.read_parquet(path, columns=[ref_col, time_col],
                                   filters=[(ref_col, "in", sorted(missing))])
            if not keys.empty:
                latest = keys.groupby(ref_col, observed=True)[time_col].max()
                # Disjonction de conjonctions pyarrow : (ref = v ET temps = max(v)).
                frames.append(pd.read_parquet(path, filters=[
                    [(ref_col, "==", v), (time_col, "==", t)]
                    for v, t in latest.items()]))
                missing -= set(latest.index)
            os.remove(path)
    return concat_partitions(frames), len(parts)
