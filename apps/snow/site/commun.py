# -*- coding: utf-8 -*-
"""Mise en forme partagée par les exports JSON du site statique neige."""

import json

import pandas as pd

from apps.snow import snow_config as SC
from apps.snow.app.data import db
from apps.snow.app.domains.neige.contrat import _paris
from apps.snow.app.runtime import LOCAL_TZ
from core.version import SHARED_VERSION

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
        "alerte_h": ALERTE_EXPORT_H, "fuseau": "Europe/Paris", "version": SHARED_VERSION}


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


def type_connu(profil):
    """Heures d'une coupe maille fine dont le type de précipitation est connu. Sans
    iso 0° (AROME HD n'en publie pas, ICON-D2 s'arrête avant lui), `weather_type`
    range toute l'eau en pluie, même par −5 °C."""
    return ((profil["source"] != "Maille fine HD") | (profil["phase"] == "sec")
            | profil["lpn_m"].notna())


def hors_cycle(modele, run_date):
    """Vrai si le modèle s'arrête normalement plus tôt à ce cycle (ECMWF 06Z et 18Z)."""
    return db.utc_cycle(run_date).hour not in SC.EXPECTED_CYCLES_BY_LABEL[modele]


def cycle(run_date):
    """Cycle synoptique d'un run (« 31/12 00Z »), depuis sa date heure de Paris."""
    return f"{_paris(run_date).tz_convert('UTC'):%d/%m %HZ}"
