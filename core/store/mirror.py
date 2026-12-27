# -*- coding: utf-8 -*-
"""Écriture d'un parquet vers le magasin externe, par partitions mensuelles
(« sortie de git », docs/DESIGN_sortie_git.md).

Config-agnostique comme tout core/ : le magasin et les réglages arrivent en
paramètres, jamais par un import de config.

Seules les partitions dont l'ensemble de lignes a CHANGÉ sont ré-uploadées ;
les mois clos restent intacts (backstop immuable). Chaque partition uploadée
est re-téléchargée et comparée à sa tranche — jamais un upload « à l'aveugle ».

Tout échec est PROPAGÉ : le magasin est la seule copie, un script qui sortirait
en succès masquerait une collecte perdue. Le flux repart du magasin au poll
suivant, `persist()` recalculant la fusion par clé.

Le pipeline canicule racine garde sa propre implémentation inline (partie
critique, cf. CLAUDE.md) — ce module sert les pipelines neige, qui passent déjà
par core/pipeline/."""

import os
import tempfile

import numpy as np
import pandas as pd

from core.store.magasin_partitions import refuser_perte
from core.store.partition import partition_name, same_rows, split_by_month


def _month_codes(df, time_col):
    """Mois de `time_col` en entier YYYYMM — jamais de chaînes par ligne (des
    dizaines de millions d'objets Python sur la base d'ensemble neige)."""
    ts = pd.to_datetime(df[time_col])
    return (ts.dt.year * 100 + ts.dt.month).to_numpy()


def _hashes_by_month(df, cols, time_col) -> dict:
    """{mois YYYYMM: empreintes 64 bits triées des lignes} — multiensemble de
    lignes par mois, ~8 o/ligne au lieu d'une copie de la base."""
    frame = df if list(df.columns) == cols else df.reindex(columns=cols)
    h = pd.util.hash_pandas_object(frame, index=False).to_numpy()
    m = _month_codes(df, time_col)
    order = np.lexsort((h, m))
    m, h = m[order], h[order]
    keys, starts = np.unique(m, return_index=True)
    ends = np.append(starts[1:], len(m))
    return {int(k): h[s:e] for k, s, e in zip(keys, starts, ends)}


def changed_months(existing, combined, time_col) -> list:
    """Clés de mois dont l'ensemble de lignes diffère entre `existing` et
    `combined` — fonction pure, testable. Une partition inchangée n'est jamais
    ré-uploadée (un mois clos reste figé = backstop immuable).

    Comparaison par empreintes de lignes, mois par mois, jamais par
    concaténation des deux bases (pic mémoire ×5 sur l'ensemble neige,
    docs/DIAG_fetch_snow_oom.md). Une collision ferait manquer un changement
    avec une probabilité ~n²/2⁶⁴, négligeable ; les écarts de représentation
    (-0.0/0.0, 1/1.0) ne donnent que des faux positifs = un ré-upload de trop,
    jamais un mois modifié ignoré."""
    if combined is None or combined.empty:
        return []
    if existing is None or existing.empty:
        return sorted(split_by_month(combined, time_col))
    cols = list(combined.columns) + [c for c in existing.columns if c not in combined.columns]
    a = _hashes_by_month(existing, cols, time_col)
    b = _hashes_by_month(combined, cols, time_col)
    empty = np.empty(0, dtype=np.uint64)
    return [f"{k // 100:04d}-{k % 100:02d}" for k in sorted(a.keys() | b.keys())
            if not np.array_equal(a.get(k, empty), b.get(k, empty))]


def mirror_to_store(store, existing, combined, db_path, time_col, *, log=print,
                    writable_from=None):
    """Uploade vers `store` les partitions mensuelles modifiées de `combined`
    (le préfixe d'asset se déduit du basename de `db_path`). Renvoie la liste des
    partitions vérifiées (vide si rien à faire) ; lève au moindre échec.

    `writable_from` (clé « YYYY-MM ») : borne de la lecture bornée
    (core/store/window.py) — les mois ≥ cette clé ont été chargés EN ENTIER
    (ou n'ont pas encore de partition), les mois antérieurs n'en portent qu'un
    extrait. Si un mois modifié est antérieur, TOUT le miroir est refusé avant
    le moindre upload : sa tranche de `combined` effacerait le reste de la
    partition. None = base chargée intégralement, aucune restriction."""
    done = []
    months = changed_months(existing, combined, time_col)
    if not months:
        return done
    if writable_from is not None:
        outside = [m for m in months if m < writable_from]
        if outside:
            raise RuntimeError(
                f"mois modifié(s) non chargé(s) en entier : {', '.join(outside)} "
                "— aucun upload")
    refuser_perte(existing, combined, time_col)
    prefix = os.path.splitext(os.path.basename(db_path))[0]
    c_month = _month_codes(combined, time_col)
    with tempfile.TemporaryDirectory() as tmp:
        for key in months:
            sub = combined[c_month == int(key.replace("-", ""))]
            if sub.empty:
                continue
            name = partition_name(prefix, key)
            path = os.path.join(tmp, name)
            sub.to_parquet(path, index=False)

            def verify(copy, expected=sub):
                if not same_rows(pd.read_parquet(copy), expected):
                    raise RuntimeError("partition divergente après envoi")
            store.replace(name, path, verify)
            log(f"   🪞 miroir store : {name} ({len(sub):,} lignes) vérifié")
            done.append(name)
    return done
