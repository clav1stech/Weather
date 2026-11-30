# -*- coding: utf-8 -*-
"""Probabilité affichée du bulletin neige (logic.proba_ponderee) et teinte des
cases (logic.niveau_proba). Exécutable sans pytest :
`python tests/test_snow_bulletin.py`."""

import os
import sys
from math import isclose

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)

from apps.snow.app.domains.neige import logic  # noqa: E402


def _pm(**modeles):
    return {m: {"total": t, "classables": c, "oui": o}
            for m, (t, c, o) in modeles.items()}


def test_reponderation_par_modele_et_non_part_brute():
    # 51 membres ECMWF tous « oui », 31 GEFS tous « non » : la part brute
    # poolée vaudrait 51/82 ; à J0 GEFS ne pèse que 0,15 / (0,425 + 0,15).
    p = logic.proba_ponderee(_pm(ECMWF=(51, 51, 51), GEFS=(31, 31, 0)), 0)
    assert isclose(p, 0.425 / 0.575)
    assert not isclose(p, 51 / 82)


def test_modele_sans_membre_classable_ecarte():
    pm = _pm(ECMWF=(51, 51, 10), AIFS=(51, 0, 0))
    assert isclose(logic.proba_ponderee(pm, 0), 10 / 51)


def test_rien_de_classable_donne_none_jamais_zero():
    assert logic.proba_ponderee(_pm(ECMWF=(51, 0, 0)), 0) is None
    assert logic.proba_ponderee({}, 0) is None
    assert logic.proba_ponderee(_pm(ECMWF=(51, 51, 0)), 0) == 0.0


def test_regional_seul():
    assert isclose(logic.proba_ponderee(_pm(**{"PE-AROME": (25, 25, 5)}), 1), 0.2)


def test_niveau_proba():
    assert [logic.niveau_proba(p) for p in (None, 0.0, 0.19, 0.2, 0.5, 0.8, 1.0)] \
        == [0, 0, 0, 1, 2, 3, 3]


if __name__ == "__main__":
    for nom, f in list(globals().items()):
        if nom.startswith("test_") and callable(f):
            f()
            print("ok", nom)
    print("Tous les tests du bulletin neige passent.")
