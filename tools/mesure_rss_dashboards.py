# -*- coding: utf-8 -*-
"""Mesure du RSS des dashboards sur un parcours réaliste — LECTURE SEULE.

Le plafond de Streamlit Cloud porte sur le processus entier : toutes les
sessions y partagent les caches (`st.cache_resource`/`st.cache_data` sont
globaux au process). L'outil rejoue donc, dans UN processus, de vraies
sessions AppTest (mêmes points d'entrée et même navigation que
`tools/ui_snapshot.py`) et relève la mémoire à chaque étape :

  1. à froid (interpréteur + Streamlit importés, aucune donnée) ;
  2. 1re session : chargement, chaque page, puis chaque sélecteur
     (selectbox/radio) parcouru option par option ;
  3. 2e session ouverte pendant que la 1re reste vivante ;
  4. bouton « Rafraîchir » de la 1re session (vide les trois caches), puis
     nouveau parcours complet.

Pour chaque étape : durée, mémoire en fin d'étape et PIC pendant l'étape
(échantillonnage 50 ms). Source de données = celle d'EN LIGNE : magasin
externe forcé (`WEATHER_STORE=1`, backend REST) et `WEATHER_LOCAL=0`. Le
jeton GitHub (quota API) est lu dans GITHUB_DISPATCH_TOKEN, sinon demandé à
`gh auth token` ; il n'est jamais affiché. Aucune écriture hors du cache disque
des partitions (`STORE_CACHE_DIR`), aucun bouton de collecte n'est cliqué.

Mémoire : Linux = VmRSS/VmHWM (/proc, ce que voit Streamlit Cloud) ;
Windows = working set (psapi) ; macOS = phys_footprint (la RSS y est faussée
par la compression). Les chiffres Windows/macOS sont un ordre de grandeur :
la mesure qui fait foi pour la cible < 800 Mio est celle sous Linux.

Usage :
    python tools/mesure_rss_dashboards.py                 # neige
    python tools/mesure_rss_dashboards.py canicule
    python tools/mesure_rss_dashboards.py both --json <fichier>
    python tools/mesure_rss_dashboards.py neige --git     # parquets git gelés
    options : --max-options N (options parcourues par sélecteur, défaut 4)
"""

import argparse
import ctypes
import json
import os
import subprocess
import sys
import threading
import time

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)

from core.testing.ui_snapshot import APPS, ROOT  # noqa: E402  (pose WEATHER_LOCAL=1)

from streamlit.runtime.state.common import TESTING_KEY  # noqa: E402
from streamlit.testing.v1 import AppTest  # noqa: E402

from core.testing.apptest_nav import aller_a  # noqa: E402

MIB = 2 ** 20


# --------------------------------------------------------------------------- #
#  Lecture de la mémoire du process (aucune dépendance externe)
# --------------------------------------------------------------------------- #
if sys.platform.startswith("linux"):
    def mem_bytes():
        with open("/proc/self/status") as fh:
            for line in fh:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) * 1024
        return 0
elif sys.platform == "win32":
    from ctypes import wintypes

    class _PMC(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t)]

    _K32 = ctypes.WinDLL("kernel32")
    _K32.GetCurrentProcess.restype = wintypes.HANDLE
    _K32.K32GetProcessMemoryInfo.argtypes = [wintypes.HANDLE,
                                             ctypes.POINTER(_PMC), wintypes.DWORD]

    def mem_bytes():
        pmc = _PMC()  # un tampon par appel : l'échantillonneur tourne en parallèle
        pmc.cb = ctypes.sizeof(_PMC)
        _K32.K32GetProcessMemoryInfo(_K32.GetCurrentProcess(),
                                     ctypes.byref(pmc), pmc.cb)
        return pmc.WorkingSetSize
elif sys.platform == "darwin":
    _LIBPROC = ctypes.CDLL("/usr/lib/libproc.dylib")
    _RUSAGE = (ctypes.c_uint64 * 64)()

    def mem_bytes():
        # rusage_info_v2 : ri_phys_footprint est le 10e uint64.
        _LIBPROC.proc_pid_rusage(os.getpid(), 2, ctypes.byref(_RUSAGE))
        return _RUSAGE[9]
else:
    sys.exit(f"Plateforme non gérée : {sys.platform}")


# --------------------------------------------------------------------------- #
#  Étapes mesurées : pic par échantillonnage, le pic global couvre tout
# --------------------------------------------------------------------------- #
_PIC = [0]        # pic de l'étape en cours (remis à zéro à chaque étape)
_PIC_GLOBAL = [0]
ETAPES = []


def _echantillonneur():
    while True:
        m = mem_bytes()
        _PIC[0] = max(_PIC[0], m)
        _PIC_GLOBAL[0] = max(_PIC_GLOBAL[0], m)
        time.sleep(0.05)


def etape(nom, fn=None):
    """Exécute `fn` (si fourni) et consigne durée, mémoire de fin et pic."""
    _PIC[0] = mem_bytes()
    t0 = time.perf_counter()
    erreur = None
    try:
        if fn is not None:
            fn()
    except Exception as exc:  # noqa: BLE001 — une étape en échec reste consignée
        erreur = f"{type(exc).__name__}: {exc}"[:160]
    duree = time.perf_counter() - t0
    time.sleep(0.06)  # laisse passer un dernier échantillon
    fin = mem_bytes()
    pic = max(_PIC[0], fin)
    ETAPES.append({"etape": nom, "duree_s": round(duree, 2),
                   "fin_mib": round(fin / MIB), "pic_mib": round(pic / MIB),
                   "erreur": erreur})
    print(f"{nom[:58]:58s} {duree:7.1f} s | fin {fin / MIB:6.0f} | "
          f"pic {pic / MIB:6.0f} Mio" + (f"  ⚠ {erreur}" if erreur else ""),
          flush=True)


# --------------------------------------------------------------------------- #
#  Parcours d'une session
# --------------------------------------------------------------------------- #
def _exceptions(at):
    return [e.value for e in at.exception]


def _verifier(at):
    """Une exception rendue par la page fait échouer l'étape (et se voit)."""
    exc = _exceptions(at)
    if exc:
        raise RuntimeError(str(exc[0])[:160])


def _selecteurs(at):
    """(type, rang) des sélecteurs de la page courante. Hors sidebar : la
    sidebar ne porte que l'état des données."""
    return ([("selectbox", i) for i in range(len(at.selectbox))]
            + [("radio", i) for i in range(len(at.radio))])


def _parcourir_selecteurs(at, max_options):
    """Chaque selectbox/radio de la page, option par option (bornées). Le
    rang du widget est relu à chaque rerun : une sélection peut faire
    apparaître ou disparaître d'autres widgets."""
    for type_, rang in _selecteurs(at):
        widgets = getattr(at, type_)
        if rang >= len(widgets):
            continue
        w = widgets[rang]
        # format_func : AppTest n'expose que les LIBELLÉS, et c'est le libellé
        # que le serveur reçoit (il le reconvertit lui-même en valeur). On
        # sélectionne donc par libellé, avec un format identité posé sur le
        # format_func du harnais (TESTING_KEY), réenregistré par la page à
        # chaque rerun — jamais un libellé passé en valeur à la vraie fonction.
        formate = w.value is not None and w.value not in w.options
        # La DERNIÈRE option aussi : le run le plus ancien, lu à la demande.
        options = list(dict.fromkeys([*w.options[:max_options], *w.options[-1:]]))
        for opt in options:
            widgets = getattr(at, type_)
            if rang >= len(widgets):
                break
            if formate:
                w = widgets[rang]
                w.root.session_state[TESTING_KEY][w.id] = lambda x: x
            widgets[rang].set_value(opt).run()
            _verifier(at)


def parcours(at, app, prefixe, max_options):
    for page in APPS[app]["pages"]:
        etape(f"{prefixe} · {page}",
              lambda p=page: (aller_a(at, p).run(), _verifier(at)))
        etape(f"{prefixe} · {page} · sélecteurs",
              lambda: _parcourir_selecteurs(at, max_options))


def _rafraichir(at):
    boutons = [b for b in at.button if b.label == "Rafraîchir"]
    if not boutons:
        raise RuntimeError("bouton « Rafraîchir » introuvable")
    boutons[0].click().run()
    _verifier(at)


def mesurer(app, max_options):
    entree = os.path.join(ROOT, APPS[app]["entry"])
    s1 = AppTest.from_file(entree, default_timeout=900)
    etape(f"[{app}] s1 · chargement initial", lambda: (s1.run(), _verifier(s1)))
    parcours(s1, app, f"[{app}] s1", max_options)
    s2 = AppTest.from_file(entree, default_timeout=900)
    etape(f"[{app}] s2 · ouverture (s1 vivante)", lambda: (s2.run(), _verifier(s2)))
    parcours(s2, app, f"[{app}] s2", max_options)
    etape(f"[{app}] s1 · Rafraîchir", lambda: _rafraichir(s1))
    parcours(s1, app, f"[{app}] s1 après rafraîchissement", max_options)
    return s1, s2  # gardées vivantes jusqu'à la fin, comme des onglets ouverts


def _source_neige():
    """Origine réelle du flux ensemble neige : une signature tuple = partitions
    du magasin ; un flottant = mtime du parquet git gelé (repli)."""
    from apps.snow.app.data.db import db_signature
    hot, _ = db_signature()
    if isinstance(hot, tuple):
        return f"magasin ({len(hot)} partitions)"
    return "parquet git gelé" if hot else "aucune"


def main():
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("app", nargs="?", default="neige",
                   choices=["neige", "canicule", "both"])
    p.add_argument("--git", action="store_true",
                   help="lire les parquets git gelés au lieu du magasin")
    p.add_argument("--max-options", type=int, default=4)
    p.add_argument("--json", help="fichier où consigner les étapes")
    args = p.parse_args()

    # Conditions d'EN LIGNE (après l'import du harnais, qui force le local).
    os.environ["WEATHER_LOCAL"] = "0"
    os.environ["WEATHER_STORE"] = "0" if args.git else "1"
    if not args.git and not os.environ.get("GITHUB_DISPATCH_TOKEN"):
        try:
            jeton = subprocess.run(["gh", "auth", "token"], capture_output=True,
                                   text=True, timeout=20).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            jeton = ""
        if jeton:
            os.environ["GITHUB_DISPATCH_TOKEN"] = jeton
        else:
            print("⚠ aucun jeton GitHub : quota API anonyme (60 req/h), "
                  "un repli silencieux sur git est possible.")

    threading.Thread(target=_echantillonneur, daemon=True).start()
    print(f"Plateforme {sys.platform}, PID {os.getpid()}, "
          f"source {'git' if args.git else 'magasin'}\n")
    etape("à froid (Streamlit importé, aucune donnée)")
    vivantes = []
    for app in (["neige", "canicule"] if args.app == "both" else [args.app]):
        vivantes.append(mesurer(app, args.max_options))
        if app == "neige":
            print(f"   source effective du flux ensemble neige : {_source_neige()}")

    pic = round(_PIC_GLOBAL[0] / MIB)
    erreurs = sum(1 for e in ETAPES if e["erreur"])
    print(f"\nPIC GLOBAL {pic} Mio · {len(ETAPES)} étapes · {erreurs} en erreur"
          f" · cible < 800 Mio : {'OK' if pic < 800 else 'DÉPASSÉE'}")
    if args.json:
        with open(args.json, "w", encoding="utf-8") as fh:
            json.dump({"plateforme": sys.platform, "app": args.app,
                       "source": "git" if args.git else "magasin",
                       "pic_global_mib": pic, "etapes": ETAPES},
                      fh, ensure_ascii=False, indent=1)
    return 1 if erreurs else 0


if __name__ == "__main__":
    sys.exit(main())
