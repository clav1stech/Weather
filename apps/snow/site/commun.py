# -*- coding: utf-8 -*-
"""Mise en forme partagée par les exports JSON du site statique neige."""

import json

import pandas as pd

from apps.snow.app.domains.neige.contrat import _paris
from apps.snow.app.runtime import LOCAL_TZ

# Cible d'un export toutes les 2 h : deux passages manqués sont tolérés.
ALERTE_EXPORT_H = 6


class ExportRefuse(RuntimeError):
    """Données insuffisantes : l'export en place est conservé."""


def serialiser(page):
    """Page → octets JSON ; NaN interdit."""
    return json.dumps(page, ensure_ascii=False, allow_nan=False,
                      separators=(",", ":")).encode("utf-8")


def entete(schema, maintenant):
    """Champs communs à toutes les pages : format, dates de l'export."""
    return {
        "schema": schema,
        "genere_le": maintenant.tz_convert(LOCAL_TZ).isoformat(timespec="seconds"),
        "perime_le": (maintenant + pd.Timedelta(hours=ALERTE_EXPORT_H))
        .tz_convert(LOCAL_TZ).isoformat(timespec="seconds"),
        "alerte_h": ALERTE_EXPORT_H, "fuseau": "Europe/Paris"}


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


def utc(df, cles):
    """`valid_time` (heure de Paris naïve) → UTC. Au passage à l'heure d'hiver, le
    premier des deux 02:00 d'une même série (`cles`) est celui de l'heure d'été."""
    ete = ~df.duplicated([*cles, "valid_time"])
    return (df["valid_time"].dt.tz_localize(LOCAL_TZ, ambiguous=ete.to_numpy())
            .dt.tz_convert("UTC"))


def cycle(run_date):
    """Cycle synoptique d'un run (« 31/12 00Z »), depuis sa date heure de Paris."""
    return f"{_paris(run_date).tz_convert('UTC'):%d/%m %HZ}"
