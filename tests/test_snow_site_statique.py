# -*- coding: utf-8 -*-
"""Export JSON du site statique neige (apps/snow/site/export_json.py) : mêmes
valeurs que le contrat et le bulletin, None ≠ 0, états conservés, export valide
jamais écrasé par un échec. Lit les parquets gelés du dépôt, à une heure figée.
Exécutable sans pytest : `python tests/test_snow_site_statique.py`."""

import json
import os
import re
import sys
import tempfile

import pandas as pd

os.environ["WEATHER_STORE"] = "0"
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)

from apps.snow.app.data import db, store  # noqa: E402
from apps.snow.app.domains.neige import bulletin as B  # noqa: E402
from apps.snow.app.domains.neige import contrat as K  # noqa: E402
from apps.snow.app.domains.neige import logic  # noqa: E402
from apps.snow.app.domains.neige import revisions as R  # noqa: E402
from apps.snow.app.domains.neige.page import profil_maille_fine  # noqa: E402
from apps.snow.app.runtime import LOCAL_TZ  # noqa: E402
from apps.snow.site import export_json as X  # noqa: E402

_CACHE = {}


def _export():
    """(bulletin, heure de Paris) sur les copies gelées, relu depuis le disque."""
    if not _CACHE:
        dernier = pd.read_parquet(db.SC.DB_ENS_PATH, columns=["run_date"])["run_date"].max()
        t = (dernier + pd.Timedelta(hours=8)).tz_localize("UTC")
        with tempfile.TemporaryDirectory() as d:
            chemin = os.path.join(d, "donnees", "bulletin.json")
            X.ecrire(X.construire(t), chemin)
            with open(chemin, encoding="utf-8") as f:
                _CACHE["x"] = json.load(f), t.tz_convert(LOCAL_TZ)
    return _CACHE["x"]


def _contrat(heure):
    return K.contrat_evenements(
        K.agregat_membres(db.db_signature()), db.load_hd(db.hd_signature()),
        db.load_mf_local(db.mf_local_signature()),
        db.load_mf_regional(db.mf_regional_signature()), now=heure)


def test_valeurs_egales_au_contrat():
    x, heure = _export()
    c = _contrat(heure)
    j0 = heure.tz_localize(None).normalize()
    vus = nuls = 0
    for s in x["sites"]:
        assert len(s["jours"]) == 15
        for j in s["jours"]:
            avance = (pd.Timestamp(j["date"]) - j0).days
            lignes = [("ensemble", v) for v in j["valeurs"].values()]
            lignes += [("regional", v) for v in j["regional"]]
            lignes += [("maille_fine", v) for v in j["maille_fine"]]
            for bloc, v in lignes:
                r = c[(c["bloc"] == bloc) & (c["site"] == s["code"])
                      & (c["evenement"] == v["evenement"])
                      & (c["fin"] == pd.Timestamp(v["fin"]))]
                assert len(r) == 1
                r = r.iloc[0]
                p = (None if pd.isna(r["proba"]) else r["proba"]) \
                    if bloc == "maille_fine" else logic.proba_ponderee(r["par_modele"], avance)
                assert v["proba"] == p
                assert B._pct(p) == ("—" if v["pct"] is None else f"{v['pct']} %")
                assert (v["pct"] is None) == (r["membres_classables"] == 0)
                for k in ("disponibilite", "support", "heures_couvertes",
                          "heures_attendues", "membres_oui"):
                    assert v[k] == r[k], k
                assert v["origine"] == (None if pd.isna(r["origine"]) else r["origine"])
                vus, nuls = vus + 1, nuls + (p is None)
    assert vus > 90 and nuls, "le jeu gelé doit contenir des valeurs et des absences"


def test_revisions_egales():
    x, _ = _export()
    agg = K.agregat_membres(db.db_signature())
    for s in x["sites"]:
        evts = tuple(e["code"] for e in s["evenements"])
        for j in (s["jours"][1], s["jours"][-1]):
            series = R.series_revisions(agg, s["code"], evts, j["date"])
            if j["revisions"]["motif"]:
                assert max(v["proba"].notna().sum() for v in series.values()) < 2
                continue
            for e in evts:
                assert [p["proba"] for p in j["revisions"]["series"][e]] == \
                    [None if pd.isna(p) else p for p in series[e]["proba"]]
                assert all(p["e"] in s["editions"] for p in j["revisions"]["series"][e])


def test_trou_et_historique_insuffisant():
    def serie(*probas):
        return R._serie([{"edition": pd.Timestamp("2027-01-10 01:00") + pd.Timedelta(hours=6 * i),
                          "proba": p, "disponibilite": "ok" if p is not None else "absent",
                          "motif": None, "heures_couvertes": 24, "composition": ("GEFS",),
                          "sources": "GEFS", "detail": "", "methode": "v1"}
                         for i, p in enumerate(probas)])
    r = X._revisions({"neige": serie(0.0, None, 0.125)})
    assert [p["pct"] for p in r["series"]["neige"]] == [0, None, 12]
    assert r["delta"] is None, "un trou coupe la comparaison"
    assert X._revisions({"neige": serie(0.4)})["motif"].startswith("Historique insuffisant")
    assert X._revisions({"neige": serie()})["series"] == {}


def test_coupe_egale_au_bulletin():
    x, heure = _export()
    profil, _, _ = profil_maille_fine(db.load_hd(db.hd_signature()),
                                      db.mf_local_signature(), heure.tz_localize(None))
    assert bool(x["coupe"]["jours"]) == profil.available
    for date, coupe in x["coupe"]["jours"].items():
        d = profil.daily
        cols, lignes = B.creneaux_phase(d[pd.to_datetime(d["date"]) == pd.Timestamp(date)])
        assert coupe["colonnes"] == cols
        assert [[c["phase"] or "—" for c in li["cellules"]] for li in coupe["lignes"]] == \
            [[c["texte"] for c in cel] for _, cel in lignes]


def test_etats_et_peremption():
    x, _ = _export()
    ens = x["blocs"][0]
    assert ens["origine"] == "git_gele"
    assert pd.Timestamp(ens["perime_le"]) - pd.Timestamp(ens["plus_ancienne"]) == \
        pd.Timedelta(hours=db.SC.PEREMPTION_ENS_H)
    assert pd.Timestamp(x["perime_le"]) - pd.Timestamp(x["genere_le"]) == pd.Timedelta(hours=6)


def test_echec_conserve_l_export():
    with tempfile.TemporaryDirectory() as d:
        chemin = os.path.join(d, "bulletin.json")
        X.ecrire({"valide": True}, chemin)
        try:
            X.ecrire({"p": float("nan")}, chemin)
            raise AssertionError("NaN aurait dû être refusé")
        except ValueError:
            pass
        assert os.listdir(d) == ["bulletin.json"]
        with open(chemin, encoding="utf-8") as f:
            assert json.load(f) == {"valide": True}


def _refuse(t):
    try:
        X.construire(t)
    except X.ExportRefuse as e:
        return str(e)
    raise AssertionError("export attendu refusé")


def test_refus_sans_donnee_ou_magasin_illisible():
    assert "classable" in _refuse(pd.Timestamp("2027-06-01", tz="UTC"))

    def panne():
        raise OSError("magasin injoignable")
    actif, magasin = store.store_active, store.get_store
    store.store_active, store.get_store = lambda: True, panne
    try:
        assert "git gelée" in _refuse(_export()[1])
    finally:
        store.store_active, store.get_store = actif, magasin


def test_schema_identique_dans_la_page():
    with open(os.path.join(_ROOT, "apps/snow/site/public/app.js"), encoding="utf-8") as f:
        assert int(re.search(r"const SCHEMA = (\d+);", f.read())[1]) == X.SCHEMA


if __name__ == "__main__":
    for nom, f in list(globals().items()):
        if nom.startswith("test_") and callable(f):
            f()
            print("ok", nom)
    print("Tous les tests du site statique neige passent.")
