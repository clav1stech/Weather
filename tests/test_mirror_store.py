# -*- coding: utf-8 -*-
"""Tests de la double écriture pipeline → magasin externe (Forecast.mirror_to_store,
Phase 1 de « sortie de git »). L'appel `gh` réel est mocké : aucun réseau, aucun
release touché, et surtout AUCUNE écriture dans la vraie base (on ne teste que la
logique de découpage/upload/vérification, jamais persist()). Exécutable sans
pytest : `python tests/test_mirror_store.py`."""

import os
import shutil
import sys
import tempfile

import pandas as pd

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)

import Forecast as F  # noqa: E402


def _combined(run_dates, vals):
    return pd.DataFrame({
        "run_date": pd.to_datetime(run_dates),
        "model": "ECMWF", "member": 0,
        "valid_time": pd.to_datetime(run_dates),
        "t850": [float(v) for v in vals],
    })


def _install_fake_store(monkeypatch_dir):
    """Remplace MP.remplacer par une copie vérifiée dans un dossier (la procédure
    elle-même est couverte par test_magasin_partitions.py)."""
    orig = F.MP.remplacer

    def fake(release, nom, chemin, verifier, log=print):
        dest = os.path.join(monkeypatch_dir, nom)
        shutil.copy2(chemin, dest)
        verifier(dest)
    F.MP.remplacer = fake

    def restore():
        F.MP.remplacer = orig
    return restore


_DBP = "/x/database_paris.parquet"  # → préfixe database_paris (dérivé du basename)


def test_mirror_uploads_only_changed_months_and_verifies():
    with tempfile.TemporaryDirectory() as store:
        restore = _install_fake_store(store)
        try:
            # Juin déjà en base ; ce cycle n'ajoute que du juillet.
            existing = _combined(["2026-06-30"], [1])
            combined = _combined(["2026-06-30", "2026-07-01", "2026-07-02"], [1, 2, 3])
            F.mirror_to_store(existing, combined, _DBP, "run_date")
            files = sorted(os.listdir(store))
            # Seul le mois CHANGÉ est uploadé (juin, inchangé, reste intact).
            assert files == ["database_paris_2026-07.parquet"], files
            got = pd.read_parquet(os.path.join(store, files[0]))
            assert sorted(got["t850"]) == [2.0, 3.0]  # tranche juillet exacte
        finally:
            restore()


def test_mirror_uploads_both_months_when_both_change():
    with tempfile.TemporaryDirectory() as store:
        restore = _install_fake_store(store)
        try:
            existing = _combined([], [])  # base vide → tout est neuf
            combined = _combined(["2026-06-30", "2026-07-01"], [1, 2])
            F.mirror_to_store(existing, combined, _DBP, "run_date")
            assert sorted(os.listdir(store)) == [
                "database_paris_2026-06.parquet",
                "database_paris_2026-07.parquet",
            ]
        finally:
            restore()


def test_mirror_noop_when_nothing_changed():
    with tempfile.TemporaryDirectory() as store:
        restore = _install_fake_store(store)
        try:
            df = _combined(["2026-07-01"], [1])
            F.mirror_to_store(df, df, _DBP, "run_date")  # existing == combined
            assert os.listdir(store) == []  # rien de changé → aucun upload
        finally:
            restore()


def test_mirror_never_raises_on_failure():
    # Usage local, sans WEATHER_STORE_SOURCE : le parquet local fait foi, un
    # échec d'upload ne propage pas (cas bloquant : test_miroir_canicule.py).
    os.environ.pop("WEATHER_STORE_SOURCE", None)
    orig = F.MP.remplacer

    def boom(*args):
        raise RuntimeError("gh indisponible")
    F.MP.remplacer = boom
    try:
        F.mirror_to_store(_combined([], []), _combined(["2026-07-01"], [1]),
                          _DBP, "run_date")
    finally:
        F.MP.remplacer = orig  # aucune exception attendue


def test_mirror_detects_divergence():
    # Si la partition re-téléchargée ne correspond pas à la tranche écrite, la
    # vérification lève en interne — mais reste captée (non bloquant). On vérifie
    # que _same_rows discrimine bien.
    a = _combined(["2026-07-01"], [1])
    b = _combined(["2026-07-01"], [2])
    assert F._same_rows(a, a)
    assert not F._same_rows(a, b)


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print(f"✅ {name}")
    print("Tous les tests du miroir pipeline passent.")
