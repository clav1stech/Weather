# -*- coding: utf-8 -*-
"""Tests de la lecture bornée d'un flux partitionné (core/store/window.py), du
refus du miroir sur un mois non chargé en entier, et de l'adaptateur neige
`store_mirror.load_existing_window`.

Magasin LOCAL (dossier temporaire) : aucun réseau, aucun release touché ;
`persist()` n'écrit que dans des dossiers temporaires."""

import os
import sys
import tempfile

import numpy as np
import pandas as pd
import pytest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)

from core.pipeline import ensemble_runs as ER  # noqa: E402
from core.store import LocalDirStore, concat_partitions, same_rows  # noqa: E402
from core.store.mirror import mirror_to_store  # noqa: E402
from core.store.partition import parse_partition_name  # noqa: E402
from core.store.window import load_window  # noqa: E402

PREFIX = "db_win"
DB = f"/tmp/{PREFIX}.parquet"  # jamais écrit : porteur de préfixe
SCHEMA = ["run_date", "model", "member", "valid_time", "t850"]
QUIET = dict(log=lambda *_: None)


def _run(model, run_date, n=4, val=0.0, members=2):
    """Un run (model, run_date) : `members` membres × `n` échéances horaires."""
    rd = pd.Timestamp(run_date)
    rows = [(rd, model, m, rd + pd.Timedelta(hours=h), val + m + h / 10)
            for m in range(members) for h in range(n)]
    return pd.DataFrame(rows, columns=SCHEMA)


def _base():
    """Trois mois : GEFS absent après juin (référence à aller chercher),
    ECMWF présent partout, un run NaN partiel en août."""
    frames = [
        _run("GEFS", "2026-06-10 00:00"), _run("GEFS", "2026-06-20 12:00", val=5),
        _run("ECMWF", "2026-06-15 00:00"), _run("ECMWF", "2026-07-15 00:00"),
        _run("ECMWF", "2026-07-31 18:00"), _run("ECMWF", "2026-08-01 00:00"),
    ]
    df = pd.concat(frames, ignore_index=True)
    df.loc[df.index[-1], "t850"] = np.nan
    return df


def _seed(store, df, prefix=PREFIX):
    mirror_to_store(store, pd.DataFrame(), df, f"/tmp/{prefix}.parquet",
                    "run_date", **QUIET)


def _read_all(store, prefix=PREFIX):
    frames = []
    with tempfile.TemporaryDirectory() as tmp:
        for a in store.list(prefix):
            parsed = parse_partition_name(a.name)
            if parsed and parsed[0] == prefix:
                dest = os.path.join(tmp, a.name)
                store.download(a.name, dest)
                frames.append(pd.read_parquet(dest))
    return concat_partitions(frames)


def test_window_full_months_and_latest_reference_only():
    with tempfile.TemporaryDirectory() as root:
        store = LocalDirStore(root)
        base = _base()
        _seed(store, base)
        # Flux homonyme plus long : jamais attrapé (préfixe strictement égal).
        _seed(store, _run("GEFS", "2026-08-02"), prefix=PREFIX + "_hd")

        df, n = load_window(store, PREFIX, time_col="run_date",
                            from_month="2026-07", ref_col="model",
                            ref_values=["ECMWF", "GEFS", "AIFS"])
        assert n == 3
        # Mois ≥ juillet : partitions entières, NaN compris.
        in_window = base[base["run_date"] >= "2026-07-01"]
        assert same_rows(df[df["run_date"] >= "2026-07-01"], in_window)
        # GEFS absent de la fenêtre → SEUL son dernier run (20/06 12Z).
        ref = df[df["run_date"] < "2026-07-01"]
        assert same_rows(ref, base[(base["model"] == "GEFS")
                                   & (base["run_date"] == "2026-06-20 12:00")])
        # ECMWF présent dans la fenêtre → aucun run de juin chargé ;
        # AIFS inconnu du magasin → rien, sans erreur.
        assert set(ref["model"]) == {"GEFS"}
        # Le dernier run par modèle est celui de la base complète.
        assert (df.groupby("model")["run_date"].max()
                == base.groupby("model")["run_date"].max()).all()


def test_window_empty_store_and_download_failure():
    with tempfile.TemporaryDirectory() as root:
        store = LocalDirStore(root)
        df, n = load_window(store, PREFIX, time_col="run_date",
                            from_month="2026-07", ref_col="model",
                            ref_values=["ECMWF"])
        assert df.empty and n == 0

        _seed(store, _base())

        class Flaky(LocalDirStore):
            def download(self, name, dest):
                raise RuntimeError("téléchargement en échec")

        with pytest.raises(RuntimeError):
            load_window(Flaky(root), PREFIX, time_col="run_date",
                        from_month="2026-07", ref_col="model", ref_values=["GEFS"])


def test_mirror_refuses_month_not_fully_loaded():
    """Un mois modifié antérieur à `writable_from` → AUCUN upload, même des
    mois autorisés : un extrait ne remplace jamais une partition complète."""
    with tempfile.TemporaryDirectory() as root:
        store = LocalDirStore(root)
        base = _base()
        _seed(store, base)
        before = {a.name: a.etag for a in store.list(PREFIX)}
        extrait = base[base["run_date"] >= "2026-07-01"]
        combined = pd.concat([extrait, _run("AIFS", "2026-08-02")])
        msgs = []
        done = mirror_to_store(store, base, combined, DB, "run_date",
                               log=msgs.append, writable_from="2026-08")
        assert done == []
        assert any("non chargé" in m for m in msgs)
        assert {a.name: a.etag for a in store.list(PREFIX)} == before


def _pipeline(store, fresh, *, bounded, tmp):
    """Chaîne fetch_ensemble réduite : lecture, fusion persist(), miroir."""
    if bounded:
        full = fresh["run_date"].min().strftime("%Y-%m")
        existing, _ = load_window(
            store, PREFIX, time_col="run_date", from_month=full,
            ref_col="model", ref_values=sorted(fresh["model"].unique()))
    else:
        existing, full = _read_all(store), None
    existing = existing[SCHEMA] if not existing.empty else pd.DataFrame(columns=SCHEMA)
    combined = ER.persist(fresh, os.path.join(tmp, "out.parquet"), schema=SCHEMA,
                          var_cols=["t850"], sort_cols=["run_date", "model",
                                                        "member", "valid_time"],
                          max_gap_h=24, existing=existing)
    mirror_to_store(store, existing, combined, DB, "run_date",
                    writable_from=full, **QUIET)


@pytest.mark.parametrize("fresh", [
    _run("ECMWF", "2026-08-01 06:00", val=1),               # mois courant
    _run("ECMWF", "2026-07-31 18:00", val=2),               # remplacement d'un couple
    _run("GEFS", "2026-08-01 12:00", val=3),                # référence hors fenêtre
    pd.concat([_run("ECMWF", "2026-07-31 18:00", val=4),    # lot à cheval sur 2 mois
               _run("AIFS", "2026-08-01 00:00")]),
    _run("ECMWF", "2026-09-01 00:00", val=5),               # nouveau mois
])
def test_bounded_pipeline_writes_same_store_as_full(fresh):
    """Lecture bornée ≡ lecture intégrale : magasin final identique."""
    with tempfile.TemporaryDirectory() as r1, tempfile.TemporaryDirectory() as r2, \
            tempfile.TemporaryDirectory() as tmp:
        full_store, win_store = LocalDirStore(r1), LocalDirStore(r2)
        _seed(full_store, _base())
        _seed(win_store, _base())
        _pipeline(full_store, fresh, bounded=False, tmp=tmp)
        _pipeline(win_store, fresh, bounded=True, tmp=tmp)
        names = sorted(a.name for a in full_store.list(PREFIX))
        assert names == sorted(a.name for a in win_store.list(PREFIX))
        with tempfile.TemporaryDirectory() as d:
            for name in names:
                a, b = os.path.join(d, "a_" + name), os.path.join(d, "b_" + name)
                full_store.download(name, a)
                win_store.download(name, b)
                assert same_rows(pd.read_parquet(a), pd.read_parquet(b)), name


def test_same_rows_order_insensitive_and_strict():
    df = _base()
    assert same_rows(df, df.iloc[::-1])
    assert same_rows(df, df[list(reversed(df.columns))])
    assert not same_rows(df, df.iloc[1:])
    assert not same_rows(df, df.assign(t850=df["t850"].fillna(0)))
    assert not same_rows(df, pd.concat([df.iloc[1:], df.iloc[[2]]]))


def test_snow_adapter_window(monkeypatch, tmp_path):
    import apps.snow.pipeline.store_mirror as SM

    # Magasin inactif : lecture intégrale via fallback, aucune restriction.
    monkeypatch.delenv("WEATHER_STORE_WRITE", raising=False)
    df, full = SM.load_existing_window(
        DB, SCHEMA, lambda p, s: _base(), time_col="run_date",
        from_month="2026-08", ref_col="model", ref_values=["ECMWF"])
    assert full is None and len(df) == len(_base())

    monkeypatch.setenv("WEATHER_STORE_WRITE", "1")
    store = LocalDirStore(str(tmp_path / "store"))
    monkeypatch.setattr(SM, "_store", lambda: store)
    kw = dict(time_col="run_date", from_month="2026-08", ref_col="model",
              ref_values=["ECMWF"])
    # Listing vide + parquet local non vide → lève (jamais de départ à vide).
    with pytest.raises(RuntimeError):
        SM.load_existing_window(DB, SCHEMA, lambda p, s: _base(), **kw)
    # Listing vide + aucun local → flux neuf, base vide au schéma.
    df, full = SM.load_existing_window(
        DB, SCHEMA, lambda p, s: pd.DataFrame(columns=s), **kw)
    assert df.empty and list(df.columns) == SCHEMA and full == "2026-08"
    # Colonne ajoutée au schéma après coup → NaN.
    _seed(store, _base())
    df, full = SM.load_existing_window(
        DB, SCHEMA + ["z500"], lambda p, s: pd.DataFrame(columns=s), **kw)
    assert full == "2026-08" and df["z500"].isna().all()
    assert list(df.columns) == SCHEMA + ["z500"]
