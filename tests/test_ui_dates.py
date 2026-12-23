# -*- coding: utf-8 -*-
"""Dates françaises (core/ui/dates.py) et axes de dates des graphiques."""

import pandas as pd
import plotly.graph_objects as go

from core.ui.dates import date_fr
from core.ui.plotly_theme import apply_layout


def test_date_fr():
    t = pd.Timestamp("2026-12-23 06:05")
    assert date_fr(t, "%a %d %b") == "mer. 23 déc."
    assert date_fr(t, "%A %d %B %Y %H:%M") == "mercredi 23 décembre 2026 06:05"
    assert date_fr("2026-08-02", "%a %d %b") == "dim. 02 août"
    assert date_fr(pd.NaT, "%a %d") == "—"


def test_apply_layout_titre_vide_et_axe_de_dates_numerique():
    dates = pd.date_range("2026-12-23", periods=3)
    fig = apply_layout(go.Figure(go.Scatter(x=dates, y=[1, 2, 3])))
    assert fig.layout.title.text == ""  # None s'afficherait « undefined »
    assert len(fig.layout.xaxis.tickformatstops) == 3
    # Abscisse non temporelle : aucun format de date imposé.
    for x in ([1, 2], ["a", "b"]):
        assert not apply_layout(go.Figure(go.Bar(x=x, y=[1, 2]))
                                ).layout.xaxis.tickformatstops
