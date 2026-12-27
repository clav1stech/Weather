# -*- coding: utf-8 -*-
"""Collectes prévues et exécutées par flux, sur N jours — LECTURE SEULE via `gh`.

    python tools/mesure_collectes.py --jours 7
    python tools/mesure_collectes.py --jours 7 --fin 2026-12-27   # du 20 au 26/12
    python tools/mesure_collectes.py --jours 7 --json > avant.json

Le prévu vient des crons de run_forecast.yml, l'exécuté des jobs réels (un run
n'indique pas quel flux il a lancé). Colonnes :
  • servis : créneaux suivis d'un succès avant le créneau suivant. C'est la mesure
    à comparer avant et après : un doublon cron + worker ne la gonfle pas ;
  • trou max : plus long intervalle sans succès, bords de la fenêtre compris ;
  • miroir KO : jobs VERTS dont le journal contient « miroir store échoué » ;
  • partiels : jobs neige verts dont au moins un flux a échoué.
"""

import argparse
import concurrent.futures
import datetime as dt
import json
import os
import re
import subprocess
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)

import config as C  # noqa: E402

WORKFLOW = "run_forecast.yml"
DEPOT = f"{C.GITHUB_DISPATCH_OWNER}/{C.GITHUB_DISPATCH_REPO}"
UTC = dt.timezone.utc
PARALLELE = 12  # loin de la limite GitHub de 100 requêtes simultanées
MIROIR_KO = "miroir store échoué"
# Le journal recopie aussi le script du job : « :$FAILED » n'est pas un échec.
PARTIEL = re.compile(r"Flux en échec :(?!\$)")


# --------------------------------------------------------------------------- #
#  Prévu
# --------------------------------------------------------------------------- #
def crons_par_job(yaml):
    """{job: cron} d'après la condition `github.event.schedule` de chaque job."""
    corps = yaml.replace("\r\n", "\n").split("\njobs:\n", 1)[1]
    morceaux = re.split(r"(?m)^  ([a-z0-9-]+):\n", corps)
    crons = {}
    for job, bloc in zip(morceaux[1::2], morceaux[2::2]):
        trouve = re.search(r"github\.event\.schedule == '([^']+)'", bloc)
        if trouve and job.startswith("fetch-"):
            crons[job] = trouve[1]
    return crons


def creneaux(cron, debut, fin):
    """Instants prévus dans [debut, fin[ — formes « m[,m] * » et « m[,m] */n »."""
    minutes, heures, *reste = cron.split()
    if reste != ["*", "*", "*"] or not re.fullmatch(r"\*(/\d+)?", heures):
        raise ValueError(f"cron non pris en charge : {cron}")
    pas = int(heures[2:] or 1)
    heure = debut.replace(minute=0, second=0, microsecond=0)
    out = []
    while heure < fin:
        if heure.hour % pas == 0:
            out += [heure.replace(minute=m) for m in sorted(map(int, minutes.split(",")))]
        heure += dt.timedelta(hours=1)
    return [c for c in out if debut <= c < fin]


# --------------------------------------------------------------------------- #
#  Exécuté
# --------------------------------------------------------------------------- #
def _gh_api(*args):
    """GET `gh api`, lève avec le motif de gh en cas d'échec."""
    res = subprocess.run(["gh", "api", "--method", "GET", *args], text=True,
                         capture_output=True, encoding="utf-8", errors="replace")
    if res.returncode != 0:
        raise RuntimeError(f"gh api {args[0]} : {res.stderr.strip()[:200]}")
    return res.stdout


def _lire_runs(debut, fin):
    """Runs créés dans la fenêtre, jour par jour (GitHub plafonne à 1 000 résultats)."""
    bornes, jour = [], debut
    while jour < fin:
        suivant = min(jour + dt.timedelta(days=1), fin)
        bornes.append((jour, suivant - dt.timedelta(seconds=1)))
        jour = suivant

    def un_jour(b):
        return _gh_api(
            f"repos/{DEPOT}/actions/workflows/{WORKFLOW}/runs", "--paginate",
            "-f", "per_page=100", "-f", f"created={b[0]:%Y-%m-%dT%H:%M:%SZ}..{b[1]:%Y-%m-%dT%H:%M:%SZ}",
            "-q", ".workflow_runs[].id").split()
    with concurrent.futures.ThreadPoolExecutor(PARALLELE) as pool:
        return sorted({i for lot in pool.map(un_jour, bornes) for i in lot})


def _lire_jobs(run_id):
    sortie = _gh_api(
        f"repos/{DEPOT}/actions/runs/{run_id}/jobs", "-f", "per_page=100", "-q",
        ".jobs[] | {id, name, status, conclusion, started_at, completed_at} | @json")
    return [json.loads(ligne) for ligne in sortie.splitlines() if ligne]


def _lire_journal(job_id):
    """Journal d'un job, None s'il n'est plus disponible."""
    # gh récent refuse un journal coloré sans l'option, gh ancien ne la connaît pas.
    for option in (["--allow-escape-sequences"], []):
        try:
            return _gh_api(f"repos/{DEPOT}/actions/jobs/{job_id}/logs", *option)
        except RuntimeError:
            continue
    return None


def _instant(texte):
    return dt.datetime.fromisoformat(texte.replace("Z", "+00:00"))


# --------------------------------------------------------------------------- #
#  Bilan
# --------------------------------------------------------------------------- #
def bilan_flux(prevus, jobs, debut, fin, journaux=None):
    """Mesures d'un flux. `journaux` : {id de job vert: texte ou None}."""
    journaux = journaux or {}
    faits = [j for j in jobs if j["conclusion"] not in ("skipped", "cancelled")]
    succes = sorted((_instant(j["started_at"]), _instant(j["completed_at"]))
                    for j in faits if j["conclusion"] == "success")
    limites = [*prevus[1:], fin]
    servis = sum(any(a <= s < b for s, _ in succes) for a, b in zip(prevus, limites))
    # Un succès peut finir après la borne : il ne doit pas créer d'intervalle négatif.
    reperes = [debut, *sorted(min(f, fin) for _, f in succes), fin]
    trou = max(b - a for a, b in zip(reperes, reperes[1:]))
    return {
        "prevus": len(prevus),
        "executes": len(faits),
        "servis": servis,
        "succes": len(succes),
        "echecs": sum(j["conclusion"] in ("failure", "timed_out", "startup_failure")
                      for j in faits),
        "en_cours": sum(j["conclusion"] is None for j in faits),
        "annules": sum(j["conclusion"] == "cancelled" for j in jobs),
        "trou_max_h": round(trou.total_seconds() / 3600, 1),
        "miroir_ko": sum(MIROIR_KO in (t or "") for t in journaux.values()),
        "partiels": sum(bool(PARTIEL.search(t or "")) for t in journaux.values()),
        "journaux_illisibles": sum(t is None for t in journaux.values()),
    }


def mesurer(debut, fin, lire_journaux=True):
    with open(os.path.join(_ROOT, ".github", "workflows", WORKFLOW), encoding="utf-8") as fh:
        crons = crons_par_job(fh.read())
    par_flux = {job: [] for job in crons}
    with concurrent.futures.ThreadPoolExecutor(PARALLELE) as pool:
        for lot in pool.map(_lire_jobs, _lire_runs(debut, fin)):
            for job in lot:
                if job["name"] in par_flux:
                    par_flux[job["name"]].append(job)
        verts = [j["id"] for lot in par_flux.values() for j in lot
                 if j["conclusion"] == "success"] if lire_journaux else []
        journaux = dict(zip(verts, pool.map(_lire_journal, verts)))
    return {job: bilan_flux(creneaux(crons[job], debut, fin), lot, debut, fin,
                            {j["id"]: journaux[j["id"]] for j in lot if j["id"] in journaux})
            for job, lot in par_flux.items()}


def afficher(bilans, debut, fin, lire_journaux):
    print(f"Collectes du {debut:%d/%m/%Y %H:%M} au {fin:%d/%m/%Y %H:%M} UTC — {DEPOT}\n")
    print(f"{'flux':<22}{'prévus':>7}{'exéc.':>7}{'servis':>8}{'%':>6}{'échecs':>8}"
          f"{'annulés':>9}{'trou max':>10}{'miroir KO':>11}{'partiels':>10}")
    for flux, b in bilans.items():
        taux = f"{100 * b['servis'] / b['prevus']:.0f}" if b["prevus"] else "—"
        ko = b["miroir_ko"] if lire_journaux else "—"
        partiels = b["partiels"] if lire_journaux and flux == "fetch-snow" else "—"
        print(f"{flux:<22}{b['prevus']:>7}{b['executes']:>7}{b['servis']:>8}{taux:>6}"
              f"{b['echecs']:>8}{b['annules']:>9}{b['trou_max_h']:>8} h{ko:>11}{partiels:>10}")
    total = {k: sum(b[k] for b in bilans.values()) for k in next(iter(bilans.values()))}
    print(f"\nTotal : {total['executes']} exécutées pour {total['prevus']} prévues, "
          f"{total['servis']} créneaux servis, {total['echecs']} échec(s), "
          f"{total['en_cours']} en cours.")
    if total["miroir_ko"]:
        print(f"⚠️  {total['miroir_ko']} job(s) vert(s) n'ont PAS écrit dans le magasin.")
    if total["journaux_illisibles"]:
        print(f"⚠️  {total['journaux_illisibles']} journal(aux) illisible(s) : "
              "contrôle du miroir incomplet.")


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="Collectes prévues et exécutées, par flux.")
    ap.add_argument("--jours", type=int, default=7)
    ap.add_argument("--fin", type=dt.date.fromisoformat,
                    help="date de fin EXCLUE, 00:00 UTC (défaut : maintenant)")
    ap.add_argument("--sans-journaux", action="store_true",
                    help="plus rapide, sans le contrôle du miroir ni des échecs partiels")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    if a.jours < 1:
        ap.error("--jours doit être au moins 1")
    fin = (dt.datetime.combine(a.fin, dt.time(), UTC) if a.fin
           else dt.datetime.now(UTC).replace(second=0, microsecond=0))
    debut = fin - dt.timedelta(days=a.jours)
    try:
        bilans = mesurer(debut, fin, not a.sans_journaux)
    except (RuntimeError, FileNotFoundError) as exc:
        sys.exit(f"❌ Mesure impossible : {exc}")
    if a.json:
        print(json.dumps({"debut": debut.isoformat(), "fin": fin.isoformat(),
                          "journaux_lus": not a.sans_journaux, "flux": bilans},
                         ensure_ascii=False, indent=2))
    else:
        afficher(bilans, debut, fin, not a.sans_journaux)


if __name__ == "__main__":
    main()
