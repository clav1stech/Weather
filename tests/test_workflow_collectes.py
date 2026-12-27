# -*- coding: utf-8 -*-
"""Garde-fous du workflow de collecte : une exécution à la fois par flux.

Lecture textuelle du YAML (PyYAML n'est pas une dépendance du projet)."""

import os
import re

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_WF = os.path.join(_ROOT, ".github", "workflows", "run_forecast.yml")

FLUX_PAR_JOB = {
    "fetch-api": "api", "fetch-t2m-hd": "t2m", "fetch-observations": "obs",
    "fetch-observations-6m": "obs6m", "fetch-vintages": "vintages",
    "fetch-snow": "snow", "fetch-snow-obs": "snow-obs",
}


def _jobs():
    with open(_WF, encoding="utf-8") as fh:
        corps = fh.read().split("\njobs:\n", 1)[1]
    morceaux = re.split(r"(?m)^  ([a-z0-9-]+):\n", corps)
    return dict(zip(morceaux[1::2], morceaux[2::2]))


def test_un_groupe_propre_a_chaque_flux():
    jobs = _jobs()
    for job, flux in FLUX_PAR_JOB.items():
        assert re.search(rf"(?m)^      group: collecte-{flux}$", jobs[job]), job
        assert "cancel-in-progress: false" in jobs[job], job


def test_push_git_garde_son_groupe():
    jobs = _jobs()
    porteurs = {j for j, c in jobs.items() if "group: weather-data-push" in c}
    assert porteurs == {"scrape-legacy", "rollover-canicule"}


def test_file_d_attente_sur_la_neige_seule():
    jobs = _jobs()
    assert {j for j, c in jobs.items()
            if re.search(r"(?m)^      queue: max$", c)} == {"fetch-snow"}
    # Les cibles partielles passent par le même job, donc par le même groupe.
    for cible in ("snow", "snow-ensemble", "snow-hd"):
        assert f"target == '{cible}'" in jobs["fetch-snow"]


def test_aucun_ecrasement_direct_du_magasin():
    """`gh release upload --clobber` supprime l'original avant l'envoi."""
    fautifs = []
    for base, dossiers, fichiers in os.walk(_ROOT):
        dossiers[:] = [d for d in dossiers if d not in
                       {".git", ".venv", "__pycache__", "tests", "Export", "node_modules"}]
        for f in fichiers:
            if f.endswith((".py", ".yml", ".sh")):
                with open(os.path.join(base, f), encoding="utf-8", errors="replace") as fh:
                    texte = fh.read()
                if re.search(r"release\W+upload[^\n]*(\n[^\n]*)?[\"' ]--clobber", texte):
                    fautifs.append(f)
    assert fautifs == []


def test_sauvegarde_hors_des_groupes_de_collecte():
    job = _jobs()["sauvegarde-magasin"]
    assert "group: sauvegarde-magasin" in job
    assert "target == 'all'" not in job


def test_aucun_job_de_collecte_sans_delai_max():
    jobs = _jobs()
    for job in FLUX_PAR_JOB:
        delai = int(re.search(r"(?m)^    timeout-minutes: (\d+)$", jobs[job])[1])
        assert delai >= 30, job
