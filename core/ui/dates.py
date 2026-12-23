# -*- coding: utf-8 -*-
"""Dates affichées en français, sans dépendre de la locale du système (absente
de l'hébergeur) ni la modifier (réglage global au process)."""

import pandas as pd

_JOURS = ("lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche")
_MOIS = ("janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août",
         "septembre", "octobre", "novembre", "décembre")
_MOIS_COURTS = ("janv.", "févr.", "mars", "avr.", "mai", "juin", "juil.", "août",
                "sept.", "oct.", "nov.", "déc.")


def date_fr(ts, fmt):
    """`strftime` dont %a, %A, %b et %B sortent en français. Date absente → « — ».

    Ne s'applique pas aux formats `%{x|…}` de Plotly, rendus par le navigateur :
    y rester en numérique (%d/%m)."""
    if pd.isna(ts):
        return "—"
    ts = pd.Timestamp(ts)
    jour = _JOURS[ts.weekday()]
    for code, texte in (("%A", jour), ("%a", f"{jour[:3]}."),
                        ("%B", _MOIS[ts.month - 1]),
                        ("%b", _MOIS_COURTS[ts.month - 1])):
        fmt = fmt.replace(code, texte)
    return ts.strftime(fmt)
