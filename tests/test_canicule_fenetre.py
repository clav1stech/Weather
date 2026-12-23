# -*- coding: utf-8 -*-
"""Fenêtre de lecture de la base canicule : seules les lignes récentes restent en
mémoire, l'index et la présence couvrent TOUT l'historique, un run ancien se lit
à la demande. Base synthétique dans un dossier temporaire, jamais `data/`."""

import gc
import os
import sys
import weakref

import numpy as np
import pandas as pd
import pytest
import streamlit as st

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "apps", "canicule"))

import config as C  # noqa: E402
import Forecast as F  # noqa: E402
from app.data import db, legacy_import, presence, runsets  # noqa: E402

RUNS = pd.date_range("2026-07-01", "2026-08-09 12:00", freq="12h")  # 40 jours, en UTC
MODELES = ["ECMWF", "GEFS"]


def _run(run_date, model):
    # Une heure rebouchée avant le cycle, puis l'horizon plein (16 j).
    vt = [run_date - pd.Timedelta(hours=2),
          *pd.date_range(run_date, periods=33, freq="12h")]
    df = pd.DataFrame([(run_date, model, m, t) for m in range(3) for t in vt],
                      columns=["run_date", "model", "member", "valid_time"])
    df["t850"] = np.arange(len(df)) + run_date.dayofyear + 0.5
    df["z500"] = np.nan
    return df


@pytest.fixture
def base(tmp_path, monkeypatch):
    df = pd.concat([_run(r, m) for r in RUNS for m in MODELES], ignore_index=True)
    # Seul Z500 connu : le tout premier run, bien avant la fenêtre.
    df.loc[(df["run_date"] == RUNS[0]) & (df["model"] == "GEFS"), "z500"] = 5800.0
    # Un run entièrement NaN n'est « présent » pour personne.
    df.loc[(df["run_date"] == RUNS[2]) & (df["model"] == "GEFS"), "t850"] = np.nan
    chemin = str(tmp_path / "database_paris.parquet")
    # Petits groupes de lignes : chaque run en chevauche plusieurs.
    df.to_parquet(chemin, index=False, row_group_size=37)
    monkeypatch.setattr(C, "DB_PATH", chemin)
    monkeypatch.setattr(C, "DB_ARCHIVE_PATH", str(tmp_path / "absent.parquet"))
    monkeypatch.setenv("WEATHER_STORE", "0")
    monkeypatch.delenv("WEATHER_STORE_SOURCE", raising=False)
    st.cache_data.clear()
    st.cache_resource.clear()
    yield df
    st.cache_data.clear()
    st.cache_resource.clear()


def _utc(serie):
    return set(serie.map(db._run_utc_naive))


def test_fenetre_relative_au_dernier_run_jamais_a_l_horloge(base):
    vus = _utc(db.load_db(db.db_signature())["run_date"].drop_duplicates())
    borne = RUNS[-1] - pd.Timedelta(days=C.DB_WINDOW_DAYS)
    assert vus == {r for r in RUNS if r >= borne}


def test_presence_couvre_tout_l_historique(base):
    sig = db.db_signature()
    om = presence.openmeteo_presence(sig)
    valides = base.dropna(subset=["t850"])[["run_date", "model"]].drop_duplicates()
    assert set(zip(om["run_utc"], om["model"])) == set(valides.itertuples(index=False, name=None))
    assert (om["n_members"] == 3).all() and (om["lead_h"] == 384).all()
    assert _utc(db.list_runs(sig)["run_date"]) == set(RUNS)


def test_import_legacy_ne_propose_jamais_un_run_ancien_deja_en_base(base, monkeypatch):
    absent = pd.Timestamp("2026-06-30")
    legacy = pd.DataFrame({
        "run_date": [RUNS[0], RUNS[-1], absent], "model": "ECMWF",
        "last_vt": pd.Timestamp("2026-08-20"), "scrape_date": pd.Timestamp("2026-08-20")})
    monkeypatch.setattr(legacy_import, "legacy_presence", lambda sig: legacy)
    cands = legacy_import.legacy_import_candidates(db.db_signature(), ("test",))
    assert list(cands["run_date"]) == [absent]
    # La présence, elle aussi, connaît le run ancien : aucune des deux n'est fenêtrée.
    om = presence.openmeteo_presence(db.db_signature())
    assert RUNS[0] in set(om["run_utc"]) and absent not in set(om["run_utc"])
    assert len(F.load_existing()) == len(base)


def test_run_archive_lu_a_la_demande(base):
    sig = db.db_signature()
    local = db.list_runs(sig)["run_date"].iloc[-1]
    sub = db.run_slice(sig, local)
    attendu = base[base["run_date"] == RUNS[0]]
    assert list(sub["t850"]) == list(attendu["t850"])
    assert set(db.run_slice(sig, local, "GEFS")["model"]) == {"GEFS"}
    # Deux runs lus séparément se recollent sans perdre la catégorie du modèle.
    prec = runsets.previous_runs_sub(sig, db.run_slice(sig, db.list_runs(sig)["run_date"].iloc[-2]))
    assert _utc(prec["run_date"]) == {RUNS[0]} and prec["model"].dtype == "category"


def test_z500_retrouve_avant_la_fenetre(base):
    sub = runsets.latest_z500_sub(db.db_signature())
    assert _utc(sub["run_date"]) == {RUNS[0]} and set(sub["model"]) == {"GEFS"}


def test_convergence_reference_archivee(base):
    sig = db.db_signature()
    ref = db.list_runs(sig)["run_date"].iloc[-10]
    recent, _ = runsets.convergence_long(sig)
    assert ref not in set(recent["run_dt"])
    long, src = runsets.convergence_long(sig, ref)
    assert long["run_dt"].max() == ref
    assert long["run_dt"].nunique() == 1 + C.CONVERGENCE_N_PRECEDENTS == len(src)


def test_base_absente_reste_vide_sans_erreur(base, monkeypatch):
    monkeypatch.setattr(C, "DB_PATH", C.DB_PATH + ".absent")
    sig = db.db_signature()
    assert sig is None and db.load_db(sig).empty and db.list_runs(sig).empty
    assert presence.openmeteo_presence(sig).empty
    assert runsets.latest_run_sub(sig)[0].empty and runsets.latest_z500_sub(sig).empty
    assert runsets.latest_complete_run_sub(sig)[1] == {}


def test_ordre_des_modeles_stable_quel_que_soit_celui_du_fichier(base):
    df = base.sort_values("model", ascending=False, kind="stable")
    df.to_parquet(C.DB_PATH, index=False)
    sig = db.db_signature()
    assert list(db.load_db(sig)["model"].cat.categories) == sorted(C.MODEL_LABELS)


def test_ancienne_base_liberee_des_la_signature_nouvelle(base):
    ancienne = weakref.ref(db.load_db(db.db_signature()))
    os.utime(C.DB_PATH, (0, 0))
    db.db_signature()  # libère AVANT tout chargement de la nouvelle base
    gc.collect()
    assert ancienne() is None
