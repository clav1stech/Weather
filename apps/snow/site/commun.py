# -*- coding: utf-8 -*-
"""Mise en forme partagée par les exports JSON du site statique neige."""

import pandas as pd

from apps.snow.app.domains.neige.contrat import _paris


def nul(x):
    """NaN/NaT/None → None ; le reste inchangé."""
    return None if x is None or pd.isna(x) else x


def entier(x):
    """Arrondi fait ici : celui de JavaScript diffère sur les demis (12,5)."""
    return None if nul(x) is None else int(f"{x:.0f}")


def pct(p):
    return None if nul(p) is None else entier(p * 100)


def nombre(x, decimales=1):
    """Nombre en texte français, « — » si absent."""
    return "—" if nul(x) is None else f"{x:.{decimales}f}".replace(".", ",")


def degres(x):
    """Température signée en texte ; jamais « -0,0 »."""
    texte = nombre(round(x, 1) + 0.0) if nul(x) is not None else "—"
    return f"+{texte}" if texte[0] not in "-—" and texte != "0,0" else texte.replace("-", "−")


def iso(ts):
    return None if nul(ts) is None else _paris(ts).isoformat()


def cycle(run_date):
    """Cycle synoptique d'un run (« 31/12 00Z »), depuis sa date heure de Paris."""
    return f"{_paris(run_date).tz_convert('UTC'):%d/%m %HZ}"
