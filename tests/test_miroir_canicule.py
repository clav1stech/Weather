# -*- coding: utf-8 -*-
"""Échec d'écriture du magasin côté canicule : bloquant dès que le magasin est
la source de vérité, journalisé sinon. `gh` est simulé, aucun réseau."""

import os
import sys

import pandas as pd
import pytest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)

import fetch_montsouris_vintages  # noqa: E402
import fetch_observations  # noqa: E402
import fetch_observations_6m  # noqa: E402
import Forecast  # noqa: E402
import forecast_t2m_hd  # noqa: E402

PIPELINES = [Forecast, forecast_t2m_hd, fetch_montsouris_vintages,
             fetch_observations, fetch_observations_6m]
VIDE = pd.DataFrame({"t": pd.to_datetime([]), "v": []})
LOT = pd.DataFrame({"t": pd.to_datetime(["2026-12-27"]), "v": [1.0]})


@pytest.fixture(params=PIPELINES, ids=lambda m: m.__name__)
def pipeline(request, monkeypatch):
    def gh_en_panne(args):
        raise RuntimeError("gh indisponible")
    monkeypatch.setattr(request.param, "_gh", gh_en_panne)
    monkeypatch.setattr(request.param, "_ensure_store_release", lambda: None)
    return request.param


def test_echec_bloquant_si_magasin_source(pipeline, monkeypatch):
    monkeypatch.setenv("WEATHER_STORE_SOURCE", "1")
    with pytest.raises(RuntimeError, match="miroir store échoué") as echec:
        pipeline.mirror_to_store(VIDE, LOT, "/x/flux.parquet", "t")
    assert "gh indisponible" in str(echec.value)
    assert "git intact" not in str(echec.value)


@pytest.mark.parametrize("valeur", [None, "0", "false"])
def test_echec_journalise_en_local(pipeline, monkeypatch, capsys, valeur):
    if valeur is None:
        monkeypatch.delenv("WEATHER_STORE_SOURCE", raising=False)
    else:
        monkeypatch.setenv("WEATHER_STORE_SOURCE", valeur)
    pipeline.mirror_to_store(VIDE, LOT, "/x/flux.parquet", "t")
    assert "miroir store échoué (git intact" in capsys.readouterr().out


def test_rien_a_ecrire_ne_leve_pas(pipeline, monkeypatch):
    monkeypatch.setenv("WEATHER_STORE_SOURCE", "1")
    pipeline.mirror_to_store(LOT, LOT, "/x/flux.parquet", "t")
