# -*- coding: utf-8 -*-
"""Page « Bulletin neige » — lecture du CONTRAT par événement (contrat.py) :
une grille 7/15 jours et le détail de la date active, pour un lieu choisi.

Règles d'affichage :
  • chaque chiffre porte son événement, son seuil (ou sa définition), sa
    fenêtre et son état (partiel / périmée / git gelé / absent + motif) ;
  • « — » = aucune donnée classable (proba None), jamais confondu avec 0 % ;
  • la proba d'un ensemble est REPONDÉRÉE par modèle (logic.proba_ponderee,
    GEFS minoré à courte échéance), jamais la part brute des membres poolés ;
  • les cumuls PE (24 h glissantes) restent sur leur propre ligne, jamais
    fusionnés à un jour civil — d'où un écart assumé avec la tuile « type de
    temps » de la Vue d'ensemble, qui mêle PE-AROME aux globaux ;
  • la maille fine (deux modèles déterministes, sans poids calibrés) se lit
    en nombre de modèles, pas en pourcentage.

Mémoire : la page ne lit que le contrat (quelques centaines de lignes, cache
par heure pleine) ; aucun accès aux membres hors de l'agrégat partagé."""

import pandas as pd
import streamlit as st

from apps.snow import snow_config as SC
from ...data.db import hd_signature, mf_local_signature, mf_regional_signature
from ...runtime import LOCAL_TZ
from . import logic
from .charts import revisions_chart
from .contrat import contrat, jour_civil
from .revisions import revisions
from .weather_type import PRECIP_BRUIT_MM_JOUR, PRECIP_PLUIE_SIGNIFICATIVE_MM_JOUR
from core.ui.components import empty_state, kpi_row, page_header, risk_calendar

_B = f"{PRECIP_BRUIT_MM_JOUR:.1f}".replace(".", ",")
_P = f"{PRECIP_PLUIE_SIGNIFICATIVE_MM_JOUR:.1f}".replace(".", ",")

# Événements ensemble affichés par lieu : (événement du contrat, libellé,
# définition). Le premier est le chiffre de la grille. Le contrat ne porte que
# ce que le pipeline collecte : type de temps et précipitation au village,
# neige au sommet (cf. snow_config.ENS_VARIABLES).
_EVENEMENTS = {
    "village": [
        ("neigeux", "Scénario neigeux", f"≥ {_B} mm/j, masse d'air froide"),
        ("pluvieux", "Scénario pluvieux", f"≥ {_P} mm/j, redoux"),
        ("mixte", "Scénario mixte", "trace ou profil contradictoire"),
        ("sec", "Temps sec", f"< {_B} mm/j"),
        ("precip", "Précipitations", None),
    ],
    "sommet": [("neige", "Neige", None)],
}
_COURT = {"neigeux": "neige", "pluvieux": "pluie", "mixte": "mixte",
          "sec": "sec", "precip": "précip.", "neige": "neige"}
_GLYPHES = (("partiel", "◐"), ("périmée", "⌛"), ("git gelé", "⎇"))


def _pct(p):
    return "—" if p is None else f"{p * 100:.0f} %"


def _seuil(row):
    s = f"{row['seuil']:g}".replace(".", ",")
    return f"≥ {s} {row['unite']}"


def _etats(row):
    """États lisibles d'une ligne (texte, sans couleur) : le motif d'absence
    ou de couverture partielle est toujours repris tel quel."""
    if row["disponibilite"] == "absent":
        return [f"absent : {row['motif']}"]
    out = []
    if row["disponibilite"] == "partiel":
        out.append(f"partiel : {row['motif']}")
    if row["fraicheur"] == "périmée":
        out.append("périmée")
    if row["origine"] == "git_gele":
        out.append("git gelé")
    return out


def _glyphes(etats):
    return " ".join(g for mot, g in _GLYPHES if any(e.startswith(mot) for e in etats))


def _fenetre(row):
    if row["support"] == "cumul_24h_glissant":
        return f"24 h glissantes jusqu'au {row['fin']:%a %d à %H:%M}"
    return f"jour civil du {row['debut']:%a %d %b} ({row['heures_attendues']} h)"


def _detail_modeles(par_modele):
    return " · ".join(f"{m} {v['oui']}/{v['classables']}"
                      for m, v in par_modele.items() if v["classables"]) or None


def _carte(row, libelle, definition, valeur):
    etats = _etats(row)
    return {"label": f"{libelle} · {definition or _seuil(row)}", "valeur": valeur,
            "sub": _fenetre(row), "note": " · ".join(etats) or None,
            "note_niveau": "warn" if etats else None,
            "aide": _detail_modeles(row["par_modele"])}


def _avance(jour, j0):
    return int((pd.Timestamp(jour) - j0) / pd.Timedelta(days=1))


def _selecteur_date(jours):
    """Date active conservée en session : changer de lieu la garde ; une date
    sortie des options (horizon réduit, nouveau J0) est ramenée au premier
    jour avant la création du widget."""
    if st.session_state.get("bulletin_date") not in jours:
        st.session_state["bulletin_date"] = jours[0]
    return st.radio("Date", jours, key="bulletin_date", horizontal=True,
                    format_func=lambda d: f"{d:%a %d}")


def _section_revisions(sig, site, jour, evenements):
    """Évolution de la proba affichée pour la date active, au fil des
    éditions reconstruites (revisions.py) : écart en points entre éditions
    consécutives, provenance au survol, trous et changements de modèles
    visibles."""
    st.markdown("**Révisions — reconstruction par cycle**")
    libelles = {e: lib for e, lib, _ in evenements}
    if st.session_state.get("bulletin_evt_revision") not in libelles:
        st.session_state["bulletin_evt_revision"] = evenements[0][0]
    evt = st.radio("Événement suivi", list(libelles), key="bulletin_evt_revision",
                   horizontal=True, format_func=libelles.get)
    serie = revisions(sig, site, evt, jour)
    valides = serie.dropna(subset=["proba"])
    if len(valides) < 2:
        empty_state("Historique insuffisant : "
                    + ("une seule édition reconstructible" if len(valides)
                       else "aucune édition n'atteint encore ce jour")
                    + " dans la fenêtre des membres conservés.")
        return
    st.plotly_chart(revisions_chart(serie), width="stretch")
    dernier = serie.iloc[-1]
    delta = dernier["delta_pp"]
    resume = [f"{len(serie)} éditions",
              f"{int(serie['proba'].isna().sum())} trou(s)",
              f"{int((serie['composition_changee'] == True).sum())} "  # noqa: E712
              "changement(s) de modèles"]
    if delta is not None and pd.notna(delta):
        resume.insert(0, f"dernier écart {delta:+.0f} pts")
    st.caption(" · ".join(resume) + ". Chaque point = le bulletin tel qu'à "
               "l'arrivée d'un run (dernier run de chaque modèle à cet instant), "
               "pondéré selon l'échéance vue ce jour-là — le dernier point peut "
               "donc différer un peu de la case du jour. ○ partiel · ◆ modèles "
               "changés · trou = aucune donnée (≠ 0 %).")


def page_bulletin(runs, sig):
    page_header("Bulletin neige — Megève", eyebrow="Suivi",
                sub="Chances par jour et par lieu, chacune avec son seuil, sa "
                    "fenêtre et l'état des données.")
    # Heure pleine prise en UTC puis convertie : jamais d'heure locale ambiguë.
    heure = pd.Timestamp.now(tz="UTC").floor("h").tz_convert(LOCAL_TZ)
    c = contrat(sig, hd_signature(), mf_local_signature(),
                mf_regional_signature(), heure)
    j0 = heure.tz_localize(None).normalize()

    col_site, col_h = st.columns(2)
    site = col_site.radio("Lieu", SC.SITE_CODES, key="bulletin_site",
                          horizontal=True,
                          format_func=lambda s: SC.SITE_BY_CODE[s]["nom"])
    horizon = col_h.radio("Horizon", (7, 15), key="bulletin_horizon",
                          horizontal=True, format_func=lambda n: f"{n} jours")

    ens = c[(c["bloc"] == "ensemble") & (c["site"] == site)].copy()
    ens["jour"] = ens["debut"].map(lambda d: d.tz_localize(None))
    ens["proba_aff"] = [logic.proba_ponderee(pm, _avance(j, j0))
                        for pm, j in zip(ens["par_modele"], ens["jour"])]
    evenements = _EVENEMENTS[site]
    jours = sorted(pd.Timestamp(j) for j in ens["jour"].unique())[:horizon]
    if not jours:
        return
    par = {(r.evenement, r.jour): r for r in ens.itertuples(index=False)}

    # ----------------------------------------------------------- Grille --
    principal, libelle, definition = evenements[0]
    seuil = definition or _seuil(par[(principal, jours[0])]._asdict())
    st.markdown(f"**{libelle} · {seuil}** — ECMWF/AIFS/GEFS pondérés, "
                "un jour civil par case")
    cases = []
    for j in jours:
        r = par[(principal, j)]._asdict()
        autres = " · ".join(
            f"{_COURT[e]} {_pct(par[(e, j)].proba_aff)}" for e, *_ in evenements[1:])
        cases.append({"date": f"{j:%a %d}", "valeur": _pct(r["proba_aff"]),
                      "sub": autres or None, "flag": _glyphes(_etats(r)) or None,
                      "niveau": logic.niveau_proba(r["proba_aff"]),
                      "aide": " · ".join(_etats(r)) or None})
    risk_calendar(cases)
    st.caption("◐ partiel · ⌛ périmée · ⎇ git gelé · — aucune donnée "
               "(distinct de 0 %). Les événements ne s'excluent pas : leur "
               "total peut dépasser 100 %.")

    # ---------------------------------------------------- Date active --
    jour = _selecteur_date(jours)
    st.subheader(f"{SC.SITE_BY_CODE[site]['nom']} — {jour:%A %d %B}")
    kpi_row([_carte(par[(e, jour)]._asdict(), lib, d,
                    _pct(par[(e, jour)].proba_aff)) for e, lib, d in evenements])

    fine = c[(c["bloc"] == "maille_fine") & (c["site"] == site)]
    fine = fine[fine["debut"].map(lambda d: d.tz_localize(None)) == jour]
    if not fine.empty:
        st.markdown("**Maille fine (AROME HD, ICON-D2) — modèles déterministes**")
        kpi_row([_carte(r, f"Maille fine · {r['evenement']}", None,
                        "—" if pd.isna(r["proba"])
                        else f"{r['membres_oui']}/{r['membres_classables']} modèles")
                 for r in fine.to_dict("records")])

    reg = c[(c["bloc"] == "regional") & (c["site"] == site) & c["fin"].notna()]
    reg = reg[jour_civil(reg["fin"].map(lambda d: d.tz_localize(None))) == jour]
    if not reg.empty:
        st.markdown("**Ensembles Météo-France (PE-AROME, PE-ARPEGE) — "
                    "cumuls sur 24 h glissantes**")
        kpi_row([_carte(r, f"Météo-France · {r['evenement']}", None,
                        _pct(logic.proba_ponderee(r["par_modele"],
                                                  _avance(jour, j0))))
                 for r in reg.to_dict("records")])
    else:
        # Absence rendue visible, jamais un bloc qui disparaît en silence.
        st.caption("Ensembles Météo-France (PE-AROME, PE-ARPEGE) : aucune "
                   "échéance de cumul 24 h ne se termine ce jour-là.")

    _section_revisions(sig, site, jour, evenements)

    st.caption("Coupe horaire 48 h, cumuls détaillés et limite pluie-neige : "
               "page **Vue d'ensemble neige**. Survoler une carte détaille les "
               "membres « oui » / classables par modèle.")
