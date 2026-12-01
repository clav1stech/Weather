# -*- coding: utf-8 -*-
"""Diagnostic mémoire/durée par étape de apps/snow/pipeline/fetch_ensemble.py.

LECTURE SEULE vis-à-vis de la production :
- le magasin est remplacé par un LocalDirStore sur une COPIE de travail d'un
  instantané local des partitions `db_megeve_YYYY-MM.parquet` (jamais d'upload
  vers le release `data-store`) ;
- `SC.DB_ENS_PATH` est redirigé dans le dossier de travail (persist y écrit,
  jamais sur le parquet gelé suivi par git) ;
- les réponses API sont mises en cache (`payloads.json`) : les passes suivantes
  rejouent exactement le même lot sans rappeler Open-Meteo (quota 429 vite
  atteint en rafale).

Mesure : durée et mémoire par étape (échantillonnage 50 ms). Sur macOS, la RSS
est trompeuse (compression/swap : elle retombe alors que la mémoire allouée
explose) — on y lit `phys_footprint` via libproc, équivalent du « peak memory
footprint » de `/usr/bin/time -l`. Ailleurs (Linux, runner CI) : RSS psutil.

Mode `--synthetic=<run_date>` (sans réseau) : le lot candidat est le dernier
run stocké de chaque modèle, décalé à <run_date> (run_date et valid_time) avec
des valeurs perturbées de +0,3 — donc frais. Lecture filtrée des seules lignes
utiles, sans effet notable sur la mémoire mesurée. Un <run_date> en fin de mois
plein (ex. 2026-09-30T18:00) reproduit le pire cas : réécriture d'une partition
complète.

Usage :
    gh release download data-store --pattern 'db_megeve_20??-??.parquet' \
        -D <work>/store_snapshot
    pip install psutil            # hors macOS uniquement
    PYTHONUNBUFFERED=1 python tools/diag_snow_ensemble_memory.py <repo> <work> \
        [--synthetic=2026-09-30T18:00]
"""
import json
import os
import shutil
import sys
import threading
import time

REPO = os.path.abspath(sys.argv[1])
WORKDIR = os.path.abspath(sys.argv[2])
SNAP = os.path.join(WORKDIR, "store_snapshot")
WORK = os.path.join(WORKDIR, "store_work")
PAY = os.path.join(WORKDIR, "payloads.json")
SYNTH = next((a.split("=", 1)[1] for a in sys.argv[3:]
              if a.startswith("--synthetic=")), None)
sys.path.insert(0, REPO)


# --------------------------------------------------------------------------- #
#  Lecture de la mémoire du process
# --------------------------------------------------------------------------- #
if sys.platform == "darwin":
    import ctypes

    _LIBPROC = ctypes.CDLL("/usr/lib/libproc.dylib")
    _BUF = (ctypes.c_uint64 * 64)()

    def mem_bytes():
        # rusage_info_v2 : ri_phys_footprint est le 10e uint64 (offset 72 o).
        _LIBPROC.proc_pid_rusage(os.getpid(), 2, ctypes.byref(_BUF))
        return _BUF[9]
else:
    import psutil

    _PROC = psutil.Process()

    def mem_bytes():
        return _PROC.memory_info().rss


# --------------------------------------------------------------------------- #
#  Échantillonneur : chaque étape active garde son propre pic (imbrication OK)
# --------------------------------------------------------------------------- #
ACTIVE = []
REPORT = []


def _sampler():
    while True:
        m = mem_bytes()
        for box in list(ACTIVE):
            if m > box[0]:
                box[0] = m
        time.sleep(0.05)


threading.Thread(target=_sampler, daemon=True).start()


def step(name):
    def deco(fn):
        def wrap(*a, **k):
            m0 = mem_bytes()
            box = [m0]
            ACTIVE.append(box)
            t0 = time.time()
            try:
                return fn(*a, **k)
            finally:
                time.sleep(0.06)
                # Retrait par IDENTITÉ : deux étapes imbriquées au même pic
                # seraient égales en valeur (list.remove se tromperait).
                ACTIVE[:] = [b for b in ACTIVE if b is not box]
                REPORT.append((name, time.time() - t0, m0 / 2**20,
                               box[0] / 2**20, mem_bytes() / 2**20))
        return wrap
    return deco


from apps.snow import snow_config as SC  # noqa: E402
import apps.snow.pipeline.store_mirror as SM  # noqa: E402
import apps.snow.pipeline.fetch_ensemble as FE  # noqa: E402
import core.store.mirror as CM  # noqa: E402
from core.pipeline import ensemble_runs as ER  # noqa: E402
from core.store.local import LocalDirStore  # noqa: E402

# Magasin de travail = copie de l'instantané, jamais la production.
if not os.path.isdir(SNAP):
    sys.exit(f"Instantané absent : {SNAP}")
shutil.rmtree(WORK, ignore_errors=True)
shutil.copytree(SNAP, WORK)
os.environ["WEATHER_STORE_WRITE"] = "1"
SM._store = lambda: LocalDirStore(WORK)
SC.DB_ENS_PATH = os.path.join(WORKDIR, "out", "db_megeve.parquet")

def _synthetic_candidate(target):
    """Dernier run stocké de chaque modèle, décalé à `target`, valeurs +0,3."""
    import glob

    import pandas as pd

    target = pd.Timestamp(target)
    files = sorted(glob.glob(os.path.join(SNAP, "db_megeve_20??-??.parquet")))
    keys = pd.concat([pd.read_parquet(f, columns=["model", "run_date"])
                      .groupby("model")["run_date"].max().reset_index() for f in files])
    latest = keys.groupby("model")["run_date"].max()
    parts = []
    for f in files:
        sub = pd.read_parquet(f, filters=[[("model", "==", m), ("run_date", "==", t)]
                                          for m, t in latest.items()])
        parts.append(sub)
    cand = pd.concat(parts, ignore_index=True)
    shift = target - cand["run_date"]
    cand["run_date"] = target
    cand["valid_time"] = cand["valid_time"] + shift
    cand[SC.ENS_VAR_COLS] = cand[SC.ENS_VAR_COLS] + 0.3
    return cand[SC.ENS_SCHEMA]


# Réponses API : rejouées depuis le cache, sinon capturées puis sauvegardées.
_cache = {}
if SYNTH:
    _cand = _synthetic_candidate(SYNTH)
    FE.fetch_members_payload = lambda: None
    FE.fetch_mean_payload = lambda: None
    FE.parse_payloads = lambda members, mean, now=None: _cand.copy()
elif os.path.exists(PAY):
    import pandas as pd

    with open(PAY) as fh:
        _p = json.load(fh)
    FE.fetch_members_payload = lambda: _p["members"]
    FE.fetch_mean_payload = lambda: _p["mean"]
    FE._run_dates = lambda models, now: {
        k: pd.Timestamp(v) for k, v in _p["run_dates"].items()}
else:
    _om, _mm, _rd = FE.fetch_members_payload, FE.fetch_mean_payload, FE._run_dates
    FE.fetch_members_payload = lambda: _cache.setdefault("members", _om())
    FE.fetch_mean_payload = lambda: _cache.setdefault("mean", _mm())

    def _rdw(models, now):
        out = _rd(models, now)
        _cache["run_dates"] = {k: str(v) for k, v in out.items()}
        return out

    FE._run_dates = _rdw

FE.fetch_members_payload = step("fetch API membres")(FE.fetch_members_payload)
FE.fetch_mean_payload = step("fetch API mean")(FE.fetch_mean_payload)
FE.parse_payloads = step("parse")(FE.parse_payloads)
FE.load_existing_window = step("load_existing_window (magasin)")(
    SM.load_existing_window)
ER.filter_fresh_rows = step("filter_fresh_rows")(ER.filter_fresh_rows)
ER.drop_regressions = step("  persist/drop_regressions")(ER.drop_regressions)
ER.persist = step("persist (fusion+tri+écriture)")(ER.persist)
CM.changed_months = step("  mirror/changed_months")(CM.changed_months)
FE.mirror = step("mirror (partitions)")(SM.mirror)

t0 = time.time()
try:
    FE.main()
finally:
    if len(_cache) == 3:
        with open(PAY, "w") as fh:
            json.dump(_cache, fh)

print("\n=== Étapes (durée s | mém. début | PIC | mém. fin, en Mo)")
for n, d, a, p, b in REPORT:
    print(f"{n:34s} {d:7.1f} | {a:7.0f} | {p:7.0f} | {b:7.0f}")
print(f"TOTAL {time.time() - t0:.1f} s")
