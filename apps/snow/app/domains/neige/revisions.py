# -*- coding: utf-8 -*-
"""Révisions de probabilité du bulletin neige pour une date fixe —
« reconstruction par cycle ».

Une ÉDITION = le bulletin tel qu'il se présentait à l'instant T d'arrivée d'un
run : pour chaque modèle, son dernier run de date ≤ T (jamais un run
postérieur — aucune fuite d'information future). Un point par instant de run
présent dans l'agrégat des membres, donc borné par la fenêtre de lecture
`ENS_MEMBERS_WINDOW_DAYS` (≈ 4 cycles × 10 j).

Chaque point applique EXACTEMENT les règles du contrat (`votes_ensemble`,
`_ligne` : jour civil, membres incomplets comptés, partiel) puis la proba
affichée du bulletin (`logic.proba_ponderee`). L'avance qui fixe les poids des
modèles se compte depuis le jour de l'ÉDITION (ce qu'on aurait vu alors) : le
dernier point peut donc différer légèrement de la case du jour si aucun run
n'est arrivé aujourd'hui.

Comparabilité : site, événement, seuil, support (jour civil) et méthode
(`METHODE_REVISIONS`) sont fixes sur toute une série. Une édition sans membre
classable vaut None (trou, jamais 0) ; les éditions de tête qui n'atteignent
pas encore le jour sont hors portée et retirées. Un changement de l'ensemble
des modèles classables est marqué (`composition_changee`) : un saut peut
venir de là plutôt que de la météo.

Mémoire : seul l'agrégat partagé (`agregat_membres`) est lu, réduit au jour
visé avant toute boucle ; la série (≤ ~40 lignes) est cachée par entrées
bornées. Les membres bruts ne sont jamais relus."""

import pandas as pd
import streamlit as st

from . import logic
from .contrat import _ligne, agregat_membres, bornes_jour, votes_ensemble

# Version de la méthode de reconstruction : deux points ne se comparent que
# sous la même version.
METHODE_REVISIONS = "v1"

COLONNES_REV = ["edition", "proba", "delta_pp", "disponibilite", "motif",
                "heures_couvertes", "composition", "composition_changee",
                "sources", "detail", "methode"]


def _fmt_run(r):
    return f"{pd.Timestamp(r):%d/%m %Hh}"


def series_revisions(agg, site, evenements, jour):
    """{événement: série des éditions} pour (site, jour civil `jour`), fonction
    pure : les votes d'une édition couvrent tous les événements, un seul passage
    suffit. `agg` = agregat_membres_jour (heure de Paris naïve). Série =
    DataFrame COLONNES_REV ; vide si aucune édition n'atteint le jour (ou
    événement non défini au site, motif dans `attrs["motif"]`)."""
    if agg is None or agg.empty:
        return {e: pd.DataFrame(columns=COLONNES_REV) for e in evenements}
    jour = pd.Timestamp(jour).normalize()
    # Runs de TOUTE la fenêtre : le dernier run ≤ T d'un modèle compte même
    # s'il n'atteint pas le jour (le bulletin d'alors l'affichait absent).
    runs = agg[["model", "run_date"]].drop_duplicates()
    runs = runs.assign(model=runs["model"].astype(str))
    du_jour = agg[agg["jour"] == jour]
    cles_jour = pd.MultiIndex.from_arrays(
        [du_jour["model"].astype(str), du_jour["run_date"]])
    debut, fin, attendues = bornes_jour(jour)
    points = {e: [] for e in evenements}
    motifs = {}
    for t in sorted(runs["run_date"].unique()):
        edition = runs[runs["run_date"] <= t].groupby("model")["run_date"].max()
        sel = du_jour[cles_jour.isin(list(edition.items()))]
        votes = votes_ensemble(sel)
        s = sel[sel["site"] == site]
        totaux = s.groupby("model", observed=True)["member"].nunique().to_dict()
        avance = max(0, (jour - pd.Timestamp(t).normalize()).days)
        sources = " · ".join(f"{m} {_fmt_run(r)}" for m, r in edition.items())
        for evenement in evenements:
            v = votes[(site, evenement)]
            if isinstance(v, str):
                motifs[evenement] = v
                continue
            cle = {"bloc": "ensemble", "site": site, "evenement": evenement,
                   "support": "jour_civil", "debut": debut, "fin": fin}
            ligne = _ligne(cle, v, totaux, attendues, [], None, None,
                           "aucun run de l'édition n'atteint ce jour")
            pm = ligne["par_modele"]
            compo = tuple(sorted(m for m, x in pm.items() if x["classables"]))
            points[evenement].append({
                "edition": pd.Timestamp(t),
                "proba": logic.proba_ponderee(pm, avance),
                "disponibilite": ligne["disponibilite"], "motif": ligne["motif"],
                "heures_couvertes": ligne["heures_couvertes"],
                "composition": compo, "sources": sources,
                "detail": " · ".join(f"{m} {x['oui']}/{x['classables']}"
                                     for m, x in pm.items() if x["classables"]),
                "methode": METHODE_REVISIONS})

    out = {}
    for evenement in evenements:
        out[evenement] = _serie(points[evenement])
        if evenement in motifs:
            out[evenement].attrs["motif"] = motifs[evenement]
    return out


def serie_revisions(agg, site, evenement, jour):
    """Série d'un seul événement (cf. series_revisions)."""
    return series_revisions(agg, site, (evenement,), jour)[evenement]


def _serie(points):
    """Points d'un événement → DataFrame COLONNES_REV avec écarts."""
    # Éditions de tête hors portée retirées ; trous internes conservés.
    premier = next((i for i, p in enumerate(points) if p["proba"] is not None), None)
    if premier is None:
        return pd.DataFrame(columns=COLONNES_REV)
    points = points[premier:]
    # Écart seulement entre éditions CONSÉCUTIVES valides (un trou coupe la
    # comparaison) ; composition comparée au dernier point valide.
    dernier_valide = None
    for i, p in enumerate(points):
        p["delta_pp"] = p["composition_changee"] = None
        if p["proba"] is None:
            continue
        if dernier_valide is not None:
            p["composition_changee"] = p["composition"] != dernier_valide["composition"]
            if points[i - 1] is dernier_valide:
                p["delta_pp"] = (p["proba"] - dernier_valide["proba"]) * 100
        dernier_valide = p
    return pd.DataFrame(points, columns=COLONNES_REV)


@st.cache_data(show_spinner=False, max_entries=32)
def revisions(sig, site, evenements, jour):
    """Séries cachées par (signature des membres, site, événements, jour) : un
    changement de date ne relit rien, il filtre l'agrégat partagé. 32 entrées =
    2 lieux × 15 jours."""
    return series_revisions(agregat_membres(sig), site, evenements, jour)
