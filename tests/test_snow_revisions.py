# -*- coding: utf-8 -*-
"""Révisions de probabilité pour une date fixe (domains/neige/revisions.py) :
absence de fuite future, changement de composition, trou ≠ 0, J0 partiel,
historique insuffisant, empreinte bornée. Exécutable sans pytest :
`python tests/test_snow_revisions.py`."""

import os
import sys

import numpy as np
import pandas as pd

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)

from apps.snow.app.data.db import _to_paris  # noqa: E402
from apps.snow.app.domains.neige import contrat as K  # noqa: E402
from apps.snow.app.domains.neige import revisions as R  # noqa: E402

JOUR = pd.Timestamp("2027-01-12")


def _run(model, run_utc, heures=96, precip=0.0, n=2):
    """Membres horaires d'un run (village + sommet), UTC → Paris."""
    run = pd.Timestamp(run_utc)
    lignes = [{"run_date": run, "model": model, "member": m, "site": site,
               "valid_time": run + pd.Timedelta(hours=k),
               "precip": precip if site == "village" else np.nan,
               "neige": 0.0 if site == "sommet" else np.nan,
               "t850": -3.0 if site == "village" else np.nan,
               "epaisseur": 5300.0 if site == "village" else np.nan}
              for k in range(heures) for m in range(n)
              for site in ("village", "sommet")]
    return lignes


def _agg(*runs):
    df = _to_paris(pd.DataFrame([x for r in runs for x in r]),
                   ("run_date", "valid_time"))
    return K.agregat_membres_jour(df)


def _proba(serie, edition_utc):
    t = _to_paris(pd.DataFrame({"t": [pd.Timestamp(edition_utc)]}), ("t",))["t"][0]
    return serie.loc[serie["edition"] == t, "proba"].iloc[0]


def test_pas_de_fuite_future():
    # Run du 11 00Z sec, puis run du 11 12Z tout pluvieux : l'édition du
    # 00Z ne voit jamais le run postérieur.
    agg = _agg(_run("ECMWF", "2027-01-11 00:00"),
               _run("ECMWF", "2027-01-11 12:00", precip=5.0))
    s = R.serie_revisions(agg, "village", "precip", JOUR)
    assert _proba(s, "2027-01-11 00:00") == 0.0
    assert _proba(s, "2027-01-11 12:00") == 1.0
    assert s["delta_pp"].iloc[-1] == 100.0
    assert (s["methode"] == R.METHODE_REVISIONS).all()


def test_changement_de_composition_marque():
    agg = _agg(_run("ECMWF", "2027-01-10 12:00"),
               _run("ECMWF", "2027-01-11 00:00"),
               _run("AIFS", "2027-01-11 06:00", precip=5.0))
    s = R.serie_revisions(agg, "village", "precip", JOUR)
    assert s["composition"].iloc[-1] == ("AIFS", "ECMWF")
    assert s["composition_changee"].iloc[-1] is True
    assert s["composition_changee"].iloc[1] is False
    assert s["delta_pp"].iloc[-1] > 0


def test_trou_none_jamais_zero_et_tete_hors_portee():
    # Run du 8 (96 h) n'atteint pas le 12 → hors portée, retiré en tête.
    # Run du 10 00Z le couvre ; run du 11 00Z très court ne le couvre pas
    # → trou (None) ; run du 11 12Z le recouvre, sans écart (après un trou).
    agg = _agg(_run("ECMWF", "2027-01-08 00:00"),
               _run("ECMWF", "2027-01-10 00:00"),
               _run("ECMWF", "2027-01-11 00:00", heures=6),
               _run("ECMWF", "2027-01-11 12:00"))
    s = R.serie_revisions(agg, "village", "precip", JOUR)
    assert len(s) == 3
    assert s["proba"].iloc[1] is None or pd.isna(s["proba"].iloc[1])
    assert s["proba"].iloc[0] == 0.0
    assert pd.isna(s["delta_pp"].iloc[2])


def test_j0_partiel():
    agg = _agg(_run("ECMWF", "2027-01-11 00:00"),
               _run("ECMWF", "2027-01-12 12:00"))
    s = R.serie_revisions(agg, "village", "precip", JOUR)
    assert s["disponibilite"].iloc[0] == "ok"
    assert s["disponibilite"].iloc[-1] == "partiel"


def test_un_seul_point_et_vide():
    agg = _agg(_run("ECMWF", "2027-01-11 00:00"))
    assert len(R.serie_revisions(agg, "village", "precip", JOUR)) == 1
    assert R.serie_revisions(agg, "village", "precip",
                             pd.Timestamp("2027-02-01")).empty
    assert R.serie_revisions(None, "village", "precip", JOUR).empty


def test_empreinte_bornee():
    runs = [_run("ECMWF", f"2027-01-{d:02d} {h:02d}:00")
            for d in (9, 10, 11) for h in (0, 6, 12, 18)]
    agg = _agg(*runs)
    avant = agg.copy()
    s = R.serie_revisions(agg, "village", "precip", JOUR)
    pd.testing.assert_frame_equal(agg, avant)          # agrégat jamais modifié
    assert len(s) <= agg["run_date"].nunique()         # ≤ une ligne par cycle
    # Cache borné par nombre d'entrées (pas de croissance par date visitée).
    assert "max_entries=32" in open(R.__file__, encoding="utf-8").read()


# Valeurs relevées avec le calcul événement par événement : (proba, delta_pp).
_AVANT = {
    "neigeux": ([0.0, None, 1.0, 1.0, 0.85], [None, None, None, 0.0, -15.0]),
    "pluvieux": ([0.0, None, 0.0, 0.0, 0.0], [None, None, None, 0.0, 0.0]),
    "mixte": ([0.0, None, 0.0, 0.0, 0.0], [None, None, None, 0.0, 0.0]),
    "sec": ([1.0, None, 0.0, 0.0, 0.15], [None, None, None, 0.0, 15.0]),
    "precip": ([0.0, None, 1.0, 1.0, 0.85], [None, None, None, 0.0, -15.0]),
    "neige": ([0.0, None, 0.0, 0.0, 0.0], [None, None, None, 0.0, 0.0]),
}


def test_un_passage_memes_valeurs():
    """Trou, composition changée et J0 partiel : valeurs inchangées."""
    agg = _agg(_run("ECMWF", "2027-01-08 00:00"),
               _run("ECMWF", "2027-01-10 00:00", precip=0.01),
               _run("ECMWF", "2027-01-11 00:00", heures=6),
               _run("AIFS", "2027-01-11 06:00", precip=0.05),
               _run("ECMWF", "2027-01-11 12:00", precip=5.0),
               _run("GEFS", "2027-01-12 12:00"))
    village = R.series_revisions(
        agg, "village", ("neigeux", "pluvieux", "mixte", "sec", "precip"), JOUR)
    sommet = R.series_revisions(agg, "sommet", ("neige", "precip"), JOUR)
    series = {**village, "neige": sommet["neige"]}
    f = lambda col: [None if pd.isna(v) else round(float(v), 4) for v in col]
    assert {e: (f(s["proba"]), f(s["delta_pp"])) for e, s in series.items()} == _AVANT
    # Événement non collecté au site : vide et motivé, sans vider les autres.
    assert sommet["precip"].empty and sommet["precip"].attrs["motif"]


if __name__ == "__main__":
    for nom, f in list(globals().items()):
        if nom.startswith("test_"):
            f()
            print("ok", nom)
