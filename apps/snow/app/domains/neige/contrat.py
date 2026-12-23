# -*- coding: utf-8 -*-
"""Contrat par événement du bulletin neige : UNE ligne par (bloc, site,
événement, seuil, support, fenêtre), avec sa couverture et ses sources.

Chaque ligne dit QUOI (événement, seuil, unité), SUR QUELLE FENÊTRE (support,
bornes en heure de Paris avec fuseau, heures attendues/couvertes), À PARTIR DE
QUOI (membres par modèle, sources (modèle, run, origine)) et AVEC QUELLE
QUALITÉ, sur trois axes indépendants :
  • disponibilite : ok / partiel / absent (+ motif) ;
  • fraicheur     : fraîche / périmée (seuils PEREMPTION_* de snow_config) ;
  • origine       : magasin / git_gele (source effectivement lue).
`proba` vaut None quand rien n'est classable, jamais 0 : une probabilité
nulle est 0.0 avec la disponibilité `ok`.

Règles de fenêtre :
  • valeur horaire à t = cumul sur ]t − 1 h, t] → jour civil de t − 1 h
    (le cumul de 00:00 appartient à la veille) ;
  • jour civil de Paris = 23, 24 ou 25 heures selon le calendrier réel ; les
    deux 02:00 naïves du passage à l'heure d'hiver sont deux heures distinctes,
    comptées comme telles (on compte des lignes, jamais des horodatages) ;
  • J0 = journée civile PLEINE, passé du jour compris — exception assumée à la
    règle « KPI sur échéances à venir » (le dernier run couvre J0 dès 01:00) ;
  • cumuls PE (P1D) = support `cumul_24h_glissant`, bornes ]V − 24 h, V],
    jamais rangés dans un jour civil.

Membres incomplets COMPTÉS (le début de journée disponible reste informatif) :
`heures_couvertes` est la couverture du membre le moins couvert, et la ligne
passe `partiel` dès qu'un membre classable n'a pas toutes ses heures. Un
membre incomplet qui atteint déjà le seuil est un « oui » certain ; sous le
seuil, il compte « non » — c'est ce que `partiel` signale.

Blocs indépendants (ensemble, maille fine, Météo-France régional) : un bloc
absent produit ses lignes `absent` sans empêcher les autres.

Module de lecture seule, sans appel Streamlit hors décorateurs de cache.
Les membres ensemble sont réduits dès la lecture en un agrégat par
(modèle, run, membre, site, jour) — seul objet gardé en cache."""

import numpy as np
import pandas as pd
import streamlit as st

from apps.snow import snow_config as SC
from apps.snow.app.data.db import load_hd, load_mf_local, load_mf_regional, membres_par_run
from apps.snow.app.runtime import LOCAL_TZ

from .weather_type import (CATEGORIES, CLASSIFICATION_SITE, PRECIP_BRUIT_MM_JOUR,
                           RATIO_NEIGE_CM_PAR_MM, classify_member_day,
                           jour_civil)

COLONNES = [
    "bloc", "site", "evenement", "seuil", "unite", "support", "debut", "fin",
    "heures_attendues", "heures_couvertes", "membres_total",
    "membres_classables", "membres_oui", "par_modele", "sources",
    "disponibilite", "motif", "fraicheur", "origine", "proba",
]

JOUR_CIVIL = "jour_civil"
GLISSANT_24H = "cumul_24h_glissant"

# Événements à seuil : (événement, colonne de cumul, seuil, unité).
_EVT_NEIGE = ("neige", "neige", SC.SEUIL_NEIGE_JOUR_CM, "cm")
_EVT_PRECIP = ("precip", "precip", PRECIP_BRUIT_MM_JOUR, "mm")

# Cellule régionale PE : le village seul (cf. CLAUDE.md, PE-ARPEGE/PE-AROME).
_SITES_REGIONAUX = ("village",)

_CLES_AGREGAT = ["model", "run_date", "member", "site", "jour"]
# Colonnes des membres nécessaires à l'agrégat, seules lues.
_COLONNES_MEMBRES = ("run_date", "model", "member", "site", "valid_time",
                     "precip", "neige", "t850", "epaisseur")


# --------------------------------------------------------------------------- #
#  Calendrier
# --------------------------------------------------------------------------- #
def bornes_jour(jour):
    """(debut, fin, heures) du jour civil de Paris `jour` (naïf) : bornes avec
    fuseau, durée réelle 23/24/25 h. Minuit n'est jamais ambigu à Paris."""
    jour = pd.Timestamp(jour).normalize()
    debut = jour.tz_localize(LOCAL_TZ)
    fin = (jour + pd.Timedelta(days=1)).tz_localize(LOCAL_TZ)
    return debut, fin, int(round((fin - debut) / pd.Timedelta(hours=1)))


def _paris(ts):
    """Horodatage naïf heure de Paris → avec fuseau. Ambigu (02:00 du passage à
    l'heure d'hiver) → lecture heure d'été : ±1 h sans effet sur la péremption."""
    ts = pd.Timestamp(ts)
    return ts if ts.tzinfo else ts.tz_localize(LOCAL_TZ, ambiguous=True,
                                               nonexistent="shift_forward")


def _maintenant(now):
    return (pd.Timestamp.now(tz=LOCAL_TZ) if now is None
            else _paris(now).tz_convert(LOCAL_TZ))


def _jours(now, n):
    j0 = _maintenant(now).tz_localize(None).normalize()
    return [j0 + pd.Timedelta(days=i) for i in range(n)]


def _origine(df):
    return getattr(df, "attrs", {}).get("origine") if df is not None else None


# --------------------------------------------------------------------------- #
#  Agrégat des membres ensemble
# --------------------------------------------------------------------------- #
def agregat_membres_jour(members):
    """Membres horaires → une ligne par (modèle, run, membre, site, jour civil) :
    cumuls precip/neige (NaN si aucune heure valide, jamais 0 inventé), heures
    valides de chacun (`h_precip`, `h_neige`) et t850/épaisseur pondérées par
    la précipitation (comme `_precip_weighted` de weather_type).

    Traité run par run : la base des membres n'est jamais recopiée en entier,
    seule une tranche d'un run l'est à la fois."""
    if members is None or members.empty:
        return pd.DataFrame(columns=_CLES_AGREGAT + [
            "precip", "neige", "h_precip", "h_neige", "t850", "epaisseur"])
    parts = []
    for _, run in members.groupby("run_date", sort=False):
        w = run[["model", "run_date", "member", "site"]].copy()
        w["jour"] = jour_civil(run["valid_time"])
        w["precip"] = run["precip"]
        w["neige"] = run["neige"]
        pluie = run["precip"].where(run["precip"] > 0)
        for col in ("t850", "epaisseur"):
            poids = pluie.where(run[col].notna())
            w[f"{col}_pp"] = run[col] * poids
            w[f"{col}_p"] = poids
        g = w.groupby(_CLES_AGREGAT, observed=True, sort=False)
        a = g[["precip", "neige"]].sum(min_count=1)
        a[["h_precip", "h_neige"]] = g[["precip", "neige"]].count()
        s = g[["t850_pp", "t850_p", "epaisseur_pp", "epaisseur_p"]].sum()
        for col in ("t850", "epaisseur"):
            a[col] = s[f"{col}_pp"] / s[f"{col}_p"].where(s[f"{col}_p"] > 0)
        parts.append(a.reset_index())
    out = pd.concat(parts, ignore_index=True)
    out.attrs["origine"] = _origine(members)
    return out


@st.cache_resource(show_spinner=False, max_entries=1)
def agregat_membres(sig):
    """Agrégat journalier des membres, une instance partagée par signature
    (`sig` = db_signature, hashé), sur toute la fenêtre ENS_MEMBERS_WINDOW_DAYS.
    Construit run par run : les millions de lignes horaires ne sont jamais en
    mémoire ensemble."""
    parts = [agregat_membres_jour(run)
             for run in membres_par_run(sig, _COLONNES_MEMBRES)]
    if not parts:
        return agregat_membres_jour(None)
    out = pd.concat(parts, ignore_index=True)
    out.attrs["origine"] = _origine(parts[0])
    return out


# --------------------------------------------------------------------------- #
#  Construction d'une ligne
# --------------------------------------------------------------------------- #
def _ligne(cle, membres, totaux, attendues, sources, fraicheur, origine,
           motif_vide):
    """Une ligne du contrat depuis les votes `membres` (colonnes model,
    classable, oui, heures — une ligne par membre présent sur la fenêtre) et
    `totaux` {modèle: membres présents dans son run}."""
    cl = membres[membres["classable"].astype(bool)]
    par_modele = {str(m): {"total": int(n),
                           "classables": int((cl["model"] == m).sum()),
                           "oui": int(cl.loc[cl["model"] == m, "oui"].sum())}
                  for m, n in totaux.items()}
    n_cl = len(cl)
    couvertes = int(cl["heures"].min()) if n_cl else 0
    if not n_cl:
        dispo, motif, proba = "absent", motif_vide, None
    else:
        dispo = "ok" if couvertes >= attendues else "partiel"
        motif = None if dispo == "ok" else (
            f"{couvertes} h couvertes sur {attendues} pour le membre le moins couvert")
        proba = float(cl["oui"].sum()) / n_cl
    return {**cle, "heures_attendues": attendues, "heures_couvertes": couvertes,
            "membres_total": int(sum(totaux.values())),
            "membres_classables": n_cl, "membres_oui": int(cl["oui"].sum()),
            "par_modele": par_modele, "sources": sources,
            "disponibilite": dispo, "motif": motif,
            "fraicheur": fraicheur, "origine": origine, "proba": proba}


def _absente(cle, attendues, motif):
    return {**cle, "heures_attendues": attendues, "heures_couvertes": 0,
            "membres_total": 0, "membres_classables": 0, "membres_oui": 0,
            "par_modele": {}, "sources": [], "disponibilite": "absent",
            "motif": motif, "fraicheur": None, "origine": None, "proba": None}


def _fraicheur(runs, now, seuil_h):
    """« périmée » dès que la source la plus ancienne dépasse le seuil."""
    if not runs:
        return None
    age = _maintenant(now) - min(_paris(r) for r in runs)
    return "périmée" if age > pd.Timedelta(hours=seuil_h) else "fraîche"


def _sites_collectes(variables, col):
    return {s for v in variables if v["col"] == col for s in v["sites"]}


# --------------------------------------------------------------------------- #
#  Blocs
# --------------------------------------------------------------------------- #
def _bloc_jour_civil(bloc, votes, totaux, runs, jours, evenements, now,
                     seuil_h, origine, motif_vide):
    """Lignes `jour_civil` d'un bloc. `votes[(site, evt)]` = DataFrame des
    membres-jours (colonnes model, jour, classable, oui, heures), ou une chaîne
    = motif d'absence structurelle (variable non collectée au site…)."""
    lignes = []
    sources = [(str(m), _paris(r), origine) for m, r in runs.items()]
    fraicheur = _fraicheur(list(runs.values()), now, seuil_h)
    for site in SC.SITE_CODES:
        for evt, seuil, unite in evenements:
            v = votes.get((site, evt))
            for jour in jours:
                debut, fin, attendues = bornes_jour(jour)
                cle = {"bloc": bloc, "site": site, "evenement": evt,
                       "seuil": seuil, "unite": unite, "support": JOUR_CIVIL,
                       "debut": debut, "fin": fin}
                if isinstance(v, str):
                    lignes.append(_absente(cle, attendues, v))
                    continue
                if v is None or not runs:
                    lignes.append(_absente(cle, attendues, motif_vide))
                    continue
                lignes.append(_ligne(cle, v[v["jour"] == jour],
                                     totaux.get(site, {}), attendues, sources,
                                     fraicheur, origine, "hors portée des runs"))
    return lignes


def _votes_seuil(agg, col, seuil, h_col):
    return pd.DataFrame({"model": agg["model"], "jour": agg["jour"],
                         "classable": agg[h_col] > 0,
                         "oui": agg[col].fillna(-np.inf) >= seuil,
                         "heures": agg[h_col]})


def bloc_ensemble(agg, now=None):
    """Membres ensemble Open-Meteo, dernier run de chaque modèle, J0→J+15 :
    neige (sommet), précipitation (village) et catégories de type de temps
    (village, `classify_member_day`)."""
    jours = _jours(now, SC.HORIZON_REGIMES[-1]["max_j"] + 1)
    evenements = [(e, s, u) for e, _, s, u in (_EVT_NEIGE, _EVT_PRECIP)] + \
        [(c, None, None) for c in CATEGORIES]
    if agg is None or agg.empty:
        return _bloc_jour_civil("ensemble", {}, {}, {}, jours, evenements, now,
                                SC.PEREMPTION_ENS_H, None,
                                "aucune donnée d'ensemble")
    runs = agg.groupby("model", observed=True)["run_date"].max().to_dict()
    dernier = agg[agg["run_date"]
                  == agg.groupby("model", observed=True)["run_date"].transform("max")]
    totaux = {site: g.groupby("model", observed=True)["member"].nunique().to_dict()
              for site, g in dernier.groupby("site", observed=True)}
    return _bloc_jour_civil("ensemble", votes_ensemble(dernier), totaux, runs,
                            jours, evenements, now, SC.PEREMPTION_ENS_H,
                            _origine(agg), "aucune donnée d'ensemble")


def votes_ensemble(rows):
    """Votes membre-jour par (site, événement) d'un jeu de lignes d'agrégat
    (un run par modèle) : DataFrame (model, jour, classable, oui, heures), ou
    motif d'absence structurelle. Règle unique du contrat et des révisions."""
    votes = {}
    for evt, col, seuil, _ in (_EVT_NEIGE, _EVT_PRECIP):
        collectes = _sites_collectes(SC.ENS_VARIABLES, col)
        for site in SC.SITE_CODES:
            votes[(site, evt)] = (
                _votes_seuil(rows[rows["site"] == site], col, seuil, f"h_{col}")
                if site in collectes else f"{col} non collecté au site {site}")
    village = rows[rows["site"] == CLASSIFICATION_SITE]
    cat = pd.Series([classify_member_day(p, t, e) for p, t, e in
                     zip(village["precip"], village["t850"], village["epaisseur"])],
                    index=village.index, dtype=object)
    for c in CATEGORIES:
        for site in SC.SITE_CODES:
            votes[(site, c)] = (
                pd.DataFrame({"model": village["model"], "jour": village["jour"],
                              "classable": cat.notna(), "oui": cat == c,
                              "heures": village["h_precip"]})
                if site == CLASSIFICATION_SITE
                else f"type de temps défini au site {CLASSIFICATION_SITE} seulement")
    return votes


def bloc_maille_fine(hd, now=None):
    """Maille fine (AROME HD, ICON-D2), dernière collecte de chaque modèle :
    un modèle déterministe = un membre. Un modèle qui ne publie pas une
    variable (AROME HD sans neige) n'y est pas classable."""
    jours = _jours(now, SC.HD_FORECAST_DAYS)
    evenements = [(e, s, u) for e, _, s, u in (_EVT_NEIGE, _EVT_PRECIP)]
    if hd is None or hd.empty:
        return _bloc_jour_civil("maille_fine", {}, {}, {}, jours, evenements,
                                now, SC.PEREMPTION_HD_H, None,
                                "aucune donnée de maille fine")
    runs = hd.groupby("model")["fetched_at"].max().to_dict()
    dernier = hd[hd["fetched_at"] == hd.groupby("model")["fetched_at"].transform("max")]
    w = dernier.assign(jour=jour_civil(dernier["target_datetime"]))
    totaux = {site: {m: 1 for m in g["model"].unique()}
              for site, g in w.groupby("site")}
    votes = {}
    for evt, col, seuil, _ in (_EVT_NEIGE, _EVT_PRECIP):
        collectes = _sites_collectes(SC.HD_VARIABLES, col)
        g = w.groupby(["site", "model", "jour"])[col]
        a = pd.DataFrame({"v": g.sum(min_count=1), "h": g.count()}).reset_index()
        for site in SC.SITE_CODES:
            s = a[a["site"] == site]
            votes[(site, evt)] = (
                pd.DataFrame({"model": s["model"], "jour": s["jour"],
                              "classable": s["h"] > 0,
                              "oui": s["v"].fillna(-np.inf) >= seuil,
                              "heures": s["h"]})
                if site in collectes else f"{col} non collecté au site {site}")
    return _bloc_jour_civil("maille_fine", votes, totaux, runs, jours,
                            evenements, now, SC.PEREMPTION_HD_H, _origine(hd),
                            "aucune donnée de maille fine")


def bloc_regional(mf_local, mf_regional, now=None):
    """Ensembles Météo-France (PE-AROME, PE-ARPEGE), dernier run de chacun :
    un cumul P1D à l'échéance V couvre ]V − 24 h, V] — support glissant
    propre à chaque échéance, jamais un jour civil."""
    frames = []
    for df, model in ((mf_local, SC.PE_AROME_MODEL),
                      (mf_regional, SC.PE_ARPEGE_MODEL)):
        if df is None or df.empty:
            continue
        m = df[(df["kind"] == "member") & (df["model"] == model)]
        if not m.empty:
            m = m[m["run_date"] == m["run_date"].max()]
            frames.append(m.assign(_origine=_origine(df)))
    evenements = [(e, s, u) for e, _, s, u in (_EVT_NEIGE, _EVT_PRECIP)]
    if not frames:
        return [_absente({"bloc": "regional", "site": site, "evenement": e,
                          "seuil": s, "unite": u, "support": GLISSANT_24H,
                          "debut": None, "fin": None}, 24,
                         "aucun run Météo-France régional")
                for site in SC.SITE_CODES for e, s, u in evenements]
    pe = pd.concat(frames, ignore_index=True)
    pe["neige"] = pe["neige_eau"] * RATIO_NEIGE_CM_PAR_MM
    runs = pe.groupby("model")["run_date"].max().to_dict()
    origines = pe.groupby("model")["_origine"].first().to_dict()
    sources = [(m, _paris(r), origines[m]) for m, r in runs.items()]
    origine = "git_gele" if "git_gele" in origines.values() else next(
        iter(origines.values()))
    fraicheur = _fraicheur(list(runs.values()), now, SC.PEREMPTION_ENS_H)
    lignes = []
    for site in SC.SITE_CODES:
        s_site = pe[pe["site"] == site]
        totaux = s_site.groupby("model")["member"].nunique().to_dict()
        for (evt, col, seuil, unite) in (_EVT_NEIGE, _EVT_PRECIP):
            # Fenêtres = échéances (fin) × durée du cumul, par modèle.
            fenetres = (pe[["valid_time", "period_h"]].drop_duplicates()
                        .sort_values("valid_time").itertuples(index=False))
            for fin_naif, period in fenetres:
                fin = _paris(fin_naif)
                attendues = int(period) if pd.notna(period) else 24
                cle = {"bloc": "regional", "site": site, "evenement": evt,
                       "seuil": seuil, "unite": unite, "support": GLISSANT_24H,
                       "debut": fin - pd.Timedelta(hours=attendues), "fin": fin}
                if site not in _SITES_REGIONAUX:
                    lignes.append(_absente(cle, attendues,
                                           f"{col} non collecté au site {site}"))
                    continue
                e = s_site[s_site["valid_time"] == fin_naif]
                ok = e[col].notna()
                votes = pd.DataFrame({"model": e["model"], "classable": ok,
                                      "oui": e[col].fillna(-np.inf) >= seuil,
                                      "heures": np.where(ok, attendues, 0)})
                lignes.append(_ligne(cle, votes, totaux, attendues, sources,
                                     fraicheur, origine, "échéance sans valeur"))
    return lignes


def contrat_evenements(agg, hd, mf_local, mf_regional, now=None):
    """Contrat complet, trois blocs indépendants concaténés (fonction pure).

    `agg` = agregat_membres_jour des membres ; `hd`, `mf_local`, `mf_regional`
    = bases telles que les renvoie data/db (heure de Paris naïve), leur
    origine lue dans `attrs["origine"]`."""
    lignes = (bloc_ensemble(agg, now) + bloc_maille_fine(hd, now)
              + bloc_regional(mf_local, mf_regional, now))
    return pd.DataFrame(lignes, columns=COLONNES)


@st.cache_data(show_spinner=False, max_entries=4)
def contrat(sig_ens, sig_hd, sig_mf_local, sig_mf_regional, heure):
    """Contrat calculé une fois par signature de données et par heure pleine
    `heure` (avec fuseau) — la péremption et J0 en dépendent."""
    return contrat_evenements(agregat_membres(sig_ens), load_hd(sig_hd),
                              load_mf_local(sig_mf_local),
                              load_mf_regional(sig_mf_regional), now=heure)
