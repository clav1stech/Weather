# -*- coding: utf-8 -*-
"""utc_cycle des deux dashboards autour des changements d'heure.
Exécutable sans pytest : `python tests/test_utc_cycle.py`."""

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "apps", "canicule"))

import pandas as pd  # noqa: E402

from app.data.db import utc_cycle as utc_canicule  # noqa: E402
from apps.snow.app.data.db import utc_cycle as utc_neige  # noqa: E402

# (heure de Paris affichée, cycle UTC attendu)
CAS = [
    ("2026-10-25 02:00", "2026-10-25 00:00"),  # 25 h : 02:00 doublée → 00Z
    ("2026-10-25 07:00", "2026-10-25 06:00"),  # après le recul : UTC+1
    ("2026-10-24 20:00", "2026-10-24 18:00"),  # veille : UTC+2
    ("2027-03-28 01:00", "2027-03-28 00:00"),  # 23 h : avant le saut
    ("2027-03-28 08:00", "2027-03-28 06:00"),  # après le saut : UTC+2
]


def test_utc_cycle_changements_d_heure():
    for fn in (utc_canicule, utc_neige):
        for local, attendu in CAS:
            got = fn(pd.Timestamp(local)).tz_localize(None)
            assert got == pd.Timestamp(attendu), (fn.__module__, local, got)


if __name__ == "__main__":
    test_utc_cycle_changements_d_heure()
    print("Tous les tests utc_cycle passent.")
