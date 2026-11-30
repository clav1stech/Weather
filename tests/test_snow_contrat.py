# -*- coding: utf-8 -*-
"""Contrat par événement du bulletin neige (domains/neige/contrat.py).

Jeux synthétiques générés en UTC puis convertis par `_to_paris`, comme les
bases réelles : minuit, journées de 23/25 h, journée partielle, membre
incomplet, cumul PE glissant, blocs indépendants, origine git gelée,
proba 0 ≠ None. Exécutable sans pytest : `python tests/test_snow_contrat.py`."""

import os
import sys
import tempfile

import numpy as np
import pandas as pd

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)

from apps.snow.app.data import store  # noqa: E402
from apps.snow.app.data.db import _to_paris, sans_recouvrement  # noqa: E402
from apps.snow.app.domains.neige import contrat as K  # noqa: E402


def _membres(debut_utc, heures, n_membres=2, precip=0.0, run_utc=None):
    """Membres ECMWF horaires au village et au sommet, en UTC puis Paris.
    `precip` : scalaire ou fonction (horodatage UTC) → mm."""
    run = pd.Timestamp(run_utc or debut_utc)
    lignes = []
    for k in range(heures):
        t = pd.Timestamp(debut_utc) + pd.Timedelta(hours=k)
        p = precip(t) if callable(precip) else precip
        for m in range(n_membres):
            for site in ("village", "sommet"):
                lignes.append({
                    "run_date": run, "model": "ECMWF", "member": m, "site": site,
                    "valid_time": t,
                    "precip": p if site == "village" else np.nan,
                    "neige": 0.0 if site == "sommet" else np.nan,
                    "t850": -3.0 if site == "village" else np.nan,
                    "epaisseur": 5300.0 if site == "village" else np.nan})
    return _to_paris(pd.DataFrame(lignes), ("run_date", "valid_time"))


def _ligne(lignes, bloc, site, evt, jour):
    debut = pd.Timestamp(jour).tz_localize(K.LOCAL_TZ)
    sel = [x for x in lignes if x["bloc"] == bloc and x["site"] == site
           and x["evenement"] == evt and x["debut"] == debut]
    assert len(sel) == 1, (bloc, site, evt, jour, len(sel))
    return sel[0]


def _hd(debut_utc, heures):
    lignes = [{"fetched_at": pd.Timestamp(debut_utc), "model": "ICON-D2",
               "site": site, "target_datetime": pd.Timestamp(debut_utc)
               + pd.Timedelta(hours=k), "precip": 1.0, "neige": 2.0}
              for k in range(heures) for site in ("village", "sommet")]
    return _to_paris(pd.DataFrame(lignes), ("fetched_at", "target_datetime"))


def test_minuit_compte_la_veille():
    # Pluie uniquement à 00:00 locale du 11/01 (= 23:00Z le 10) : cumul de
    # ]23 h, minuit] → appartient au 10.
    pluie = lambda t: 5.0 if t == pd.Timestamp("2027-01-10 23:00") else 0.0  # noqa: E731
    agg = K.agregat_membres_jour(_membres("2027-01-09 23:00", 72, precip=pluie))
    lignes = K.bloc_ensemble(agg, now="2027-01-10 12:00")
    assert _ligne(lignes, "ensemble", "village", "precip", "2027-01-10")["proba"] == 1.0
    assert _ligne(lignes, "ensemble", "village", "precip", "2027-01-11")["proba"] == 0.0


def test_journee_de_23_heures():
    agg = K.agregat_membres_jour(_membres("2027-03-27 00:00", 72))
    x = _ligne(K.bloc_ensemble(agg, now="2027-03-28 12:00"),
               "ensemble", "village", "precip", "2027-03-28")
    assert (x["heures_attendues"], x["heures_couvertes"]) == (23, 23)
    assert x["disponibilite"] == "ok"


def test_journee_de_25_heures():
    membres = _membres("2027-10-30 00:00", 72)
    agg = K.agregat_membres_jour(membres)
    x = _ligne(K.bloc_ensemble(agg, now="2027-10-31 12:00"),
               "ensemble", "village", "precip", "2027-10-31")
    assert (x["heures_attendues"], x["heures_couvertes"]) == (25, 25)
    assert x["disponibilite"] == "ok"
    # Seconde 02:00 naïve retirée (01:00Z, heure d'hiver) : 24 lignes.
    garde = ~((membres["valid_time"] == pd.Timestamp("2027-10-31 02:00"))
              & membres.duplicated(["member", "site", "valid_time"], keep="first"))
    x = _ligne(K.bloc_ensemble(K.agregat_membres_jour(membres[garde]),
                               now="2027-10-31 12:00"),
               "ensemble", "village", "precip", "2027-10-31")
    assert (x["heures_attendues"], x["heures_couvertes"]) == (25, 24)
    assert x["disponibilite"] == "partiel"


def test_journee_coupee_par_la_fin_du_run():
    # Run 00Z du 10/01 jusqu'au 12/01 11:00Z (12:00 locale).
    agg = K.agregat_membres_jour(_membres("2027-01-09 23:00", 61, n_membres=3))
    x = _ligne(K.bloc_ensemble(agg, now="2027-01-10 12:00"),
               "ensemble", "village", "precip", "2027-01-12")
    assert x["disponibilite"] == "partiel"
    assert x["membres_classables"] == 3 and x["membres_total"] == 3
    assert (x["heures_attendues"], x["heures_couvertes"]) == (24, 12)
    assert x["proba"] == 0.0


def test_membre_incomplet_compte_et_visible():
    membres = _membres("2027-01-09 23:00", 72, n_membres=2)
    trou = ((membres["member"] == 1) & (membres["site"] == "village")
            & (membres["valid_time"] == pd.Timestamp("2027-01-10 15:00")))
    membres.loc[trou, "precip"] = np.nan
    x = _ligne(K.bloc_ensemble(K.agregat_membres_jour(membres),
                               now="2027-01-10 12:00"),
               "ensemble", "village", "precip", "2027-01-10")
    assert x["membres_classables"] == 2
    assert x["heures_couvertes"] == 23 and x["disponibilite"] == "partiel"


def test_membre_incomplet_au_dessus_du_seuil_est_un_oui():
    # Un seul membre, run coupé à 06:00 locale, déjà 5 mm : « oui » certain.
    agg = K.agregat_membres_jour(_membres("2027-01-09 23:00", 31, n_membres=1,
                                          precip=1.0))
    x = _ligne(K.bloc_ensemble(agg, now="2027-01-10 12:00"),
               "ensemble", "village", "precip", "2027-01-11")
    assert x["heures_couvertes"] == 6 and x["proba"] == 1.0


def test_cumul_pe_glissant_jamais_jour_civil():
    pe = pd.DataFrame([{"run_date": pd.Timestamp("2027-01-10 00:00"),
                        "model": "PE-AROME", "kind": "member", "member": m,
                        "site": "village",
                        "valid_time": pd.Timestamp("2027-01-11 00:00"),
                        "period_h": 24, "precip": 3.0, "neige_eau": 2.0}
                       for m in range(4)])
    pe = _to_paris(pe, ("run_date", "valid_time"))
    lignes = [x for x in K.bloc_regional(pe, None, now="2027-01-10 12:00")
              if x["site"] == "village" and x["evenement"] == "neige"]
    assert len(lignes) == 1
    x = lignes[0]
    assert x["support"] == K.GLISSANT_24H
    assert x["debut"] == pd.Timestamp("2027-01-10 01:00", tz=K.LOCAL_TZ)
    assert x["fin"] == pd.Timestamp("2027-01-11 01:00", tz=K.LOCAL_TZ)
    assert x["heures_attendues"] == 24 and x["proba"] == 1.0


def test_ensemble_vide_maille_fine_lisible():
    out = K.contrat_evenements(K.agregat_membres_jour(pd.DataFrame()),
                               _hd("2027-01-09 23:00", 48), None, None,
                               now="2027-01-10 12:00")
    ens = out[out["bloc"] == "ensemble"]
    assert (ens["disponibilite"] == "absent").all() and ens["proba"].isna().all()
    x = out[(out["bloc"] == "maille_fine") & (out["site"] == "sommet")
            & (out["evenement"] == "neige")
            & (out["debut"] == pd.Timestamp("2027-01-10", tz=K.LOCAL_TZ))].iloc[0]
    assert x["disponibilite"] == "ok" and x["proba"] == 1.0
    assert x["fraicheur"] == "périmée"  # collecte de 00:00, lue à 12:00 > 6 h


def test_origine_git_gele_notee_par_read_flux():
    ancien = os.environ.get("WEATHER_STORE")
    os.environ["WEATHER_STORE"] = "0"
    try:
        with tempfile.TemporaryDirectory() as d:
            chemin = os.path.join(d, "db_megeve_hd.parquet")
            _hd("2027-01-09 23:00", 2).to_parquet(chemin)
            df = store.read_flux(chemin)
    finally:
        if ancien is None:
            os.environ.pop("WEATHER_STORE", None)
        else:
            os.environ["WEATHER_STORE"] = ancien
    assert df.attrs["origine"] == store.ORIGINE_GIT
    hd = _hd("2027-01-09 23:00", 48)
    hd.attrs["origine"] = df.attrs["origine"]
    x = _ligne(K.bloc_maille_fine(hd, now="2027-01-10 01:00"),
               "maille_fine", "village", "precip", "2027-01-10")
    assert x["origine"] == "git_gele"
    assert x["sources"][0][2] == "git_gele"


def test_proba_nulle_distincte_de_none():
    agg = K.agregat_membres_jour(_membres("2027-01-09 23:00", 48))
    lignes = K.bloc_ensemble(agg, now="2027-01-10 12:00")
    zero = _ligne(lignes, "ensemble", "village", "precip", "2027-01-10")
    assert zero["proba"] == 0.0 and zero["disponibilite"] == "ok"
    rien = _ligne(lignes, "ensemble", "village", "precip", "2027-01-20")
    assert rien["proba"] is None and rien["disponibilite"] == "absent"


def test_precip_sommet_non_collectee():
    agg = K.agregat_membres_jour(_membres("2027-01-09 23:00", 48))
    x = _ligne(K.bloc_ensemble(agg, now="2027-01-10 12:00"),
               "ensemble", "sommet", "precip", "2027-01-10")
    assert x["disponibilite"] == "absent" and x["proba"] is None
    assert "non collecté" in x["motif"]
    # La neige, elle, est collectée au sommet.
    assert _ligne(K.bloc_ensemble(agg, now="2027-01-10 12:00"), "ensemble",
                  "sommet", "neige", "2027-01-10")["disponibilite"] == "ok"


def test_sans_recouvrement_garde_les_deux_02h_d_hiver():
    hot = _membres("2027-10-30 22:00", 6, n_membres=1)
    hot = hot[hot["site"] == "village"]
    assert (hot["valid_time"] == pd.Timestamp("2027-10-31 02:00")).sum() == 2
    out = sans_recouvrement(hot.iloc[0:0], hot)
    assert len(out) == len(hot)
    # Couple (run_date, modèle) présent des deux côtés : le hot en entier.
    cold = hot.assign(precip=9.0)
    out = sans_recouvrement(cold, hot)
    assert len(out) == len(hot) and (out["precip"] == 0.0).all()


if __name__ == "__main__":
    for nom, f in list(globals().items()):
        if nom.startswith("test_") and callable(f):
            f()
            print("ok", nom)
    print("Tous les tests du contrat neige passent.")
