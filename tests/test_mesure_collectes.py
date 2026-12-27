# -*- coding: utf-8 -*-
"""Mesure des collectes : calculs purs et lecture seule. Aucun réseau."""

import datetime as dt
import os
import sys

import pytest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)

from tools import mesure_collectes as M  # noqa: E402

DEBUT = dt.datetime(2026, 12, 20, tzinfo=dt.timezone.utc)
FIN = DEBUT + dt.timedelta(days=7)


def _job(h, conclusion="success", ident=1, minute=0):
    t = DEBUT + dt.timedelta(hours=h, minutes=minute)
    return {"id": ident, "name": "x", "status": "completed", "conclusion": conclusion,
            "started_at": t.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "completed_at": (t + dt.timedelta(minutes=1)).strftime("%Y-%m-%dT%H:%M:%SZ")}


def test_prevu_sur_sept_jours():
    with open(os.path.join(_ROOT, ".github", "workflows", M.WORKFLOW), encoding="utf-8") as fh:
        crons = M.crons_par_job(fh.read())
    prevus = {j: len(M.creneaux(c, DEBUT, FIN)) for j, c in crons.items()}
    assert prevus == {
        "fetch-api": 84, "fetch-t2m-hd": 84, "fetch-snow": 84,
        "fetch-observations": 168, "fetch-snow-obs": 168, "fetch-vintages": 168,
        "fetch-observations-6m": 672}


def test_cron_inconnu_refuse():
    with pytest.raises(ValueError):
        M.creneaux("0 3 * * 1", DEBUT, FIN)


def test_bilan_compte_et_mesure_le_trou():
    fin = DEBUT + dt.timedelta(hours=10)
    prevus = M.creneaux("0 */2 * * *", DEBUT, fin)
    jobs = [_job(0, minute=5), _job(1), _job(2, "failure"), _job(3, "skipped"),
            _job(4, "cancelled"), _job(8, minute=5)]
    b = M.bilan_flux(prevus, jobs, DEBUT, fin)
    assert (b["prevus"], b["executes"], b["succes"]) == (5, 4, 3)
    # Deux succès dans le même créneau n'en servent qu'un.
    assert b["servis"] == 2
    assert (b["echecs"], b["annules"]) == (1, 1)
    assert b["trou_max_h"] == 7.1


def test_aucun_succes_trou_egal_a_la_fenetre():
    assert M.bilan_flux([DEBUT], [], DEBUT, FIN)["trou_max_h"] == 168.0


def test_job_en_cours_ni_succes_ni_echec():
    job = {**_job(1), "conclusion": None, "completed_at": None}
    b = M.bilan_flux([DEBUT], [job], DEBUT, FIN)
    assert (b["en_cours"], b["succes"], b["echecs"]) == (1, 0, 0)


def test_jobs_verts_au_miroir_en_echec_signales():
    journaux = {1: "✅ Base\n   ⚠️  miroir store échoué (git intact) : x", 2: "ok", 3: None}
    b = M.bilan_flux([DEBUT], [_job(1)], DEBUT, FIN, journaux)
    assert (b["miroir_ko"], b["journaux_illisibles"]) == (1, 1)


def test_script_recopie_dans_le_journal_ignore():
    script = 'echo "⚠️ Flux en échec :$FAILED — les autres"'
    reel = "⚠️ Flux en échec : PE-ARPEGE — les autres"
    b = M.bilan_flux([DEBUT], [_job(1)], DEBUT, FIN, {1: script, 2: script + "\n" + reel})
    assert b["partiels"] == 1


def test_lecture_seule(monkeypatch):
    """Tout passe par un GET explicite : `gh api -f` serait sinon un POST."""
    vus = []

    def faux_run(cmd, **_):
        vus.append(cmd)
        return M.subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
    monkeypatch.setattr(M.subprocess, "run", faux_run)
    M.mesurer(DEBUT, FIN)
    assert len(vus) == 7
    assert all(cmd[:4] == ["gh", "api", "--method", "GET"] for cmd in vus)


@pytest.mark.parametrize("option_connue", [True, False])
def test_journal_lu_quelle_que_soit_la_version_de_gh(monkeypatch, option_connue):
    def faux_run(cmd, **_):
        ok = ("--allow-escape-sequences" in cmd) == option_connue
        return M.subprocess.CompletedProcess(cmd, 0 if ok else 1, stdout="journal", stderr="x")
    monkeypatch.setattr(M.subprocess, "run", faux_run)
    assert M._lire_journal(1) == "journal"
