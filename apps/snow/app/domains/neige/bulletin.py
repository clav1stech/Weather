# -*- coding: utf-8 -*-
"""Page « Bulletin neige » — lecture du CONTRAT par événement (contrat.py),
pour un lieu choisi, dans l'ordre de lecture de la maquette :
  1. en-tête (Megève + lieu) puis bandeau de la date active : scénario
     dominant, dernière édition, fraîcheur et origine des données, cartes par
     événement (ensemble, maille fine, Météo-France) ;
  2. « Comparer les prochains jours » : grille 7/15 jours, date active,
     tableau complet des probabilités ;
  3. côte à côte, « Évolution de la prévision » (révisions par cycle de la
     date active) et « Pluie et neige par altitude » (coupe maille fine) ;
  4. « Sources et couverture » repliable.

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
    en nombre de modèles, pas en pourcentage ;
  • teinte des cases = proba seule ; la teinte du bandeau = état des données
    seul (accent si frais et lu dans le magasin, avertissement sinon).

Mémoire : la page ne lit que le contrat (quelques centaines de lignes, cache
par heure pleine) et la coupe maille fine déterministe déjà cachée par la Vue
d'ensemble ; aucun accès aux membres hors de l'agrégat partagé."""

import pandas as pd
import streamlit as st

from apps.snow import snow_config as SC
from ...data.db import (hd_signature, load_hd, mf_local_signature,
                        mf_regional_signature)
from ...runtime import LOCAL_TZ
from . import logic
from .charts import couleur_evenement, revisions_chart
from .contrat import contrat, jour_civil
from .page import profil_maille_fine
from .revisions import revisions
from .weather_type import PRECIP_BRUIT_MM_JOUR, PRECIP_PLUIE_SIGNIFICATIVE_MM_JOUR
from core.ui.components import (badge, cell_grid, empty_state, kpi_row,
                                page_header, risk_calendar, status_banner)
from core.ui.dates import date_fr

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
# Catégories EXCLUSIVES par membre (type de temps au village) : leur proba
# repondérée désigne un scénario dominant sans seuil d'interprétation.
_SCENARIOS = ("neigeux", "pluvieux", "mixte", "sec")
_GLYPHES = (("partiel", "◐"), ("périmée", "⌛"), ("git gelé", "⎇"))
_LEGENDE_GLYPHES = ("◐ partiel · ⌛ périmée · ⎇ git gelé · — aucune donnée "
                    "(distinct de 0 %)")

# Coupe par altitude : créneaux de 6 h couvrant toute la journée (aucune heure
# omise) — constante d'AFFICHAGE, pas un seuil météo.
_CRENEAU_H = 6
_PHASES = {"neige": "Neige", "pluie": "Pluie", "mixte": "Mixte", "sec": "Sec"}


def _pct(p):
    return "—" if p is None else f"{p * 100:.0f} %"


def _seuil(row):
    s = f"{row['seuil']:g}".replace(".", ",")
    return f"≥ {s} {row['unite']}"


def _etats(row):
    """États lisibles d'une ligne (texte, sans couleur) : le motif d'absence
    ou de couverture partielle est toujours repris tel quel."""
    out = []
    if row["disponibilite"] != "ok":
        out.append(f"{row['disponibilite']} : {row['motif']}")
    if row["fraicheur"] == "périmée":
        out.append("périmée")
    if row["origine"] == "git_gele":
        out.append("git gelé")
    return out


def _glyphes(etats):
    return " ".join(g for mot, g in _GLYPHES if any(e.startswith(mot) for e in etats))


def _fenetre(row):
    if row["support"] == "cumul_24h_glissant":
        return f"24 h glissantes jusqu'au {date_fr(row['fin'], '%a %d à %H:%M')}"
    return f"jour civil du {date_fr(row['debut'], '%a %d %b')} ({row['heures_attendues']} h)"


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


def _libelle_site(code):
    s = SC.SITE_BY_CODE[code]
    return f"{s.get('nom_court', s['nom'])} · {s['alt']:,} m".replace(",", " ")


# --------------------------------------------------------------------------- #
#  1. Bandeau de la date active
# --------------------------------------------------------------------------- #
def _scenario(site, par, jour, evenements):
    """Phrase-titre : au village, la catégorie de plus forte proba affichée
    (catégories exclusives, aucun seuil ajouté) ; au sommet, l'événement
    unique. Rien de classable → le dit, jamais « 0 % »."""
    if site == "village":
        probas = [(par[(e, jour)].proba_aff, lib) for e, lib, _ in evenements
                  if e in _SCENARIOS and par[(e, jour)].proba_aff is not None]
        if not probas:
            return "aucun scénario classable"
        p, lib = max(probas, key=lambda x: x[0])
        return f"{lib.lower()} dominant ({_pct(p)})"
    e, lib, d = evenements[0]
    r = par[(e, jour)]._asdict()
    return f"{lib} {d or _seuil(r)} : {_pct(r['proba_aff'])}"


def _etat_donnees(ens):
    """(texte, niveau) de l'état des données du bloc ensemble : dernière
    édition par modèle, fraîcheur et origine — portés par le bloc entier,
    identiques d'un jour à l'autre."""
    avec = ens[ens["sources"].map(len) > 0]
    if avec.empty:
        return "Aucun run d'ensemble ne couvre ces jours.", "warn"
    r = avec.iloc[0]
    runs = " · ".join(f"{m} {pd.Timestamp(t):%d/%m %Hh}" for m, t, _ in r["sources"])
    reserves = []
    if r["fraicheur"] == "périmée":
        reserves.append("⌛ données périmées")
    reserves.append("⎇ copie git gelée" if r["origine"] == "git_gele"
                    else "magasin de données")
    niveau = "warn" if r["fraicheur"] == "périmée" or r["origine"] == "git_gele" \
        else "info"
    return f"Dernière édition : {runs} · " + " · ".join(reserves), niveau


def _bandeau(into, site, par, jour, evenements, ens, c, j0):
    texte, niveau = _etat_donnees(ens)
    status_banner(f"{date_fr(jour, '%A %d %B')} · {SC.SITE_BY_CODE[site]['nom']} — "
                  f"{_scenario(site, par, jour, evenements)}",
                  sub=texte, niveau=niveau, into=into)
    kpi_row([_carte(par[(e, jour)]._asdict(), lib, d,
                    _pct(par[(e, jour)].proba_aff)) for e, lib, d in evenements],
            into=into)

    fine = c[(c["bloc"] == "maille_fine") & (c["site"] == site)]
    fine = fine[fine["debut"].map(lambda d: d.tz_localize(None)) == jour]
    if not fine.empty:
        into.markdown("**Maille fine (AROME HD, ICON-D2) — modèles déterministes**")
        kpi_row([_carte(r, f"Maille fine · {r['evenement']}", None,
                        "—" if pd.isna(r["proba"])
                        else f"{r['membres_oui']}/{r['membres_classables']} modèles")
                 for r in fine.to_dict("records")], into=into)

    reg = c[(c["bloc"] == "regional") & (c["site"] == site) & c["fin"].notna()]
    reg = reg[jour_civil(reg["fin"].map(lambda d: d.tz_localize(None))) == jour]
    if not reg.empty:
        into.markdown("**Ensembles Météo-France (PE-AROME, PE-ARPEGE) — "
                      "cumuls sur 24 h glissantes**")
        kpi_row([_carte(r, f"Météo-France · {r['evenement']}", None,
                        _pct(logic.proba_ponderee(r["par_modele"],
                                                  _avance(jour, j0))))
                 for r in reg.to_dict("records")], into=into)
    else:
        # Absence rendue visible, jamais un bloc qui disparaît en silence.
        into.caption("Ensembles Météo-France (PE-AROME, PE-ARPEGE) : aucune "
                     "échéance de cumul 24 h ne se termine ce jour-là.")
    with into.expander("Lire les indicateurs"):
        st.caption("Les indicateurs sont des événements distincts qui peuvent "
                   "survenir le même jour : leur total peut dépasser 100 %. "
                   "Ensemble : ECMWF/AIFS/GEFS pondérés par modèle, un jour "
                   "civil. Survoler une carte détaille les membres « oui » / "
                   f"classables par modèle. {_LEGENDE_GLYPHES}.")


# --------------------------------------------------------------------------- #
#  2. Comparer les prochains jours
# --------------------------------------------------------------------------- #
def _date_active(jours):
    """Date active conservée en session : changer de lieu la garde ; une date
    sortie des options (horizon réduit, nouveau J0) est ramenée au premier
    jour — AVANT la grille (jour marqué) et avant la création du widget."""
    if st.session_state.get("bulletin_date") not in jours:
        st.session_state["bulletin_date"] = jours[0]
    return st.session_state["bulletin_date"]


def _tableau(par, jours, evenements):
    """Tous les événements × jours, mêmes chiffres que les cases."""
    return pd.DataFrame(
        {date_fr(j, '%a %d'): [_pct(par[(e, j)].proba_aff) for e, *_ in evenements]
         for j in jours},
        index=pd.Index([lib for _, lib, _ in evenements], name="Événement"))


def _section_jours(par, horizon_jours, evenements):
    """Renvoie la date active. Le sélecteur d'horizon vit dans l'en-tête de
    section ; les jours affichés en dépendent."""
    tete, choix = st.columns([3, 1], vertical_alignment="bottom")
    tete.subheader("Comparer les prochains jours")
    horizon = choix.segmented_control(
        "Horizon", (7, 15), key="bulletin_horizon", default=7, required=True,
        format_func=lambda n: f"{n} jours", label_visibility="collapsed")
    jours = horizon_jours[:horizon]
    principal, libelle, definition = evenements[0]
    seuil = definition or _seuil(par[(principal, jours[0])]._asdict())
    tete.caption(f"{libelle} · {seuil} — ECMWF/AIFS/GEFS pondérés, un jour "
                 "civil par case ; les autres événements en dessous.")

    actif = _date_active(jours)
    cases = []
    for j in jours:
        r = par[(principal, j)]._asdict()
        autres = " · ".join(
            f"{_COURT[e]} {_pct(par[(e, j)].proba_aff)}" for e, *_ in evenements[1:])
        cases.append({"date": date_fr(j, '%a %d'), "valeur": _pct(r["proba_aff"]),
                      "sub": autres or None, "flag": _glyphes(_etats(r)) or None,
                      "niveau": logic.niveau_proba(r["proba_aff"]),
                      "aide": " · ".join(_etats(r)) or None, "actif": j == actif})
    risk_calendar(cases)
    jour = st.pills("Date active", jours, key="bulletin_date", required=True,
                    format_func=lambda d: date_fr(d, '%a %d'))
    st.caption(f"{_LEGENDE_GLYPHES}. Les événements ne s'excluent pas : leur "
               "total peut dépasser 100 %.")
    with st.expander("Tableau des probabilités par jour"):
        st.dataframe(_tableau(par, jours, evenements), width="stretch")
    return jour


# --------------------------------------------------------------------------- #
#  3a. Évolution de la prévision
# --------------------------------------------------------------------------- #
def _section_revisions(sig, site, jour, evenements):
    """Évolution des probas affichées pour la date active, au fil des
    éditions reconstruites (revisions.py), un tracé par événement : écart en
    points entre éditions consécutives, provenance au survol, trous et
    changements de modèles visibles. Les précipitations (proches du
    complément de « sec ») restent repliées dans la légende."""
    principal = evenements[0][0]
    series = revisions(sig, site, tuple(e for e, *_ in evenements), jour)
    valides = {e: s.dropna(subset=["proba"]) for e, s in series.items()}
    ref = series[principal]

    tete, ecart = st.columns([3, 1], vertical_alignment="top")
    tete.subheader("Évolution de la prévision")
    n_max = max(len(v) for v in valides.values())
    if n_max < 2:
        tete.caption(f"{date_fr(jour, '%A %d %B')} · même journée cible")
        empty_state("Historique insuffisant : "
                    + ("une seule édition reconstructible" if n_max
                       else "aucune édition n'atteint encore ce jour")
                    + " dans la fenêtre des membres conservés.")
        return
    tete.caption(f"{date_fr(jour, '%A %d %B')} · {len(ref)} éditions, même journée cible")
    delta = ref["delta_pp"].iloc[-1] if len(ref) else None
    if delta is not None and pd.notna(delta):
        badge(f"{_COURT[principal]} {delta:+.0f} pts", niveau="info", into=ecart)

    st.plotly_chart(revisions_chart(
        [(lib, couleur_evenement(e), series[e], e != "precip")
         for e, lib, _ in evenements if len(valides[e]) >= 2]), width="stretch")
    dernier = {e: s.iloc[-1] for e, s in series.items() if len(s)}
    fin = max(d["edition"] for d in dernier.values())
    valeurs = " · ".join(f"{_COURT[e]} {_pct(d['proba'])}"
                         for e, d in dernier.items() if d["edition"] == fin)
    resume = [f"{int(ref['proba'].isna().sum())} trou(s)",
              f"{int((ref['composition_changee'] == True).sum())} "  # noqa: E712
              "changement(s) de modèles"]
    st.caption(f"Dernière édition {fin:%d/%m %Hh} · {valeurs}. "
               + " · ".join(resume) + ". Chaque point = le bulletin tel qu'à "
               "l'arrivée d'un run (dernier run de chaque modèle à cet instant), "
               "pondéré selon l'échéance vue ce jour-là — le dernier point peut "
               "donc différer un peu de la case du jour. ○ partiel · ◆ modèles "
               "changés · trou = aucune donnée (≠ 0 %).")


# --------------------------------------------------------------------------- #
#  3b. Pluie et neige par altitude
# --------------------------------------------------------------------------- #
def creneaux_phase(profil_jour, creneau_h=_CRENEAU_H):
    """Coupe horaire d'UN jour → (colonnes, lignes) de la grille par altitude.

    Lecture seule de la phase horaire déjà calculée (weather_type) : un
    créneau prend la phase non sèche qu'il contient, « Mixte » si neige et
    pluie s'y côtoient (ou phase mixte directe), « Sec » si toutes ses heures
    sont sèches, « — » (vide) sans aucune heure — jamais « Sec » par défaut.
    Une valeur à t cumule ]t − 1 h, t] : elle va au créneau de t − 1 h.
    Lignes dans l'ordre croissant des altitudes ; quantités au survol."""
    debuts = range(0, 24, creneau_h)
    colonnes = [f"{h:02d} h" for h in debuts]
    p = profil_jour.assign(
        _cr=(pd.to_datetime(profil_jour["valid_time"])
             - pd.Timedelta(hours=1)).dt.hour // creneau_h * creneau_h)
    lignes = []
    for alt in sorted(p["altitude_m"].unique()):
        cellules = []
        for h in debuts:
            g = p[(p["altitude_m"] == alt) & (p["_cr"] == h)]
            if g.empty:
                cellules.append({"texte": "—", "vide": True,
                                 "aide": f"{h:02d}–{h + creneau_h:02d} h : aucune "
                                         "échéance dans la fenêtre"})
                continue
            phases = set(g["phase"]) - {"sec"}
            phase = ("sec" if not phases else phases.pop() if len(phases) == 1
                     else "mixte")
            neige = pd.to_numeric(g["neige_cm"], errors="coerce").sum()
            pluie = pd.to_numeric(g["pluie_mm"], errors="coerce").sum()
            cellules.append({
                "texte": _PHASES.get(phase, phase),
                "couleur": None if phase == "sec" else couleur_evenement(
                    {"neige": "neigeux", "pluie": "pluvieux"}.get(phase, phase)),
                "aide": (f"{h:02d}–{h + creneau_h:02d} h · neige {neige:.1f} cm · "
                         f"pluie {pluie:.1f} mm · {len(g)} h").replace(".", ",")})
        lignes.append((f"{alt:,.0f} m".replace(",", " "), cellules))
    return colonnes, lignes


def _section_altitude(jour, heure):
    st.subheader("Pluie et neige par altitude")
    st.caption(f"{date_fr(jour, '%A %d %B')} · scénario à maille fine (AROME-PI/IFS, "
               "AROME HD, ICON-D2)")
    profil, _, _ = profil_maille_fine(load_hd(hd_signature()), mf_local_signature(),
                                      heure.tz_localize(None))
    if not profil.available:
        empty_state(profil.reason or "Maille fine indisponible.")
        return
    d = profil.daily
    du_jour = d[pd.to_datetime(d["date"]) == jour]
    if du_jour.empty:
        empty_state("Maille fine hors couverture pour cette date "
                    "(fenêtre glissante de 48 h).")
        return
    cell_grid(*creneaux_phase(du_jour))
    st.caption(f"Créneaux de {_CRENEAU_H} h : phase horaire aux quatre altitudes, "
               "« Mixte » = neige et pluie dans le même créneau, « — » = hors "
               "fenêtre ; quantités au survol. Premier et dernier jours "
               "partiels (fenêtre glissante de 48 h).")


# --------------------------------------------------------------------------- #
#  Page
# --------------------------------------------------------------------------- #
def page_bulletin(runs, sig):
    tete, choix = st.columns([1, 1], vertical_alignment="bottom")
    page_header("Megève", eyebrow="Haute-Savoie · Bulletin neige", into=tete)
    site = choix.segmented_control(
        "Lieu", SC.SITE_CODES, key="bulletin_site", default=SC.SITE_CODES[0],
        required=True, format_func=_libelle_site, label_visibility="collapsed")
    # Heure pleine prise en UTC puis convertie : jamais d'heure locale ambiguë.
    heure = pd.Timestamp.now(tz="UTC").floor("h").tz_convert(LOCAL_TZ)
    c = contrat(sig, hd_signature(), mf_local_signature(),
                mf_regional_signature(), heure)
    j0 = heure.tz_localize(None).normalize()

    ens = c[(c["bloc"] == "ensemble") & (c["site"] == site)].copy()
    ens["jour"] = ens["debut"].map(lambda d: d.tz_localize(None))
    ens["proba_aff"] = [logic.proba_ponderee(pm, _avance(j, j0))
                        for pm, j in zip(ens["par_modele"], ens["jour"])]
    evenements = _EVENEMENTS[site]
    tous_jours = sorted(pd.Timestamp(j) for j in ens["jour"].unique())[:15]
    if not tous_jours:
        empty_state("Aucune ligne de bulletin pour ce lieu — en attente des "
                    "premières données d'ensemble.")
        return
    par = {(r.evenement, r.jour): r for r in ens.itertuples(index=False)}

    # Le bandeau dépend de la date active, choisie plus bas : son conteneur
    # est réservé ici pour garder l'ordre de lecture.
    bandeau = st.container(border=True)
    with st.container(border=True):
        jour = _section_jours(par, tous_jours, evenements)
    _bandeau(bandeau, site, par, jour, evenements, ens, c, j0)

    gauche, droite = st.columns([1.45, 1])
    with gauche.container(border=True):
        _section_revisions(sig, site, jour, evenements)
    with droite.container(border=True):
        _section_altitude(jour, heure)

    with st.expander("Sources et couverture"):
        st.caption("Ensemble ECMWF/AIFS/GEFS : proba repondérée par modèle "
                   "(GEFS minoré à courte échéance), un jour civil par case. "
                   "Maille fine : modèles déterministes, lus en nombre de "
                   "modèles. Météo-France PE-AROME/PE-ARPEGE : cumuls sur "
                   "24 h glissantes, jamais rangés dans un jour civil. Coupe "
                   "horaire 48 h, cumuls détaillés et limite pluie-neige : "
                   f"page **Vue d'ensemble neige**. {_LEGENDE_GLYPHES}.")
    st.caption("Heures locales · Europe/Paris")
