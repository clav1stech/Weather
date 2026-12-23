# -*- coding: utf-8 -*-
"""Lecture des membres du dashboard neige : seuls les runs récents restent en
mémoire ; la liste des runs, leurs portées et l'agrégat du bulletin couvrent
toute la fenêtre, un run plus ancien se lit à la demande. Base synthétique dans
un dossier temporaire, jamais `apps/snow/data/`."""

import os
import sys

import numpy as np
import pandas as pd
import pytest
import streamlit as st

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)

from apps.snow import snow_config as SC  # noqa: E402
from apps.snow.app.data import db, runsets, store  # noqa: E402
from apps.snow.app.domains.neige import contrat as K  # noqa: E402

RUNS = pd.date_range("2026-11-01", "2026-11-20 12:00", freq="12h")  # 20 jours, UTC
BORNE = RUNS[-1] - pd.Timedelta(days=SC.ENS_MEMBERS_WINDOW_DAYS)
VIDE = RUNS[-1] - pd.Timedelta(days=5)      # run GEFS sans aucune valeur
ANCIEN = RUNS[-1] - pd.Timedelta(days=6)    # dernier run ECMWF : hors mémoire


def _run(run_date, model, kind="member"):
    df = pd.DataFrame([(run_date, model, kind, m, s, t)
                       for m in range(2) for s in SC.SITE_CODES
                       for t in pd.date_range(run_date, periods=60, freq="6h")],
                      columns=["run_date", "model", "kind", "member", "site",
                               "valid_time"])
    for i, col in enumerate(SC.ENS_VAR_COLS):
        df[col] = np.arange(len(df)) * 0.01 + run_date.dayofyear + i
    return df


@pytest.fixture
def base(tmp_path, monkeypatch):
    df = pd.concat([_run(r, m) for r in RUNS for m in ("GEFS", "ECMWF")
                    if m == "GEFS" or r <= ANCIEN]
                   + [_run(r, "GEFS_MEAN", "mean") for r in RUNS], ignore_index=True)
    df.loc[(df["run_date"] == VIDE) & (df["model"] == "GEFS"), SC.ENS_VAR_COLS] = np.nan
    chemin = str(tmp_path / "db_megeve.parquet")
    # Petits groupes de lignes : chaque run en chevauche plusieurs.
    df.to_parquet(chemin, index=False, row_group_size=97)
    monkeypatch.setattr(SC, "DB_ENS_PATH", chemin)
    monkeypatch.setattr(SC, "DB_ENS_COLD_PATH", str(tmp_path / "absent.parquet"))
    monkeypatch.setenv("WEATHER_STORE", "0")
    st.cache_data.clear()
    st.cache_resource.clear()
    yield df
    st.cache_data.clear()
    st.cache_resource.clear()


def _utc(serie):
    return {db.utc_cycle(t).tz_localize(None) for t in serie}


def test_memoire_courte_mais_runs_et_portees_sur_toute_la_fenetre(base):
    sig = db.db_signature()
    recents = RUNS[-1] - pd.Timedelta(days=SC.ENS_MEMBERS_RAM_DAYS)
    assert _utc(db.members_db(sig)["run_date"].unique()) == {r for r in RUNS if r >= recents}
    attendus = {r for r in RUNS if r >= BORNE}
    assert _utc(db.list_runs(sig)["run_date"]) == attendus
    portees = runsets.portees_membres(sig)
    assert _utc(portees["run_date"]) == attendus
    vide = portees[portees["reach_h"].isna()]
    assert _utc(vide["run_date"]) == {VIDE} and (vide["contigue_h"] == 0).all()


def test_dernier_run_hors_memoire_lu_a_la_demande(base):
    sig = db.db_signature()
    dernier = runsets.latest_run_sub(sig)
    ecmwf = dernier[dernier["model"] == "ECMWF"]
    assert _utc(ecmwf["run_date"].unique()) == {ANCIEN}
    brut = base[(base["run_date"] == ANCIEN) & (base["model"] == "ECMWF")]
    np.testing.assert_array_equal(ecmwf[SC.ENS_VAR_COLS], brut[SC.ENS_VAR_COLS])
    # Un run récent et un run archivé se recollent sans perdre les catégories.
    assert dernier["model"].dtype == "category"
    prec = runsets.previous_runs_sub(sig, dernier)
    assert _utc(prec.loc[prec["model"] == "ECMWF", "run_date"].unique()) == {
        ANCIEN - pd.Timedelta(hours=12)}


def test_agregat_run_par_run_identique_au_calcul_en_bloc(base):
    agg = K.agregat_membres(db.db_signature())
    bloc = db._finaliser_ens(base[(base["kind"] == "member")
                                  & (base["run_date"] >= BORNE)].reset_index(drop=True))
    pd.testing.assert_frame_equal(agg, K.agregat_membres_jour(bloc), check_exact=True)
    assert agg.attrs["origine"] == store.ORIGINE_GIT


def test_nouvelle_signature_libere_l_ancienne_base_avant_lecture(base, monkeypatch):
    db.members_db(db.db_signature())
    en_cache = []
    monkeypatch.setattr(db, "_signature", lambda chemin: "nouvelle")
    monkeypatch.setattr(db.members_db, "clear", lambda: en_cache.append(True))
    sig = db.db_signature()
    assert en_cache == [True]
    db.db_signature()
    assert en_cache == [True] and sig == ("nouvelle", "nouvelle")


def test_base_absente_se_degrade_sans_exception(base, tmp_path, monkeypatch):
    monkeypatch.setattr(SC, "DB_ENS_PATH", str(tmp_path / "rien.parquet"))
    st.cache_resource.clear()
    sig = db.db_signature()
    assert db.members_db(sig).empty and db.list_runs(sig).empty
    assert runsets.portees_membres(sig).empty and K.agregat_membres(sig).empty
    assert runsets.latest_run_sub(sig).empty
    assert runsets.latest_complete_run_sub(sig)[0].empty
