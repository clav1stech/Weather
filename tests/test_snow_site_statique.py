# -*- coding: utf-8 -*-
"""Export JSON du site statique neige (apps/snow/site/export_json.py) : mêmes
valeurs que le contrat, le bulletin et les pages Observations, Modèles, Convergence
et Contrôle des runs, None ≠ 0, états conservés, export valide
jamais écrasé par un échec. Lit les parquets gelés du dépôt, à une heure figée.
Exécutable sans pytest : `python tests/test_snow_site_statique.py`."""

import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile

import pandas as pd

os.environ["WEATHER_STORE"] = "0"
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)

from apps.snow.app.data import db, store  # noqa: E402
from apps.snow.app.data import observations as O  # noqa: E402
from apps.snow.app.domains.neige import bulletin as B  # noqa: E402
from apps.snow.app.domains.neige import contrat as K  # noqa: E402
from apps.snow.app.domains.neige import logic  # noqa: E402
from apps.snow.app.domains.neige import revisions as R  # noqa: E402
from apps.snow.app.domains.neige.page import profil_maille_fine  # noqa: E402
from apps.snow.app.data.runsets import latest_complete_run_sub, latest_refresh_status  # noqa: E402
from apps.snow.app.domains.neige import weather_type as W  # noqa: E402
from apps.snow.app.domains.observations import logic as OL  # noqa: E402
from apps.snow.app.runtime import LOCAL_TZ  # noqa: E402
from apps.snow.site import commun  # noqa: E402
from apps.snow.site.commun import type_connu  # noqa: E402
from apps.snow.site import apercu as A  # noqa: E402
from apps.snow.site import export_json as X  # noqa: E402
from apps.snow.site import fiabilite as XF  # noqa: E402
from apps.snow.site import modeles as XM  # noqa: E402
from apps.snow.site import observations as XO  # noqa: E402
from apps.snow.app.data import runsets as RS  # noqa: E402
from apps.snow.app.data.quality import quality_report  # noqa: E402
from apps.snow.app.pages import convergence as C  # noqa: E402
from apps.snow.app.pages import explore as E  # noqa: E402
from apps.snow.app.pages import meteofrance as MF  # noqa: E402

_CACHE = {}


def _export():
    """(bulletin, heure de Paris) sur les copies gelées, relu depuis le disque."""
    if not _CACHE:
        dernier = pd.read_parquet(db.SC.DB_ENS_PATH, columns=["run_date"])["run_date"].max()
        t = (dernier + pd.Timedelta(hours=8)).tz_localize("UTC")
        with tempfile.TemporaryDirectory() as d:
            X.ecrire({"prevision.json": X.construire(t)}, os.path.join(d, "donnees"))
            with open(os.path.join(d, "donnees", "prevision.json"), encoding="utf-8") as f:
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
        d = profil.daily[type_connu(profil.daily)]
        cols, lignes = B.creneaux_phase(d[pd.to_datetime(d["date"]) == pd.Timestamp(date)])
        assert coupe["colonnes"] == cols
        assert [[c["phase"] or "—" for c in li["cellules"]] for li in coupe["lignes"]] == \
            [[c["texte"] for c in cel] for _, cel in lignes]


def test_apercu_egal_aux_fonctions_de_la_vue_d_ensemble():
    x, heure = _export()
    a, t = x["apercu"], heure.tz_localize(None)
    sub, _ = latest_complete_run_sub(db.db_signature())
    up = logic.upcoming(sub, t)
    village, sommet = up[up["site"] == "village"], up[up["site"] == "sommet"]
    jours = {j["date"]: j for j in a["tendance"]["jours"]}
    types = W.ensemble_daily_weather_types(
        village, t, db.latest_mf_local_members(db.mf_local_signature()),
        db.latest_mf_regional_members(db.mf_regional_signature()))
    for r in types.daily.itertuples():
        j = jours[f"{r.date:%Y-%m-%d}"]
        assert (j["avec_regional"] is None) == (r.regional_model is None or pd.isna(r.regional_model))
        # Sans ensemble régional, les deux lectures sont la même.
        lu = j["avec_regional"] or j["type"]
        assert lu["parts"] == {c: round(getattr(r, c), 1) for c in W.CATEGORIES}
        assert lu["classes"] == r.n_classes
    cumuls = logic.daily_snowfall(sommet)
    affiches = set(logic.signal_neige_affichable(cumuls)["date"])
    for r in cumuls.itertuples():
        n = jours[f"{r.date:%Y-%m-%d}"]["neige"]
        assert (n["attendu"], n["p90"]) == (round(r.attendu, 2), round(r.P90, 2))
        assert n["affiche"] == (r.date in affiches)
    absents = latest_refresh_status(db.list_runs(db.db_signature()), db.db_signature())[2]
    assert (a["manquants"] or {}).get("modeles", []) == absents
    lpn = logic.lpn_series(village)
    assert a["tendance"]["lpn"]["mediane"] == [max(0, int(f"{v:.0f}")) for v in lpn["lpn"]]
    assert a["tendance"]["contexte"] == logic.contexte_synoptique(village, t)
    profil, _, _ = profil_maille_fine(db.load_hd(db.hd_signature()), db.mf_local_signature(), t)
    assert (a["h48"]["motif"] is None) == profil.available
    if profil.available:
        lus = [c["phase"] for h in a["h48"]["heures"] for c in h["cases"] if c]
        d = profil.daily.sort_values(["valid_time", "altitude_m"])
        assert lus == list(d["phase"].where(type_connu(d), "inconnu"))


def test_sans_iso_zero_le_type_est_inconnu_jamais_pluie():
    base = {"source": "Maille fine HD", "phase": "pluie", "precip_mm": 2.0, "pluie_mm": 2.0,
            "lpn_m": float("nan"), "altitude_m": W.SITE_VILLAGE_M, "t2m_c": -4.0}
    d = pd.DataFrame([base, base | {"lpn_m": 1500.0}, base | {"phase": "sec"},
                      base | {"source": "AROME-PI"}])
    d["valid_time"] = pd.Timestamp("2027-01-02 14:00")
    assert list(type_connu(d)) == [False, True, True, True]
    d.loc[~type_connu(d), ["phase", "pluie_mm"]] = "inconnu", float("nan")
    assert A._texte_heure(d.iloc[0]) == "2,0 mm d'eau, pluie ou neige"
    reserves = A._reserves(d)
    assert "Leurs 2,0 mm" in reserves[0] and "grésil" in reserves[1]
    assert A._reserves(d[d["phase"] == "sec"].assign(pluie_mm=0.0)) == []


def test_apercu_absences_et_signal_faible():
    assert A._tuile_lpn(None, None)["valeur"] == "—"
    assert A._tuile_lpn(pd.DataFrame({"valid_time": [pd.Timestamp("2027-01-01")], "lpn": [-300.0]}),
                        pd.Timestamp("2027-01-01"))["valeur"] == "0 m"
    assert A._tuile_temps(W.WeatherTypeResult(pd.DataFrame(), False), None)["valeur"] == "—"
    assert "absente" in A._message_neige(None, None, None)
    traces = pd.DataFrame({"date": [pd.Timestamp("2027-01-01")], "prob": [0.01],
                           "attendu": [0.02], "P90": [0.0], "n_membres": [100]})
    vide = pd.DataFrame(columns=["valid_time", "model", "member", "t2m"])
    assert "1,0 %" in A._message_neige(traces, vide, pd.Timestamp("2027-01-01"))
    assert A._tuile_neige(traces)["niveau"] == 0
    assert A.degres(-0.04) == "0,0" and A.degres(-2.24) == "−2,2" and A.degres(1.0) == "+1,0"


def test_etats_et_peremption():
    x, _ = _export()
    ens = x["blocs"][0]
    assert ens["origine"] == "git_gele"
    assert pd.Timestamp(ens["perime_le"]) - pd.Timestamp(ens["plus_ancienne"]) == \
        pd.Timedelta(hours=db.SC.PEREMPTION_ENS_H)
    assert pd.Timestamp(x["perime_le"]) - pd.Timestamp(x["genere_le"]) == pd.Timedelta(hours=6)


def test_sommeil_entre_deux_saisons():
    def dates(t):
        x = commun.sommeil(pd.Timestamp(t, tz="UTC"))
        assert x["reprise"] == "1er novembre"
        return x["debut"][:16], x["fin"][:16]
    ete_2027 = "2027-05-01T00:00", "2027-11-01T06:00"
    # Début de saison, dernier export d'avril, export manuel en été, veille de la reprise.
    for t in ("2026-11-01 01:05", "2026-12-31 19:00", "2027-04-30 23:05",
              "2027-05-01 01:00", "2027-07-14 12:00", "2027-10-31 23:59"):
        assert dates(t) == ete_2027, t
    assert dates("2027-11-01 01:05")[0] == "2028-05-01T00:00"
    assert _export()[0]["sommeil"]["reprise"] == "1er novembre", "présent dans l'en-tête des pages"


def test_sommeil_aux_memes_mois_que_le_cron():
    with open(os.path.join(_ROOT, ".github/workflows/site_neige.yml"), encoding="utf-8") as f:
        mois = re.search(r"- cron: '\S+ \S+ \S+ (\S+) \S+'", f.read())[1]
    lus = set()
    for p in mois.split(","):
        a, _, b = p.partition("-")
        lus |= set(range(int(a), int(b or a) + 1))
    assert lus == {*range(commun.MOIS_REPRISE, 13), *range(1, commun.MOIS_SOMMEIL)}


def test_bandeau_et_modeles_attendus_dans_le_navigateur():
    """Fonctions des pages exécutées par Node, à une heure figée."""
    if shutil.which("node") is None:
        return
    script = re.search(r"const manque = .*?;\n", _public("apercu.js"), re.S)[0]
    code = f"""
const {{enSommeil, depasse, liste}} = await import(process.argv[1]);
{script}
const d = {json.dumps({"sommeil": commun.sommeil(pd.Timestamp("2027-04-30 23:05", tz="UTC"))})};
const a = t => {{ Date.now = () => Date.parse(t); }};
const out = [];
for (const t of ["2027-04-30T23:59Z", "2027-07-01T00:00Z", "2027-11-01T05:00Z", "2027-11-01T07:00Z"]) {{ a(t); out.push(enSommeil(d)); }}
const m = {{modeles: ["ECMWF", "AIFS"], perime_le: "2027-01-01T06:00:00+00:00"}};
a("2027-01-01T05:00Z"); out.push(manque(m), manque({{...m, modeles: ["AIFS"]}}));
a("2027-01-01T07:00Z"); out.push(manque(m));
console.log(JSON.stringify(out));"""
    # Copie en .mjs : hors d'une page, Node prendrait commun.js pour du CommonJS.
    with tempfile.TemporaryDirectory() as t:
        module = os.path.join(t, "commun.mjs")
        with open(module, "w", encoding="utf-8") as f:
            f.write(_public("commun.js"))
        res = subprocess.run(["node", "--input-type=module", "-e", code, pathlib.Path(module).as_uri()],
                             capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert res.returncode == 0, res.stderr
    avant, ete, reprise, apres, attendus, attendu, absents = json.loads(res.stdout)
    assert avant is None and apres is None
    assert ete == reprise and ete.startswith("Site en sommeil jusqu’au 1er novembre")
    assert attendus == "ECMWF et AIFS ne sont pas encore reçus"
    assert attendu == "AIFS n’est pas encore reçu" and absents == "il manque ECMWF et AIFS"


def test_publication_de_toutes_les_pages_ou_aucune():
    def lus(d):
        return {n: json.load(open(os.path.join(d, n), encoding="utf-8"))
                for n in sorted(os.listdir(d))}
    avant = {"a.json": {"v": 1}, "b.json": {"v": 1}}
    vrai = os.replace
    with tempfile.TemporaryDirectory() as d:
        X.ecrire(avant, d)
        try:
            X.ecrire({"a.json": {"v": 2}, "b.json": {"v": float("nan")}}, d)
            raise AssertionError("NaN aurait dû être refusé")
        except ValueError:
            pass
        assert lus(d) == avant

        def bloque(source, cible):
            if cible.endswith("b.json"):
                raise PermissionError("fichier ouvert ailleurs")
            vrai(source, cible)
        os.replace = bloque
        try:
            X.ecrire({"a.json": {"v": 2}, "b.json": {"v": 2}, "c.json": {"v": 2}}, d)
            raise AssertionError("l'échec doit remonter")
        except PermissionError:
            pass
        finally:
            os.replace = vrai
        assert lus(d) == avant


def test_runs_sortis_supprimes_sans_perdre_la_garantie():
    def noms(d):
        return sorted(os.listdir(os.path.join(d, "runs")))
    vieux, neuf = "runs/2026010100.json", "runs/2026010106.json"
    vrai = os.remove
    with tempfile.TemporaryDirectory() as d:
        X.ecrire({vieux: b'{"v":1}', "runs/frais.json": b"{}", "a.json": {"v": 1}}, d)
        with open(os.path.join(d, "runs", "notes.json"), "w") as f:
            f.write("à moi")

        def bloque(chemin):
            if chemin.endswith("2026010100.json"):
                raise PermissionError("fichier ouvert ailleurs")
            vrai(chemin)
        os.remove = bloque
        try:
            X.ecrire({neuf: b"{}", "a.json": {"v": 2}}, d)
            raise AssertionError("l'échec doit remonter")
        except PermissionError:
            pass
        finally:
            os.remove = vrai
        assert noms(d) == ["2026010100.json", "frais.json", "notes.json"]
        assert json.load(open(os.path.join(d, "a.json"))) == {"v": 1}
        X.ecrire({"a.json": {"v": 3}}, d)
        assert "2026010100.json" in noms(d), "une publication sans run n'en supprime aucun"
        X.ecrire({neuf: b"{}", "a.json": {"v": 3}}, d)
        # Seuls les fichiers nommés par cycle partent ; le reste n'appartient pas à l'export.
        assert noms(d) == ["2026010106.json", "frais.json", "notes.json"]


def _modeles():
    if "m" not in _CACHE:
        _, heure = _export()
        pages = XM.construire_modeles(heure.tz_convert("UTC"))
        _CACHE["m"] = {n: json.loads(p if isinstance(p, bytes) else X.serialiser(p))
                       for n, p in pages.items()}, heure
    return _CACHE["m"]


def _egales(lues, attendues, decimales, quoi):
    """Liste du JSON contre série pandas alignée : mêmes trous, même arrondi."""
    assert len(lues) == len(attendues), quoi
    for a, b in zip(lues, attendues):
        assert (a is None) == bool(pd.isna(b)), quoi
        # La table de Streamlit est elle-même arrondie au centième.
        assert a is None or abs(a - b) <= 0.5 * 10 ** -decimales + 0.0051, (quoi, a, b)


def _run_egal_a_la_table(x, sub, sig):
    """Fichier d'un run contre la table d'export de la page Explorer un run."""
    avant = RS.previous_runs_sub(sig, sub)
    heures = [pd.Timestamp(h).tz_localize(None) for h in x["heures"]]
    vus = 0
    for site, variables in E._VARS.items():
        ici = sub[sub["site"] == site]
        prec = avant[avant["site"] == site] if not avant.empty else avant
        for var, *_ in variables:
            q = x["sites"][site][var]
            assert (q is None) == (not ici[var].notna().any())
            if q is None:
                continue
            table = E._export_table(ici, prec, var).set_index("valid_time").reindex(heures)
            dec = XM._DECIMALES[var]
            for cle, col, n in (("mediane", "Médiane", dec), ("p10", "P10", dec), ("p90", "P90", dec),
                                ("dispersion", "Spread", dec), ("membres", "n_membres", 0),
                                ("nb_modeles", "n_models", 0)):
                _egales(q[cle], table[col], n, (site, var, cle))
            for m in db.SC.ENS_LABELS:
                assert (m in q["modeles"]) == (f"{m} médiane" in table)
                for cle, col, n in (("mediane", "médiane", dec), ("controle", "contrôle", dec),
                                    ("membres", "n", 0), ("ecart", "Δ vs run préc.", dec)):
                    lu = q["modeles"].get(m, {}).get(cle)
                    assert (lu is not None) == (f"{m} {col}" in table), (m, cle)
                    if lu is not None:
                        _egales(lu, table[f"{m} {col}"], n, (site, var, m, cle))
                        vus += 1
    return vus


def test_modeles_runs_egaux_a_explorer_un_run():
    pages, _ = _modeles()
    sig, index = db.db_signature(), pages["modeles.json"]
    runs = db.list_runs(sig)
    assert [c["nom"] for c in index["cycles"]] == runs["label"].tolist()
    assert {c["fichier"] for c in index["cycles"] + index["choix"]} == set(pages) - {"modeles.json"}
    sous = [("runs/frais.json", RS.latest_run_sub(sig)),
            ("runs/plein.json", RS.latest_complete_run_sub(sig)[0])]
    # Le plus ancien (sans précédent), un du milieu et le plus récent.
    sous += [(index["cycles"][i]["fichier"], db.run_slice(sig, runs["run_date"].iloc[i]))
             for i in sorted({0, len(runs) // 2, len(runs) - 1})]
    assert sum(_run_egal_a_la_table(pages[nom], sub, sig) for nom, sub in sous) > 50


def test_modeles_maille_fine_egale_a_la_page():
    pages, _ = _modeles()
    mf, sig = pages["modeles.json"]["maille_fine"], db.mf_local_signature()
    # Un instant couvert par chaque run : celui du jeu gelé peut déjà être passé.
    vus = 0
    for m in XM._MF_DETERMINISTES:
        det = db.latest_mf_local_deterministic(sig, m)
        if det.empty:
            continue
        avant = pd.Timestamp(det["run_date"].max())
        x = XM._deterministe(sig, m, avant)
        for site, p in x["sites"].items():
            s = MF._deterministic_series(det, site, avant)
            assert [pd.Timestamp(h).tz_localize(None) for h in p["heures"]] == list(s["valid_time"])
            for cle, col in (("pluie", "pluie_mm"), ("neige", "neige_mm"), ("t2m", "t2m_c")):
                _egales(p[cle], s[col], 1, (m, site, cle))
            vus += 1
    assert vus or all(m["motif"] for m in mf["deterministes"])
    for e, membres in zip(mf["ensembles"], (db.latest_mf_local_members(sig),
                          db.latest_mf_regional_members(db.mf_regional_signature()))):
        assert (e["motif"] is None) == bool(e["sites"])
        for site, fenetres in e["sites"].items():
            dist = MF._member_windows(membres, site)
            table = MF._exceedance_table(dist)
            assert [[f["nom"], *f["probas"], f["membres"]] for f in fenetres] == table.values.tolist()
            for f in fenetres:
                assert pd.Timestamp(f["fin"]) - pd.Timestamp(f["debut"]) == pd.Timedelta(hours=24)
                assert f["valeurs"] == sorted(round(v, 1) for v in
                                              dist.loc[dist["window"] == f["nom"], "neige_cm"].dropna())


def _membres_fictifs(run_date, modeles, heures, valeur):
    """Lignes membres au village, deux membres par modèle."""
    vide = {c: float("nan") for c in db.SC.ENS_VAR_COLS}
    return pd.DataFrame([{**vide, "run_date": pd.Timestamp(run_date), "model": m, "member": k,
                          "site": "village", "valid_time": pd.Timestamp(h), "t850": valeur(i) + k}
                         for m, n in modeles.items() for k in (0, 1) for i, h in enumerate(heures[:n])])


def test_modeles_absences_ruptures_et_ecarts():
    h = pd.date_range("2027-01-10 01:00", periods=6, freq="h")
    historique = {}
    XM._run(_membres_fictifs("2027-01-10 01:00", {"GEFS": 4}, h, float), historique)
    x = XM._run(_membres_fictifs("2027-01-10 07:00", {"ECMWF": 3, "GEFS": 6}, h, lambda i: i + 2.0),
                historique, cycle_unique=pd.Timestamp("2027-01-10 07:00"))
    assert x["sites"]["village"]["t850"]["ruptures"] == [], "avant le départ, rien à signaler"
    x = XM._run(_membres_fictifs("2027-01-10 01:00", {"ECMWF": 3, "GEFS": 6}, h, lambda i: i + 2.0),
                {"GEFS": {pd.Timestamp("2027-01-09 19:00"): historique["GEFS"][pd.Timestamp("2027-01-10 01:00")]}},
                cycle_unique=pd.Timestamp("2027-01-10 07:00"))
    q = x["sites"]["village"]["t850"]
    assert x["sites"]["village"]["iso0"] is None, "variable absente, jamais zéro"
    assert q["modeles"]["ECMWF"]["mediane"] == [2.5, 3.5, 4.5, None, None, None]
    assert q["modeles"]["ECMWF"]["ecart"] is None
    assert q["modeles"]["GEFS"]["ecart"] == [2.0] * 4 + [None] * 2
    assert q["ruptures"] == [{"i": 3, "modeles": ["GEFS"]}]
    assert [(a["modele"], "pas attendu" in a["motif"]) for a in x["absents"]] == [("AIFS", False)]
    assert "pas attendu" in XM._absent("ECMWF", pd.Timestamp("2027-01-10 07:00"))["motif"]
    assert x["depart"] == 0


def test_modeles_changement_d_heure():
    # 31 octobre 2027 : 02:00 existe deux fois à Paris, les deux heures restent distinctes.
    h = ["2027-10-31 01:00", "2027-10-31 02:00", "2027-10-31 02:00", "2027-10-31 03:00"]
    x = XM._run(_membres_fictifs("2027-10-30 20:00", {"GEFS": 4}, h, float), {})
    assert x["sites"]["village"]["t850"]["mediane"] == [0.5, 1.5, 2.5, 3.5]
    assert [t[11:13] + t[-6:] for t in x["heures"]][1:3] == ["02+02:00", "02+01:00"]


def _observations():
    if "o" not in _CACHE:
        dernier = pd.read_parquet(db.SC.DB_OBS_PATH, columns=["valid_time"])["valid_time"].max()
        t = (dernier + pd.Timedelta(hours=1)).tz_localize("UTC")
        x = XO.construire_observations(t)
        _CACHE["o"] = json.loads(json.dumps(x, allow_nan=False)), t.tz_convert(LOCAL_TZ)
    return _CACHE["o"]


def test_observations_egales_aux_fonctions_de_la_page():
    x, t = _observations()
    sig = O.obs_signature()
    obs, naif = O.load_obs(sig), t.tz_localize(None)
    for st in x["stations"]:
        r = obs[obs["station_id"] == st["code"]].iloc[-1]
        assert pd.Timestamp(st["heure"]).tz_localize(None) == r["valid_time"]
        assert st["temperature"] == A.degres(r["t"])
        assert (pd.Timestamp(st["perime_le"]).tz_localize(None) < naif) == \
            OL.est_perimee(r["valid_time"], naif)
        for m, (col, _, _, facteur) in zip(st["mesures"], XO._MESURES):
            assert m["valeur"] == (None if pd.isna(r[col]) else f"{r[col] * facteur:.0f}")
            assert (m["motif"] is None) == (m["valeur"] is not None)
    f = O.obs_window(sig, db.SC.OBS_FENETRE_GRAPHE_H)
    h = x["historique"]
    for col, cle, dec in (("t", "t", 1), ("hneige", "neige", 0)):
        for code in db.SC.OBS_STATION_IDS:
            attendu = f[f["station_id"] == code].dropna(subset=[col])
            lu = {pd.Timestamp(i).tz_localize(None): v
                  for i, v in zip(h["heures"], h[cle].get(code, [])) if v is not None}
            assert lu == dict(zip(attendu["valid_time"], attendu[col].astype(float).round(dec)))
    assert (h["motif_neige"] is None) == bool(h["neige"])
    jours = OL.txtn_jours_complets(O.daily_txtn_obs(sig), now=naif)
    lus = {(li["date"], c): v for li in x["journees"]["lignes"]
           for c, v in li["cases"].items() if v}
    assert lus == {(f"{r.date:%Y-%m-%d}", r.station_id): {"tx": A.degres(r.tx), "tn": A.degres(r.tn)}
                   for r in jours.dropna(subset=["tx", "tn"]).itertuples()}
    assert len(x["journees"]["lignes"]) == jours["date"].nunique() > 0


def _obs(heure, **temperatures):
    """Relevés d'une heure ; clé = « s » + identifiant de station."""
    vide = {c: float("nan") for c in db.SC.OBS_VAR_COLS}
    return pd.DataFrame([{**vide, "valid_time": pd.Timestamp(heure), "station_id": k[1:],
                          "station_nom": db.SC.OBS_NOM_BY_ID[k[1:]], "t": v}
                         for k, v in temperatures.items()])


def test_observations_absentes_ou_decalees():
    a, b = "2027-01-10 11:00", "2027-01-10 12:00"
    obs = pd.concat([_obs(a, s74182001=4.0, s74236002=-2.0, s74056006=-15.0),
                     _obs(b, s74182001=5.0)], ignore_index=True)
    obs.loc[0, "humidite"] = 80.0
    st = XO._station(db.SC.OBS_STATION_BY_ID["74182001"], 5, obs)
    # L'humidité de 11 h ne passe pas sous l'heure de 12 h.
    assert st["temperature"] == "+5,0" and st["heure"].startswith("2027-01-10T12")
    assert [m["valeur"] for m in st["mesures"]] == [None] * 4
    assert st["mesures"][3]["motif"] == "absente du dernier relevé"
    assert st["mesures"][0]["motif"] == "non fournie par cette station"
    assert XO._station(db.SC.OBS_STATION_BY_ID["74056001"], 4, obs)["heure"] is None
    # Une station en avance d'une heure ne se compare pas aux autres.
    s = XO._signaux(obs)
    assert s["heure"].startswith("2027-01-10T11")
    assert s["iso0"]["altitude"] == OL.iso0_observee(obs.iloc[:3])
    assert "Annecy" in s["iso0"]["detail"] and "Arbois" in s["iso0"]["detail"]
    assert XO._signaux(obs.iloc[3:])["iso0"]["valeur"] == "—"
    gel = XO._signaux(_obs(a, s74182001=-6.0, s74056001=-8.0, s74236002=-3.0))
    assert gel["iso0"]["valeur"] == "Sous 458 m" and gel["gradient"]["inversion"]
    assert gel["gradient"]["valeur"].startswith("−2,2")
    assert XO._signaux(_obs(a, s74182001=1.0, s74056006=2.0))["iso0"]["valeur"] == "Au-dessus de 3 842 m"
    assert XO._signaux(_obs(a, s74182001=-1.0, s74236002=2.0))["iso0"]["valeur"] == "—"


def test_observations_trou_et_changement_d_heure():
    # 31 octobre 2027 : deux relevés portent 02:00 à Paris ; 04:00 manque.
    obs = pd.concat([_obs(f"2027-10-31 {h}", s74083002=v) for h, v in
                     (("01:00", 1.0), ("02:00", 2.0), ("02:00", 2.5), ("03:00", 3.0), ("05:00", 5.0))],
                    ignore_index=True)
    fenetre = XO.obs_window
    XO.obs_window = lambda sig, heures: obs
    try:
        h = XO._historique(None, obs)
    finally:
        XO.obs_window = fenetre
    assert h["t"]["74083002"] == [1.0, 2.0, 2.5, 3.0, None, 5.0]
    assert [t[11:13] + t[-6:] for t in h["heures"]][1:3] == ["02+02:00", "02+01:00"]
    assert "31 octobre 2027" in h["motif_neige"]


def _fiabilite():
    if "f" not in _CACHE:
        # Moyennes d'ensemble plus anciennes que les membres gelés : leur propre instant.
        dernier = db.mean_db(db.db_signature())["run_date"].max()
        t = db.utc_cycle(dernier) + pd.Timedelta(hours=8)
        _CACHE["f"] = json.loads(X.serialiser(XF.construire_fiabilite(t))), t
    return _CACHE["f"]


def _valeurs(x, s):
    """Série exportée {debut, valeurs} → série pandas sur l'axe commun, sans les trous."""
    heures = pd.to_datetime(x["convergence"]["heures"], utc=True)[s["debut"]:][:len(s["valeurs"])]
    return pd.Series(s["valeurs"], index=heures, dtype=float).dropna()


def _utc_index(piv):
    return piv.set_axis(piv.index.tz_localize(LOCAL_TZ).tz_convert("UTC"))


def test_fiabilite_convergence_egale_a_la_page():
    """Chaque modèle et variable, pour 2 runs et pour le maximum."""
    x, t = _fiabilite()
    sig, vus = db.db_signature(), 0
    for v, (col, site, *_) in zip(x["convergence"]["variables"], C._VARS):
        for m in db.SC.ENS_LABELS:
            runs = x["convergence"]["runs"].get(m, [])
            for n in {min(2, len(runs)), len(runs)} - {0}:
                sub = RS.mean_runs(sig, m, n)
                piv = C._runs_pivot(sub, site, col)
                assert (piv is None) == (m not in v["jeux"])
                if piv is None:
                    continue
                j = v["jeux"][m]
                series = [s for s in j["series"] if s["run"] >= len(runs) - n]
                assert len(series) == len(piv.columns)
                piv = _utc_index(piv)
                for s, rd in zip(series, sorted(piv.columns)):
                    lu, attendu = _valeurs(x, s), piv[rd].dropna()
                    assert lu.index.equals(attendu.index.as_unit(lu.index.unit))
                    assert (lu - attendu.to_numpy()).abs().max() <= 0.5 * 10 ** -v["decimales"] + 1e-6
                    vus += len(lu)
                revisions = [r for r in j["revisions"] if r["avant"] >= len(runs) - n]
                avenir = piv[piv.index >= t]
                for r in revisions:
                    a, b = (pd.Timestamp(runs[r[k]]["date"]).tz_localize(None) for k in ("avant", "apres"))
                    d = avenir[[a, b]].dropna()
                    d = d[b] - d[a]
                    assert (r["ecart"], r["biais"], r["echeances"]) == \
                        (round(d.abs().mean(), 2), round(d.mean(), 2) + 0.0, len(d))
    assert vus > 500


def _moyennes(valeurs, col="t850"):
    """{(run, famille): série horaire} → lignes du flux des moyennes, au village."""
    return pd.DataFrame([{"run_date": pd.Timestamp(r), "model": f"{m}_MEAN", "site": "village",
                          "valid_time": h, col: v}
                         for (r, m), s in valeurs.items() for h, v in s.items()])


def test_fiabilite_heures_communes_et_composition():
    h = pd.date_range("2027-01-10 00:00", periods=12, freq="h")
    r = ["2027-01-09 01:00", "2027-01-09 07:00"]
    plein = pd.Series(range(12), index=h, dtype=float)
    # Consensus : AIFS s'arrête à 6 h, la moyenne ne doit pas glisser vers GEFS seul.
    sub = _moyennes({(r[0], "GEFS"): plein, (r[0], "AIFS"): plein + 2,
                     (r[1], "GEFS"): plein, (r[1], "AIFS"): plein[:6] + 2})
    consensus, _, haut, communs = XF._consensus(sub, "village", "t850")
    assert XF._familles(communs) == ["AIFS", "GEFS"]
    assert consensus[pd.Timestamp(r[1])].dropna().tolist() == [1, 2, 3, 4, 5, 6]
    assert haut[pd.Timestamp(r[1])].notna().sum() == 6
    # Révision : deux runs identiques, l'un plus court de 3 h, n'ont rien changé.
    piv = pd.DataFrame({pd.Timestamp(r[0]): plein[:9], pd.Timestamp(r[1]): plein})
    piv = _utc_index(piv)
    j = XF._jeu(piv, {c: i for i, c in enumerate(piv.columns)}, piv.index, 1, piv.index[0])
    x, = j["revisions"]
    assert (x["ecart"], x["biais"], x["echeances"], x["intervalle_h"]) == (0, 0, 9, 6)
    assert x["carte"] == [0, 0] and [e[11:16] for e in j["echeances"]] == ["00:00", "06:00"]
    assert (C._revision_pivot(piv.tz_localize(None), now=pd.Timestamp("2027-01-09")) != 0).any(axis=None), \
        "le calcul sur heures dépareillées simule bien une révision"


def test_fiabilite_controle_egal_a_la_page():
    x, t = _fiabilite()
    sig, k = db.db_signature(), x["controle"]
    synthese, historique, anomalies = quality_report(
        db.mean_spread_db(sig), now_utc=t, portees=RS.portees_membres(sig),
        lire=lambda run_date, model: db.run_slice(sig, run_date, model))
    assert [(f["completude"], f["fraicheur"], f["publication"]) for f in k["flux"]] == \
        list(synthese[["Complétude", "Fraîcheur empirique", "Publication"]].itertuples(index=False, name=None))
    assert len(k["anomalies"]) == len(anomalies)
    assert k["manquants"] + k["en_attente"] == (anomalies["Type"] == "cycle manquant").sum() <= k["attendus"]
    affiches = historique.head(6 * 4 * db.SC.RUN_QUALITY_LOOKBACK_DAYS)
    cases = {(li["cycle"], i): c for li in k["lignes"] for i, c in enumerate(li["cases"])}
    labels = db.SC.ENS_LABELS + db.SC.MEAN_LABELS
    for r in affiches.itertuples():
        etat, portee = cases[(f"{r.run_utc:%d/%m %HZ}", labels.index(r.model))]
        assert (etat == "partiel") == (not r.complete) and portee == f"{r.reach_h / 24:.1f}".replace(".", ",")
        assert (etat == "hors_cycle") == bool(r.complete and r.run_utc.hour
                                              not in db.SC.EXPECTED_CYCLES_BY_LABEL[r.model])
    for (_, i), (etat, _) in cases.items():
        assert etat != "non_attendu" or labels[i].startswith("ECMWF"), "seul ECMWF a des cycles non attendus"


def _refuse(t, construire=X.construire):
    try:
        construire(t)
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
        assert "observations" in _refuse(_observations()[1], XO.construire_observations)
        assert "ensemble" in _refuse(_export()[1], XM.construire_modeles)
        assert "moyennes" in _refuse(_fiabilite()[1], XF.construire_fiabilite)
    finally:
        store.store_active, store.get_store = actif, magasin


def _public(nom):
    with open(os.path.join(_ROOT, "apps/snow/site/public", nom), encoding="utf-8") as f:
        return f.read()


def test_schema_identique_dans_les_pages():
    for script, schema in (("prevision.js", X.SCHEMA), ("observations.js", XO.SCHEMA),
                           ("modeles.js", XM.SCHEMA), ("fiabilite.js", XF.SCHEMA)):
        assert int(re.search(r"const SCHEMA = (\d+);", _public(script))[1]) == schema


def test_pages_et_scripts_coherents():
    """Tout identifiant visé par un script existe, et toute page annoncée aussi."""
    for page, scripts in (("index.html", ("apercu.js", "prevision.js")),
                          ("observations.html", ("observations.js",)),
                          ("modeles.html", ("modeles.js",)),
                          ("fiabilite.html", ("fiabilite.js",))):
        ids = set(re.findall(r'id="([\w-]+)"', _public(page)))
        vises = set(re.findall(r'\$\("([\w-]+)"\)', "".join(map(_public, (*scripts, "commun.js")))))
        assert vises and not vises - ids, (page, vises - ids)
    annoncees = re.findall(r'href: "([^"]+)", prete: true', _public("commun.js"))
    assert {"observations.html", "modeles.html", "fiabilite.html"} <= set(annoncees)
    for href in annoncees:
        assert _public("index.html" if href == "./" else href), href


if __name__ == "__main__":
    for nom, f in list(globals().items()):
        if nom.startswith("test_") and callable(f):
            f()
            print("ok", nom)
    print("Tous les tests du site statique neige passent.")
