# -*- coding: utf-8 -*-
"""Graphiques du domaine neige (Plotly, thème via app/ui/theme)."""

import numpy as np
import pandas as pd
import plotly.graph_objects as go

from apps.snow import snow_config as SC
from ...ui.theme import _ink, _rgba
from core.ui.plotly_theme import apply_layout
from core.stats.ensemble import model_data, model_medians, super_ensemble
from core.ui.dates import date_fr


def hourly_vertical_weather_chart(profile):
    """Phase et intensité horaires aux quatre altitudes sur les prochaines 48 h.

    Le temps sec n'est PAS tracé heure par heure : il forme le « rail » calme
    de chaque altitude (une ligne de fond continue), sur lequel les
    précipitations se posent en relief. Une période entièrement sèche devient
    quatre lignes nettes au lieu d'une grille de cercles identiques."""
    fig = go.Figure()
    altitudes = sorted(profile["altitude_m"].unique())
    xmin, xmax = profile["valid_time"].min(), profile["valid_time"].max()
    # Rails d'altitude = état sec/calme de fond, dessinés d'abord (sous les
    # marqueurs). Un seul figure en légende.
    rail_color = _rgba(_ink(), 0.20)
    for i, alt in enumerate(altitudes):
        fig.add_scatter(x=[xmin, xmax], y=[alt, alt], mode="lines",
                        line=dict(color=rail_color, width=1.4),
                        name="Temps sec", legendgroup="sec",
                        showlegend=(i == 0), hoverinfo="skip")

    styles = {
        "neige": ("Neige", "diamond", "#5DADE2"),
        "pluie": ("Pluie", "circle", "#2471A3"),
        "mixte": ("Pluie/neige", "square", "#8E44AD"),
    }
    for phase_name, (label, symbol, color) in styles.items():
        points = profile[profile["phase"] == phase_name]
        if not points.empty:
            sizes = np.clip(10.0 + 7.0 * np.sqrt(points["quantite"].clip(lower=0)),
                            10.0, 32.0)
            sources = (points["source"] if "source" in points.columns
                       else pd.Series(["Maille fine HD"] * len(points),
                                      index=points.index))
            hover = []
            snow_values = points.get(
                "neige_cm", pd.Series(np.nan, index=points.index))
            rain_values = points.get(
                "pluie_mm", pd.Series(np.nan, index=points.index))
            for vt, alt, q, unit, temp, source, snow, rain in zip(
                    points["valid_time"], points["altitude_m"],
                    points["quantite"], points["unite"], points["t2m_c"],
                    sources, snow_values, rain_values):
                if phase_name == "mixte":
                    amount = f"neige {snow:.1f} cm · pluie {rain:.1f} mm"
                else:
                    amount = f"{q:.1f} {unit}"
                    # AROME-PI peut diagnostiquer une phase dominante avec une
                    # faible composante opposée : elle reste visible au survol.
                    if phase_name == "neige" and pd.notna(rain) \
                            and rain >= 0.1:
                        amount += f" · pluie {rain:.1f} mm"
                    if phase_name == "pluie" and pd.notna(snow) \
                            and snow >= 0.1:
                        amount += f" · neige {snow:.1f} cm"
                hover.append(
                    f"<b>{date_fr(vt, '%a %d %b · %Hh')}</b><br>"
                    f"{alt:.0f} m · {label}<br>{amount}"
                    f"<br>T2m {temp:+.1f} °C<br>Source : {source}")
            fig.add_scatter(
                x=points["valid_time"], y=points["altitude_m"], mode="markers",
                name=label, marker=dict(symbol=symbol, color=color, size=sizes,
                                        line=dict(color=color, width=1.2)),
                hovertext=hover, hovertemplate="%{hovertext}<extra></extra>",
            )

    start = pd.Timestamp(profile["valid_time"].min()).floor("6h")
    end = pd.Timestamp(profile["valid_time"].max()).ceil("6h")
    ticks = pd.date_range(start, end, freq="6h")
    for boundary in pd.date_range(start.normalize() + pd.Timedelta(days=1),
                                  end.normalize(), freq="D"):
        fig.add_vline(x=boundary, line_color=_ink(), line_width=0.8,
                      line_dash="dot", opacity=0.35)
    return apply_layout(
        fig, height="standard", legend="bottom", hovermode="closest", bottom=90,
        xaxis=dict(tickmode="array", tickvals=ticks,
                   ticktext=[f"{date_fr(t, '%a %d')}<br>{t:%Hh}" for t in ticks],
                   range=[profile["valid_time"].min(), profile["valid_time"].max()]),
        yaxis=dict(title="Altitude", tickmode="array",
                   tickvals=sorted(profile["altitude_m"].unique()),
                   ticktext=[f"{a:.0f} m" for a in sorted(profile["altitude_m"].unique())],
                   range=[1020, 2080]))


# Style partagé des catégories de type de temps (couleur + libellé court
# porté dans la tuile). Ordre = ordre d'empilement.
_WEATHER_STYLE = {
    "neigeux": ("#5DADE2", "Neige", "neige"),
    "pluvieux": ("#2874A6", "Pluie", "pluie"),
    "sec": ("#F4D03F", "Sec", "sec"),
    "mixte": ("#AAB7B8", "Mixte", "mixte"),
}
# Opacité minimale d'une tuile de la frise : quand les membres s'accordent peu
# (part dominante faible, cas fréquent à longue échéance), la tuile pâlit vers
# ce plancher — l'incertitude croissante avec l'échéance devient ainsi visible
# sans texte. Constante d'AFFICHAGE (pas un seuil météo).
_STRIP_OPACITY_FLOOR = 0.35


def weather_type_strip_chart(daily):
    """Frise J0→J+15 : une tuile/jour, catégorie DOMINANTE (couleur + libellé),
    opacité = accord des membres. Le détail des proportions (%) se lit au survol
    de chaque tuile. ``daily`` = weather_type.ensemble_daily_weather_types."""
    cats = list(_WEATHER_STYLE)
    shares = daily[cats].fillna(0.0)
    totals = shares.sum(axis=1).replace(0, np.nan)
    dominant_idx = shares.values.argmax(axis=1)
    dominant = [cats[i] for i in dominant_idx]
    dom_share = (shares.values[np.arange(len(shares)), dominant_idx]
                 / totals.to_numpy())
    dom_share = np.nan_to_num(dom_share, nan=0.0)

    colors = [_WEATHER_STYLE[c][0] for c in dominant]
    labels = [_WEATHER_STYLE[c][1] for c in dominant]
    opacity = _STRIP_OPACITY_FLOOR + (1.0 - _STRIP_OPACITY_FLOOR) * dom_share
    customdata = np.column_stack([
        daily["jour"], shares["neigeux"], shares["pluvieux"],
        shares["sec"], shares["mixte"], daily["n_classes"]])

    fig = go.Figure(go.Bar(
        x=daily["date"], y=[1] * len(daily),
        marker=dict(color=colors, opacity=opacity,
                    line=dict(color=_ink(), width=0.4)),
        text=labels, textposition="inside", insidetextanchor="middle",
        textfont=dict(size=12), customdata=customdata,
        hovertemplate=("J+%{customdata[0]} · %{x|%d/%m}<br>"
                       "neige %{customdata[1]:.0f} %<br>"
                       "pluie %{customdata[2]:.0f} %<br>"
                       "sec %{customdata[3]:.0f} %<br>"
                       "mixte %{customdata[4]:.0f} %<br>"
                       "%{customdata[5]:.0f} membres classés<extra></extra>"),
    ))
    ticks = [f"J+{int(j)}<br>{date_fr(d, '%a %d')}"
             for d, j in zip(daily["date"], daily["jour"])]
    return apply_layout(
        fig, height="strip", legend=None, hovermode="closest", bottom=45,
        bargap=0.12,
        xaxis=dict(tickmode="array", tickvals=daily["date"], ticktext=ticks),
        yaxis=dict(visible=False, range=[0, 1], fixedrange=True))


def weather_type_chart(daily, hd_reference=None):
    """Proportions pondérées, contextualisées par le scénario HD à 48 h."""
    styles = {
        "neigeux": ("Neigeux", "#5DADE2"),
        "pluvieux": ("Pluvieux (≥ 2 mm)", "#2874A6"),
        "sec": ("Sec", "#F4D03F"),
        "mixte": ("Trace / mixte / incertain", "#AAB7B8"),
    }
    fig = go.Figure()
    for category, (label, color) in styles.items():
        # Barres empilées : la part de chaque catégorie se lit à la hauteur, la
        # légende et le survol donnent le reste — pas d'étiquette dans la barre.
        text = ["" for _ in daily[category]]
        fig.add_bar(
            x=daily["date"], y=daily[category], name=label,
            marker_color=color, text=text, textposition="inside",
            insidetextanchor="middle", textfont=dict(size=17),
            customdata=np.stack([daily["jour"], daily["n_classes"]], axis=-1),
            hovertemplate=("J+%{customdata[0]} · %{x|%d/%m}<br>"
                           f"{label} %{{y:.0f}} %<br>"
                           "%{customdata[1]} membres classés avant pondération"
                           "<extra></extra>"),
        )
    if hd_reference is not None and not hd_reference.empty:
        hd_styles = {
            "neigeux": ("neige", "neige"),
            "pluvieux": ("pluie", "pluie"),
            "sec": ("sec", "sec"),
            "mixte": ("mixte", "trace ou phase mixte"),
        }
        text, hover = [], []
        for row in hd_reference.itertuples(index=False):
            court, label = hd_styles[row.categorie]
            suffix = "*" if row.partiel else ""
            text.append(f"HD {court}{suffix}")
            coverage = (f"couverture partielle ({int(row.heures_hd)} h)"
                        if row.partiel else "journée couverte 24 h")
            hover.append(
                f"<b>Maille fine HD au village : {label}</b><br>"
                f"pluie {row.pluie_mm:.1f} mm · neige {row.neige_cm:.1f} cm<br>"
                f"{coverage}"
            )
        # Axe superposé sans graduations : la référence HD reste au-dessus
        # des barres et ne déforme jamais leur axe probabiliste 0–100 %.
        fig.add_scatter(
            x=hd_reference["date"], y=[1.03] * len(hd_reference), yaxis="y2",
            mode="markers+text", name="Maille fine HD (village)",
            marker=dict(size=5, color=_ink(), opacity=0),
            text=text, textposition="top center", textfont=dict(size=12),
            hovertext=hover, hovertemplate="%{hovertext}<extra></extra>",
            showlegend=False,
        )
    ticks = [f"J+{int(j)}<br>{date_fr(d, '%a %d')}"
             for d, j in zip(daily["date"], daily["jour"])]
    return apply_layout(
        fig, height="tall", legend="bottom", bottom=100, barmode="stack",
        xaxis=dict(tickmode="array", tickvals=daily["date"], ticktext=ticks),
        yaxis=dict(title="Part des membres (%)", range=[0, 100]),
        yaxis2=dict(overlaying="y", range=[0, 1.12], visible=False,
                    fixedrange=True))


def daily_snow_chart(daily, site_code):
    """Cumuls journaliers attendus (barres, cm) + probabilité d'un jour à
    ≥ 1 cm (ligne, axe droit). `daily` = logic.daily_snowfall (à venir)."""
    color = SC.SITE_COLORS[site_code]
    fig = go.Figure()
    fig.add_bar(x=daily["date"], y=daily["attendu"], name="Cumul attendu (cm)",
                marker_color=_rgba(color, 0.75),
                hovertemplate="%{x|%d/%m}<br>attendu %{y:.1f} cm<extra></extra>")
    fig.add_scatter(x=daily["date"], y=daily["P90"], name="P90 (cm)",
                    mode="markers", marker=dict(color=color, symbol="line-ew-open", size=14))
    fig.add_scatter(x=daily["date"], y=daily["prob"] * 100, name="Proba ≥ 1 cm (%)",
                    yaxis="y2", mode="lines+markers",
                    line=dict(color=_ink(), width=1.5, dash="dot"))
    return apply_layout(
        fig, height="standard", legend="bottom", bottom=90,
        yaxis=dict(title="cm / jour", rangemode="tozero"),
        yaxis2=dict(title="%", overlaying="y", side="right", range=[0, 100],
                    showgrid=False))


def lpn_chart(lpn):
    """Limite pluie-neige (médiane + bande P10-P90) vs altitude des deux
    points. `lpn` = logic.lpn_series (échéances à venir)."""
    fig = go.Figure()
    band_color = _rgba("#5DADE2", 0.18)
    fig.add_scatter(x=lpn["valid_time"], y=lpn["lpn_p90"], line=dict(width=0),
                    showlegend=False, hoverinfo="skip")
    fig.add_scatter(x=lpn["valid_time"], y=lpn["lpn_p10"], fill="tonexty",
                    fillcolor=band_color, line=dict(width=0),
                    name="LPN P10–P90")
    fig.add_scatter(x=lpn["valid_time"], y=lpn["lpn"], name="Limite pluie-neige (médiane)",
                    line=dict(color="#2E86C1", width=2))
    for site in SC.SITES:
        fig.add_hline(y=site["alt"], line_dash="dash",
                      line_color=SC.SITE_COLORS[site["code"]],
                      annotation_text=f"{site['nom']} ({site['alt']} m)",
                      annotation_position="top left")
    return apply_layout(fig, height="standard", legend="bottom", bottom=90,
                        yaxis=dict(title="altitude (m)"))


def medians_chart(sub, var, title, unit, seuils_h=None):
    """Médianes par modèle avec amplitude P10–P90 de leurs membres.

    La bande colorée donne la dispersion interne de chaque modèle, la ligne
    garde la lecture comparative des médianes. ``seuils_h`` ajoute les repères
    physiques du domaine sans participer aux calculs.
    """
    meds = model_medians(sub, var, SC.ENS_LABELS)
    if meds is None or not meds.notna().any(axis=None):
        return None
    fig = go.Figure()
    for model in meds.columns:
        loaded = model_data(sub, model, var)
        if loaded is not None:
            stats = loaded[0]
            color = SC.COLOR_BY_LABEL.get(model)
            fig.add_scatter(x=stats["valid_time"], y=stats["p90"],
                            line=dict(width=0), showlegend=False,
                            hoverinfo="skip")
            fig.add_scatter(x=stats["valid_time"], y=stats["p10"],
                            line=dict(width=0), fill="tonexty",
                            fillcolor=_rgba(color, 0.09), showlegend=False,
                            hoverinfo="skip")
        fig.add_scatter(x=meds.index, y=meds[model], name=model,
                        line=dict(color=SC.COLOR_BY_LABEL.get(model), width=1.8))
    for label, y in (seuils_h or {}).items():
        fig.add_hline(y=y, line_dash="dot", line_color=_ink(),
                      annotation_text=label, annotation_position="bottom right")
    return apply_layout(fig, title=title, height="standard", legend="bottom",
                        bottom=85, yaxis=dict(title=unit))


def fan_chart(sub, var, title, unit, seuil=0.0):
    """Panache du super-ensemble jusqu'aux extrêmes Min–Max.

    Les bandes P25–P75 et P10–P90 portent le cœur probabiliste ; Min–Max,
    volontairement plus pâle, expose l'amplitude complète entre membres sans
    lui donner le même poids visuel que les quantiles robustes.
    """
    se = super_ensemble(sub, var, seuil)
    if se is None or se.empty:
        return None
    fig = go.Figure()
    for lo, hi, alpha in (("Min", "Max", 0.06), ("P10", "P90", 0.14),
                          ("P25", "P75", 0.22)):
        fig.add_scatter(x=se["valid_time"], y=se[hi], line=dict(width=0),
                        showlegend=False, hoverinfo="skip")
        fig.add_scatter(x=se["valid_time"], y=se[lo], fill="tonexty",
                        fillcolor=_rgba("#5DADE2", alpha), line=dict(width=0),
                        name=f"{lo}–{hi}")
    fig.add_scatter(x=se["valid_time"], y=se["Médiane"], name="Médiane",
                    line=dict(color="#2E86C1", width=2.2))
    return apply_layout(fig, title=title, height="tall", legend="bottom",
                        bottom=90, yaxis=dict(title=unit))


# Couleurs de phase pour les vues Météo-France PNT (mêmes teintes que le reste
# du domaine). Les catégories ptype ajoutent « autre » (code hors table).
_MF_PHASE_COLOR = {"sec": "#F4D03F", "pluie": "#2874A6", "neige": "#5DADE2",
                   "mixte": "#8E44AD", "autre": "#AAB7B8"}


def mf_meteogram(series, title):
    """Météogramme déterministe (AROME-PI/IFS) : pluie et neige (mm éq. eau)
    empilées + température 2 m. ``series`` : valid_time, pluie_mm, neige_mm,
    t2m_c. None si rien d'exploitable."""
    if series is None or series.empty \
            or not series[["pluie_mm", "neige_mm", "t2m_c"]].notna().any(axis=None):
        return None
    fig = go.Figure()
    fig.add_bar(x=series["valid_time"], y=series["neige_mm"], name="Neige",
                marker_color="#5DADE2",
                hovertemplate="%{x|%d/%m · %Hh}<br>neige %{y:.1f} mm éq."
                              "<extra></extra>")
    fig.add_bar(x=series["valid_time"], y=series["pluie_mm"], name="Pluie",
                marker_color="#2874A6",
                hovertemplate="%{x|%d/%m · %Hh}<br>pluie %{y:.1f} mm"
                              "<extra></extra>")
    fig.add_scatter(x=series["valid_time"], y=series["t2m_c"], name="T2m",
                    yaxis="y2", mode="lines",
                    line=dict(color=_ink(), width=1.6, dash="dot"),
                    hovertemplate="%{x|%d/%m · %Hh}<br>T2m %{y:+.1f} °C"
                                  "<extra></extra>")
    apply_layout(
        fig, title=title, height="standard", legend="bottom", bottom=85,
        barmode="stack",
        yaxis=dict(title="mm éq. eau", rangemode="tozero"),
        yaxis2=dict(title="°C", overlaying="y", side="right", showgrid=False))
    return fig


def mf_member_box(dist, value_col, unit, title, seuils_h=None):
    """Dispersion des membres régionaux par fenêtre de cumul (boîte + points).

    ``dist`` : window (libellé), member, ``value_col``. Une boîte par fenêtre
    expose l'incertitude locale de l'ensemble ; ``seuils_h`` trace les paliers
    physiques (1/5/20 cm). None si aucune valeur exploitable."""
    if dist is None or dist.empty or not dist[value_col].notna().any():
        return None
    fig = go.Figure(go.Box(
        x=dist["window"], y=dist[value_col], boxpoints="all", jitter=0.4,
        pointpos=0, marker=dict(color="#2E86C1", size=5),
        line=dict(color="#2E86C1"), fillcolor=_rgba("#5DADE2", 0.25),
        hovertemplate="%{x}<br>membre : %{y:.1f} " + unit + "<extra></extra>"))
    for label, y in (seuils_h or {}).items():
        fig.add_hline(y=y, line_dash="dot", line_color=_ink(),
                      annotation_text=label, annotation_position="top left")
    return apply_layout(fig, title=title, height="standard", legend=None,
                        bottom=45, yaxis=dict(title=unit, rangemode="tozero"))


def ptype_strip(frise):
    """Frise catégorielle du type de précipitation AROME-PI (une tuile par
    échéance). ``frise`` : valid_time, categorie, label, code. Le code brut est
    lisible au survol (mapping ptype provisoire). None si vide."""
    if frise is None or frise.empty:
        return None
    colors = [_MF_PHASE_COLOR.get(c, "#AAB7B8") for c in frise["categorie"]]
    fig = go.Figure(go.Bar(
        x=frise["valid_time"], y=[1] * len(frise),
        marker=dict(color=colors, line=dict(color=_ink(), width=0.4)),
        customdata=np.stack([frise["label"], frise["code"]], axis=-1),
        hovertemplate="%{x|%d/%m · %Hh}<br>%{customdata[0]}"
                      "<br>code ptype %{customdata[1]:.0f}<extra></extra>"))
    return apply_layout(
        fig, height="strip", legend=None, hovermode="closest", bottom=35,
        bargap=0.1, xaxis=dict(title=None),
        yaxis=dict(visible=False, range=[0, 1], fixedrange=True))


def couleur_evenement(evenement):
    """Couleur d'un événement du bulletin, reprise des catégories de type de
    temps (la neige au sommet prend celle du scénario neigeux). None = sans
    couleur propre (précipitations : complément proche de « sec »)."""
    cle = "neigeux" if evenement == "neige" else evenement
    return _WEATHER_STYLE[cle][0] if cle in _WEATHER_STYLE else None


def revisions_chart(series):
    """Probas affichées d'une date fixe au fil des éditions (reconstruction
    par cycle), un tracé par événement. Trou = édition sans donnée classable
    (jamais tracé à 0) ; rond creux = édition partielle ; losange =
    composition des modèles changée. ``series`` = liste de
    (libellé, couleur, serie, visible) — serie = revisions.serie_revisions
    (≤ ~40 points) ; couleur None = encre du thème ; visible False = tracé
    replié dans la légende (activable au clic)."""
    fig = go.Figure()
    for nom, couleur, serie, visible in series:
        y = [None if p is None or pd.isna(p) else p * 100 for p in serie["proba"]]
        symboles = ["diamond" if c is True else
                    "circle-open" if d == "partiel" else "circle"
                    for c, d in zip(serie["composition_changee"],
                                    serie["disponibilite"])]
        delta = ["—" if d is None or pd.isna(d) else f"{d:+.0f} pts"
                 for d in serie["delta_pp"]]
        couleur = couleur or _ink()
        fig.add_scatter(
            x=serie["edition"], y=y, name=nom, mode="lines+markers",
            connectgaps=False, visible=True if visible else "legendonly",
            line=dict(color=couleur, width=2),
            marker=dict(symbol=symboles, size=8, color=couleur),
            customdata=np.column_stack([delta, serie["sources"], serie["detail"]]),
            hovertemplate=(f"{nom} · édition %{{x|%d/%m %Hh}} · %{{y:.0f}} % "
                           "(%{customdata[0]})<br>%{customdata[1]}"
                           "<br>oui/classables : %{customdata[2]}<extra></extra>"))
    return apply_layout(fig, height="compact", legend="bottom", hovermode="closest",
                        yaxis=dict(title="%", range=[0, 100]))
