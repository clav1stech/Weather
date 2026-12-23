# -*- coding: utf-8 -*-
"""Rendu de la page « Bulletin neige » (domains/neige/bulletin.py).

Créneaux de phase par altitude (fonction pure) et cas dégradés rendus via
AppTest sur des contrats SYNTHÉTIQUES (aucune lecture des parquets) : contrat
vide, tous blocs absents, ensemble + maille fine présents lus depuis la copie
git gelée. Exécutable sans pytest : `python tests/test_snow_bulletin_ui.py`."""

import os
import re
import sys
import textwrap

import pandas as pd

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)

from streamlit.testing.v1 import AppTest  # noqa: E402

from apps.snow.app.domains.neige.bulletin import (  # noqa: E402
    _etat_donnees, creneaux_phase)


def test_etat_donnees_run_gele_hors_portee():
    """Des runs qui ne couvrent plus aucun jour gardent leur origine et leur âge."""
    from apps.snow.app.domains.neige import contrat as K
    runs = {"ECMWF": pd.Timestamp("2026-07-21 02:00")}
    now = pd.Timestamp("2027-01-10 12:00", tz=K.LOCAL_TZ)
    aucun = pd.DataFrame(columns=["model", "classable", "oui", "heures"])
    ligne = K._ligne({}, aucun, {"ECMWF": 50}, 24,
                     [("ECMWF", K._paris(runs["ECMWF"]), "git_gele")],
                     K._fraicheur(list(runs.values()), now, 18), "git_gele",
                     "hors portée des runs")
    assert ligne["proba"] is None
    texte, niveau = _etat_donnees(pd.DataFrame([ligne]))
    assert "données périmées" in texte and "copie git gelée" in texte
    assert niveau == "warn"


def test_creneaux_phase():
    # Valeur à t = cumul de ]t − 1 h, t] : la journée va de 01:00 à 00:00.
    heures = pd.date_range("2027-01-10 01:00", periods=18, freq="h")
    phases = ["sec"] * 6 + ["neige", "pluie"] + ["sec"] * 4 + ["pluie"] * 6
    profil = pd.DataFrame({
        "valid_time": heures, "altitude_m": 1300, "phase": phases,
        "neige_cm": [1.0 if p == "neige" else float("nan") for p in phases],
        "pluie_mm": [0.5 if p == "pluie" else float("nan") for p in phases]})
    colonnes, lignes = creneaux_phase(profil)
    assert colonnes == ["00 h", "06 h", "12 h", "18 h"]
    (libelle, cellules), = lignes
    assert libelle == "1 300 m"
    assert [c["texte"] for c in cellules] == ["Sec", "Mixte", "Pluie", "—"]
    # Sec = neutre (sans teinte) ; sans heure = vide, jamais « Sec ».
    assert cellules[0]["couleur"] is None and not cellules[0].get("vide")
    assert cellules[3]["vide"] is True
    assert "neige 1,0 cm · pluie 0,5 mm · 6 h" in cellules[1]["aide"]


# Script AppTest : le scénario arrive par variable d'environnement, les
# lectures de la page sont remplacées par des fonctions pures sur jeux
# synthétiques (le contrat reçoit l'heure pleine calculée par la page).
_SCRIPT = textwrap.dedent(f"""
    import os, sys
    sys.path.insert(0, {_ROOT!r})
    sys.path.insert(0, {os.path.join(_ROOT, "tests")!r})
    import pandas as pd
    from apps.snow.app.domains.neige import bulletin, contrat as K
    from apps.snow.app.domains.neige.revisions import series_revisions
    from apps.snow.app.domains.neige.weather_type import VerticalProfileResult
    from test_snow_contrat import _hd, _membres

    scen = os.environ["BULLETIN_SCENARIO"]
    debut = (pd.Timestamp.now(tz="UTC").floor("D") - pd.Timedelta(days=1)).tz_localize(None)
    agg = K.agregat_membres_jour(_membres(str(debut), 24 * 5, precip=0.3))
    hd = _hd(str(debut), 24 * 3)
    if scen == "git_gele":
        agg.attrs["origine"] = hd.attrs["origine"] = "git_gele"
    def faux_contrat(se, sh, sl, sr, heure):
        if scen == "vide":
            return pd.DataFrame(columns=K.COLONNES)
        if scen == "absent":
            return K.contrat_evenements(None, None, None, None, now=heure)
        return K.contrat_evenements(agg, hd, None, None, now=heure)
    bulletin.contrat = faux_contrat
    bulletin.revisions = lambda sig, site, evts, jour: series_revisions(
        None if scen == "absent" else agg, site, evts, jour)
    bulletin.load_hd = lambda sig: None
    bulletin.profil_maille_fine = lambda hd, sig, now: (
        VerticalProfileResult(pd.DataFrame(), False, "Flux HD indisponible."),
        None, None)
    bulletin.page_bulletin(None, ("sig",))
""")


def _rendu(scenario):
    os.environ["BULLETIN_SCENARIO"] = scenario
    at = AppTest.from_string(_SCRIPT, default_timeout=120)
    at.run()
    assert not at.exception, (scenario, at.exception[0].value)
    return at, "\n".join(m.value for m in at.markdown)


def test_contrat_vide_etat_vide():
    at, html = _rendu("vide")
    assert "Aucune ligne de bulletin pour ce lieu" in html
    assert "wx-cal" not in html


def test_tous_blocs_absents_sans_exception():
    at, html = _rendu("absent")
    assert "Aucun run d&#x27;ensemble ne couvre ces jours." in html
    # Proba None → « — », jamais 0 % ; motif d'absence repris.
    assert not re.search(r'wx-cal-main">0 %', html)
    assert 'wx-cal-main">—' in html and "absent : " in html
    assert "Historique insuffisant" in html and "Flux HD indisponible." in html
    for site in ("village", "sommet"):
        at.segmented_control(key="bulletin_site").set_value(site)
        at.segmented_control(key="bulletin_horizon").set_value(15).run()
        assert not at.exception, (site, at.exception)
        assert len(at.dataframe[0].value.columns) == 15


def test_git_gele_signale_et_tableau_egal_aux_cases():
    at, html = _rendu("git_gele")
    assert "⎇ copie git gelée" in html and "⎇" in html
    cases = dict(re.findall(r'wx-cal-date">([^<]+)</div><div class="wx-cal-main">([^<]+)<', html))
    table = at.dataframe[0].value
    assert {c: table.loc["Scénario neigeux", c] for c in table.columns} == cases
    # Changer de date met à jour le jour marqué de la grille.
    jours = at.pills(key="bulletin_date").options
    at.pills(key="bulletin_date").set_value(at.pills(key="bulletin_date").value
                                            + pd.Timedelta(days=1)).run()
    assert not at.exception
    actif = re.search(r'wx-cal-active"[^>]*><div class="wx-cal-date">([^<]+)<',
                      "\n".join(m.value for m in at.markdown)).group(1)
    assert actif == jours[1]


if __name__ == "__main__":
    for nom, f in list(globals().items()):
        if nom.startswith("test_") and callable(f):
            f()
            print("ok", nom)
    print("Tous les tests de rendu du bulletin neige passent.")
