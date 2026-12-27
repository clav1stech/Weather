# -*- coding: utf-8 -*-
"""Sauvegarde quotidienne du magasin, sur deux faux releases. Aucun réseau."""

import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [_ROOT, os.path.join(_ROOT, "tests")]

from faux_release import FauxRelease  # noqa: E402
from tools.sauvegarde_magasin import copier_en_local, sauvegarder  # noqa: E402

A, B = "flux_2026-11.parquet", "flux_2026-12.parquet"


def _sauver(src, cible, jour):
    avant = dict(src.assets)
    out = sauvegarder(src, cible, jour, 14, log=lambda *_: None)
    assert src.assets == avant and src.n == 0, "le magasin ne doit jamais être modifié"
    return out


def _source():
    src = FauxRelease()
    src.poser(A, b"novembre" * 10)
    src.poser(B, b"decembre" * 10)
    src.poser(B + ".temoin", b"{}")
    return src


def _majs(src, nom, octets):
    src.assets.pop(nom)
    src.poser(nom, octets)


def test_copie_les_seules_partitions_modifiees():
    src, cible = _source(), FauxRelease()
    assert _sauver(src, cible, "2026-12-27") == []
    assert set(cible.assets) == {f"2026-12-27__{A}", f"2026-12-27__{B}"}
    _majs(src, B, b"decembre" * 11)
    assert _sauver(src, cible, "2026-12-27") == []      # une version par jour
    assert len(cible.assets) == 2
    _sauver(src, cible, "2026-12-28")
    assert set(cible.assets) - {f"2026-12-27__{A}", f"2026-12-27__{B}"} == {f"2026-12-28__{B}"}


def test_retention_garde_toujours_la_derniere_copie():
    src, cible = _source(), FauxRelease()
    for j in range(1, 31):
        _majs(src, B, b"decembre" * (10 + j))
        assert _sauver(src, cible, f"2026-12-{j:02d}") == []
    noms = sorted(cible.assets)
    assert f"2026-12-01__{A}" in noms                   # mois clos conservé
    assert [n for n in noms if B in n][0] == f"2026-12-16__{B}"


def test_partition_disparue_ou_retrecie_alerte_sans_rien_retirer():
    src, cible = _source(), FauxRelease()
    _sauver(src, cible, "2026-11-01")
    _majs(src, B, b"decembre" * 11)
    _sauver(src, cible, "2026-11-02")
    _majs(src, B, b"x")
    del src.assets[A]
    anomalies = _sauver(src, cible, "2026-12-27")
    assert len(anomalies) == 2
    assert {f"2026-11-01__{A}", f"2026-11-01__{B}", f"2026-11-02__{B}"} <= set(cible.assets)


def test_ancien_tient_lieu_de_partition_pendant_un_remplacement():
    src, cible = _source(), FauxRelease()
    src.assets[B + ".ancien"] = src.assets.pop(B)
    assert _sauver(src, cible, "2026-12-27") == []
    assert f"2026-12-27__{B}" in cible.assets


def test_echec_d_une_copie_n_arrete_pas_les_autres():
    src, cible = _source(), FauxRelease()
    cible.incident = (1, "refus")
    assert len(_sauver(src, cible, "2026-12-27")) == 1
    assert set(cible.assets) == {f"2026-12-27__{B}"}
    cible.incident = None
    assert _sauver(src, cible, "2026-12-27") == []


def test_copie_locale(tmp_path):
    copier_en_local(_source(), str(tmp_path / "c"))
    assert sorted(os.listdir(tmp_path / "c")) == [A, B, "manifeste.json"]
