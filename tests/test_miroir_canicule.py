# -*- coding: utf-8 -*-
"""Échec d'écriture du magasin côté canicule : bloquant dès que le magasin est
la source de vérité, journalisé sinon. `gh` est simulé, aucun réseau."""

import os
import sys

import pandas as pd
import pytest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [_ROOT, os.path.join(_ROOT, "tests")]

import fetch_montsouris_vintages  # noqa: E402
import fetch_observations  # noqa: E402
import fetch_observations_6m  # noqa: E402
import Forecast  # noqa: E402
import forecast_t2m_hd  # noqa: E402
from faux_release import FauxRelease  # noqa: E402

PIPELINES = [Forecast, forecast_t2m_hd, fetch_montsouris_vintages,
             fetch_observations, fetch_observations_6m]
VIDE = pd.DataFrame({"t": pd.to_datetime([]), "v": []})
LOT = pd.DataFrame({"t": pd.to_datetime(["2026-12-27"]), "v": [1.0]})


@pytest.fixture(params=PIPELINES, ids=lambda m: m.__name__)
def pipeline(request, monkeypatch):
    def en_panne(*args):
        raise RuntimeError("gh indisponible")
    monkeypatch.setattr(request.param.MP, "remplacer", en_panne)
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


def test_lecture_puis_ecriture_sur_le_magasin(request, monkeypatch, tmp_path):
    """Chaîne complète des 5 scripts : existant relu, lot ajouté, relu à nouveau."""
    monkeypatch.setenv("WEATHER_STORE_SOURCE", "1")
    for p in PIPELINES:
        rel = FauxRelease()
        LOT.to_parquet(tmp_path / "p", index=False)
        rel.poser("flux_2026-12.parquet", (tmp_path / "p").read_bytes())
        monkeypatch.setattr(p, "_release", lambda r=rel: r)
        existant = p.load_existing_from_store("/x/flux.parquet", ["t", "v"])
        ajout = pd.DataFrame({"t": pd.to_datetime(["2026-12-28", "2027-01-01"]), "v": [2.0, 3.0]})
        fusion = pd.concat([existant, ajout], ignore_index=True)
        p.mirror_to_store(existant, fusion, "/x/flux.parquet", "t")
        assert sorted(p.load_existing_from_store("/x/flux.parquet", ["t", "v"])["v"]) == [1, 2, 3]
        with pytest.raises(RuntimeError, match="absente"):
            p.mirror_to_store(fusion, fusion.iloc[1:], "/x/flux.parquet", "t")


def test_magasin_vide_ou_en_panne_arrete_la_lecture(monkeypatch):
    for p in PIPELINES:
        monkeypatch.setattr(p, "_release", FauxRelease)
        with pytest.raises(RuntimeError, match="sans partition"):
            p.load_existing_from_store("/x/flux.parquet", ["t"])


def test_rien_a_ecrire_ne_leve_pas(pipeline, monkeypatch):
    monkeypatch.setenv("WEATHER_STORE_SOURCE", "1")
    pipeline.mirror_to_store(LOT, LOT, "/x/flux.parquet", "t")
