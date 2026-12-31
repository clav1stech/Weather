# -*- coding: utf-8 -*-
"""Partie « Vue d'ensemble » de la page Prévision du site statique : tuiles,
48 heures par altitude et tendance à 15 jours.

Mêmes fonctions que `domains/neige/page.py`, appelées avec les mêmes entrées :
échéances à venir seulement, dernier run à horizon plein de chaque modèle. Les
textes citent les constantes de calibration, jamais des nombres recopiés.

Seule différence de présentation : la répartition du type de temps est tracée
avec les ensembles mondiaux seuls, comme le calendrier de la même page. Celle de
Streamlit, qui range un cumul PE de 24 h au jour où il se termine, est donnée à
part avec sa fenêtre (`avec_regional`)."""

import re

import pandas as pd

from apps.snow import snow_config as SC
from apps.snow.app.data import db
from apps.snow.app.data.runsets import (latest_complete_run_sub,
                                        latest_refresh_status)
from apps.snow.app.domains.neige import bulletin as B
from apps.snow.app.domains.neige import logic
from apps.snow.app.domains.neige import page as P
from apps.snow.app.domains.neige import weather_type as W
from apps.snow.app.domains.neige.charts import _WEATHER_STYLE
from apps.snow.app.domains.neige.contrat import _paris, bornes_jour
from apps.snow.app.runtime import LOCAL_TZ
from apps.snow.site.commun import (cycle, degres, entier, hors_cycle, iso,
                                   nombre, nul, pct, type_connu)
from core.ui.dates import date_fr

_MAILLE_FINE = "AROME HD / ICON-D2"
_DEFINITIONS = {e: (lib, d) for e, lib, d in B._EVENEMENTS["village"]}


# --------------------------------------------------------------------------- #
#  Tuiles
# --------------------------------------------------------------------------- #
def _tuile_neige(daily):
    chute, jours = P._kpi_prochaine_chute(daily), logic.jours_a_neige(daily)
    if chute is None:
        return {"valeur": "Pas de chute en vue", "niveau": 0,
                "detail": "sur l'horizon des runs à horizon plein", "suite": None}
    fort = jours.loc[jours["attendu"].idxmax()]
    return {"valeur": date_fr(chute["date"], "%A %d %B"),
            "niveau": logic.niveau_neige(chute["attendu"]),
            "detail": f"{logic.palier_neige(chute['attendu'])}, environ "
                      f"{chute['attendu']:.0f} cm attendus, "
                      f"{chute['prob'] * 100:.0f} % des scénarios",
            "suite": None if fort["date"] == chute["date"] else
            f"Le plus fort : {date_fr(fort['date'], '%A %d %B')}, environ "
            f"{fort['attendu']:.0f} cm."}


def _tuile_lpn(lpn, t):
    limite = logic.limite_pluie_neige_48h(lpn, t)
    if limite is None:
        return {"valeur": "—", "detail": "iso 0° absente des runs disponibles"}
    # Retirer la marge à une iso 0° au sol donne une altitude négative, sans objet.
    return {"valeur": f"{max(limite[0], 0):,.0f} m".replace(",", " "),
            "detail": limite[1]}


def _tuile_temps(weather, bascule):
    regime = W.regime_meteo(weather.daily if weather.available else None,
                            bascule=bascule is not None)
    if regime is None:
        return {"valeur": "—", "detail": "signal insuffisant"}
    detail = regime.detail
    if regime.key == "perturbe" and bascule is not None:
        detail += f", forte baisse de pression vers {date_fr(bascule, '%A %d à %H h')}"
    return {"valeur": regime.label, "detail": detail}


# --------------------------------------------------------------------------- #
#  Prochaines 48 heures
# --------------------------------------------------------------------------- #
def _texte_heure(r):
    """Quantités d'une heure ; la composante minoritaire reste dite dès 0,1."""
    if r.phase == "sec":
        return "sec"
    if r.phase == "inconnu":
        return f"{nombre(r.precip_mm)} mm d'eau, pluie ou neige"
    neige, pluie = f"neige {nombre(r.neige_cm)} cm", f"pluie {nombre(r.pluie_mm)} mm"
    if r.phase == "mixte":
        return f"{neige}, {pluie}"
    principal, autre, valeur = ((neige, pluie, r.pluie_mm) if r.phase == "neige"
                                else (pluie, neige, r.neige_cm))
    return f"{principal}, {autre}" if nul(valeur) is not None and valeur >= 0.1 else principal


def _provenance(pi, ifs, maille_fine):
    """Une phrase par source, dans l'ordre de priorité, replis compris."""
    (pi_df, pi_p), (ifs_df, ifs_p) = pi, ifs
    phrases = [
        f"{SC.AROME_PI_MODEL} {cycle(pi_df['run_date'].max())} : prioritaire sur ses "
        f"{SC.AROME_PI_HORIZON_H} heures, pluie et neige lues directement dans le modèle."
        if pi_p.available else f"{pi_p.reason} Aucune heure ne vient d'{SC.AROME_PI_MODEL}.",
        f"{SC.AROME_IFS_MODEL} {cycle(ifs_df['run_date'].max())} : prend la suite jusqu'à "
        f"{SC.AROME_IFS_HORIZON_H} heures, pluie et neige lues directement dans le modèle."
        if ifs_p.available else ifs_p.reason + (f" Repli sur {_MAILLE_FINE}." if maille_fine else ""),
        f"{_MAILLE_FINE} (via Open-Meteo) : comble seulement les heures restantes, sans "
        "double comptage. La neige y est retenue au-dessus de la limite pluie-neige, soit "
        f"l'iso 0° moins {W.LPN_MARGE_HD_M:.0f} m."
        if maille_fine else f"{_MAILLE_FINE} : aucune donnée pour les heures restantes."]
    return [re.sub(r"(\d)\.(\d)", r"\1,\2", x) for x in phrases]


def _reserves(d):
    """Mises en garde sur la fenêtre affichée ; liste vide si rien à signaler."""
    out, inconnu = [], d[d["phase"] == "inconnu"]
    if len(inconnu):
        eau = inconnu[inconnu["altitude_m"] == W.SITE_VILLAGE_M]["precip_mm"].sum()
        heures = inconnu["valid_time"]
        out.append(
            f"Type inconnu entre {date_fr(heures.min(), '%a %d à %H h')} et "
            f"{date_fr(heures.max(), '%a %d à %H h')} : aucun modèle ne donne l'iso 0° à ces "
            f"heures. Leurs {nombre(eau)} mm d'eau au village, pluie ou neige, ne sont pas "
            "comptés dans le bilan.")
    if ((d["pluie_mm"] >= W.PRECIP_BRUIT_MM_HEURE) & (d["t2m_c"] < 0)).any():
        out.append("« Pluie » par température négative : c'est le total du modèle moins sa neige, "
                   "sans doute du grésil ou un mélange.")
    return out


def _h48(t):
    """(bloc JSON, référence quotidienne au village)."""
    hd = db.load_hd(db.hd_signature())
    profil, pi, ifs = P.profil_maille_fine(hd, db.mf_local_signature(), t)
    if not profil.available:
        return {"motif": profil.reason or "Maille fine indisponible."}, pd.DataFrame()
    d = profil.daily.sort_values(["valid_time", "altitude_m"])
    connu = type_connu(d)
    d.loc[~connu, ["phase", "pluie_mm"]] = "inconnu", float("nan")
    altitudes = sorted(d["altitude_m"].unique())
    heures = []
    for vt, g in d.groupby("valid_time"):
        par = {r.altitude_m: r for r in g.itertuples(index=False)}
        source = g["source"].iloc[0]
        heures.append({
            "t": iso(vt), "nom": date_fr(vt, "%a %d à %H h"),
            "source": _MAILLE_FINE if source == "Maille fine HD" else source,
            "cases": [None if (r := par.get(a)) is None else {
                "phase": r.phase, "eau": round(float(r.precip_mm), 2),
                "texte": _texte_heure(r),
                "t2m": None if nul(r.t2m_c) is None else degres(r.t2m_c)}
                for a in altitudes]})
    bilan = P._hd_daily_table(W.hd_daily_amounts(d[connu]))
    appui = logic.hd_prochaines_48h(hd, "sommet", t) or {}
    return {
        "motif": None, "altitudes": [f"{a:,.0f} m".replace(",", " ") for a in altitudes],
        # Plancher d'échelle : une trace ne doit pas remplir toute la hauteur.
        "echelle": max(2.0, float(d["precip_mm"].max())),
        "heures": heures,
        "bilan": {"jours": list(bilan.columns), "lignes": [
            {"altitude": f"{int(alt[:-2]):,} m".replace(",", " "),
             "cases": ["—" if nul(x) is None else
                       x.replace(".", ",").replace(" · ", ", ") for x in ligne]}
            for alt, ligne in zip(bilan.index, bilan.to_numpy())]},
        "appui": {"source": appui.get("source"),
                  "cumul": nombre(appui["cumul_cm"]) if "cumul_cm" in appui else None,
                  "iso0": entier(appui.get("iso0_min_m"))},
        "reserves": _reserves(d),
        "provenance": _provenance(pi, ifs, (d["source"] == "Maille fine HD").any())}, W.hd_daily_reference(d[connu])


# --------------------------------------------------------------------------- #
#  Tendance à 15 jours
# --------------------------------------------------------------------------- #
def _type_jour(r):
    # Premier maximum dans l'ordre de `_WEATHER_STYLE`, comme la frise Streamlit.
    dominant = max(_WEATHER_STYLE, key=lambda c: getattr(r, c))
    return {"parts": {c: round(getattr(r, c), 1) for c in _WEATHER_STYLE},
            "pct": {c: entier(getattr(r, c)) for c in _WEATHER_STYLE},
            "dominant": dominant, "libelle": _WEATHER_STYLE[dominant][1],
            "classes": int(r.n_classes), "non_classes": int(r.n_non_classes)}


def _type_regional(r, sources):
    """Répartition de Streamlit pour un jour couvert par un ensemble régional, et
    fenêtre réelle du cumul de 24 h retenu ; None si aucun ne couvre le jour."""
    if nul(r.regional_model) is None:
        return None
    pe = sources[r.regional_model]
    fin = pe.loc[W.jour_civil(pe["valid_time"]) == r.date, "valid_time"].max()
    debut = fin - pd.Timedelta(hours=24)
    return {**_type_jour(r), "modele": r.regional_model,
            "fenetre": f"du {date_fr(debut, '%a %d à %H h')} au {date_fr(fin, '%a %d à %H h')}"}


def _hd_jour(r):
    quantites = [f"{nom} {q} {u}" for nom, q, u in (
        ("pluie", nombre(r.pluie_mm), "mm"), ("neige", nombre(r.neige_cm), "cm")) if q != "0,0"]
    return {"categorie": r.categorie, "libelle": _WEATHER_STYLE[r.categorie][1],
            "partiel": bool(r.partiel), "heures": int(r.heures_hd),
            "texte": ", ".join(quantites) or "aucune précipitation"}


def _cumul_jour(r, affiches, a_neige):
    return {"attendu": round(float(r.attendu), 2), "p90": round(float(r.P90), 2),
            "textes": {"attendu": nombre(r.attendu), "p90": nombre(r.P90)},
            "pct": pct(r.prob), "membres": int(r.n_membres),
            "affiche": r.date in affiches, "a_neige": r.date in a_neige,
            "palier": logic.palier_neige(r.attendu)}


def _jours(sommet, village, weather, mondial, sources, hd_ref, cumuls, t):
    """Une entrée par jour civil, commune aux trois graphiques de la tendance."""
    types, mondiaux = ({r.date: r for r in w.daily.itertuples()} if w.available else {}
                       for w in (weather, mondial))
    fine = {r.date: r for r in hd_ref.itertuples()}
    neige = {} if cumuls is None else {r.date: r for r in cumuls.itertuples()}
    affiches, a_neige = ((set(), set()) if cumuls is None else
                         (set(logic.signal_neige_affichable(cumuls)["date"]),
                          set(logic.jours_a_neige(cumuls)["date"])))
    heures = pd.concat([sommet, village])["valid_time"].drop_duplicates()
    heures = W.jour_civil(heures).value_counts()
    return [{
        "date": f"{j:%Y-%m-%d}", "avance": (j - t.normalize()).days,
        "abrege": date_fr(j, "%a"), "quantieme": f"{j:%d}", "long": date_fr(j, "%A %d %B"),
        "heures": int(heures.get(j, 0)), "complet": bool(heures.get(j, 0) >= bornes_jour(j)[2]),
        "type": _type_jour(mondiaux[j]) if j in mondiaux else None,
        "avec_regional": _type_regional(types[j], sources) if j in types else None,
        "maille_fine": _hd_jour(fine[j]) if j in fine else None,
        "neige": _cumul_jour(neige[j], affiches, a_neige) if j in neige else None}
        for j in sorted(set(types) | set(mondiaux) | set(neige))]


def _message_neige(cumuls, sommet, t):
    """Texte affiché à la place du graphique des cumuls ; None = le tracer."""
    if cumuls is None or cumuls.empty:
        return "Hauteur de neige absente des runs disponibles."
    if not logic.signal_neige_affichable(cumuls).empty:
        return None
    traces = cumuls[(cumuls["prob"] > 0) | (cumuls["attendu"] > 0)]
    if traces.empty:
        return "Aucun signal de neige sur l'horizon visible."
    t2m = logic.temperature_mediane_horizon(sommet, 48, t)
    douceur = ("" if t2m is None else f"La température médiane au sommet est d'environ "
               f"{t2m:.0f} °C sur 48 heures. ")
    return ("Aucun signal de neige crédible sur l'horizon visible. " + douceur
            + f"Quelques scénarios isolés en voient, avec au plus "
            f"{nombre(traces['prob'].max() * 100)} % de probabilité et "
            f"{nombre(traces['attendu'].max(), 2)} cm en moyenne : ce n'est pas un épisode neigeux.")


def _lpn(lpn):
    if lpn is None or lpn.empty:
        return None
    borne = {c: [max(0, entier(v)) for v in lpn[c]] for c in ("lpn", "lpn_p10", "lpn_p90")}
    return {"t": [iso(v) for v in lpn["valid_time"]], "mediane": borne["lpn"],
            "p10": borne["lpn_p10"], "p90": borne["lpn_p90"],
            "membres": [int(n) for n in lpn["n_membres"]]}


def _liste_j(jours):
    return ", ".join(f"J+{int(j)}" for j in jours)


def _methode(weather, pe_arome, pe_arpege):
    """Seuils, poids et couverture régionale : titre et texte par sujet."""
    bruit, franche = nombre(W.PRECIP_BRUIT_MM_JOUR), nombre(W.PRECIP_PLUIE_SIGNIFICATIVE_MM_JOUR)
    d = weather.daily
    regional = W.POIDS_REGIONAL_TYPE_TEMPS
    poids = "; ".join(
        f"jusqu'à J+{x['max_j']} " + ", ".join(f"{m} {nombre(p * 100)} %"
                                               for m, p in x["weights"].items())
        for x in W.POIDS_MODELES_TYPE_TEMPS).replace("; ", " ; ")
    out = [
        ("Classement des scénarios",
         f"Chaque scénario (« membre ») est classé jour par jour, au village. Sec : moins de "
         f"{bruit} mm. Entre {bruit} et {franche} mm par temps doux : trace, comptée en mixte. "
         f"Pluie : à partir de {franche} mm et seulement si le redoux est franc. Neige : dès "
         f"{bruit} mm si la masse d'air est assez froide. Le froid combine la température à "
         f"850 hPa ({W.POIDS_T850:.0%}) et l'épaisseur 1000–500 hPa ({W.POIDS_EPAISSEUR:.0%}), "
         "qui nuance le résultat sans jamais exclure la neige à elle seule.".replace("%)", " %)")),
        ("Poids des modèles",
         f"Ensembles mondiaux : {poids}. GEFS compte moins à courte échéance car sa maille "
         "décrit mal la vallée ; cette minoration ne vaut que pour le type de temps local. "
         f"Dans la lecture « avec Météo-France », PE-AROME pèse {regional['PE-AROME'] * 100:.0f} % "
         f"des jours qu'il couvre ; à défaut PE-ARPEGE pèse {regional['PE-ARPEGE'] * 100:.0f} %, "
         "et les ensembles mondiaux se partagent le reste."),
        ("Pourquoi deux lectures",
         "Les cumuls Météo-France portent sur 24 heures glissantes, à cheval sur deux dates. "
         "Les mêler à une journée civile brouillerait la lecture : le graphique garde les "
         "ensembles mondiaux seuls, comme le calendrier, et la lecture avec Météo-France est "
         "donnée à part avec sa fenêtre. Le jour en cours ne compte ici que ses heures à venir, "
         "alors que le calendrier compte la journée entière.")]
    out.append(("Repère maille fine",
                "Scénario indépendant, au village, sur 48 heures glissantes. S'il contredit les "
                "ensembles, le désaccord reste affiché tel quel, jamais moyenné."))
    if weather.regional_reason:
        out.append(("Indisponibilité régionale", weather.regional_reason))
    if d["pe_arome"].any():
        texte = (f"Run {cycle(pe_arome['run_date'].max())}, {SC.PE_AROME_MEMBER_COUNT} membres, "
                 f"sur {_liste_j(d.loc[d['pe_arome'], 'jour'])}. Cumuls de 24 heures glissantes, "
                 "rangés au jour où ils se terminent. Pluie et neige y sont lues directement.")
        manque = d[(d["jour"] <= SC.HORIZON_REGIMES[0]["max_j"]) & ~d["pe_arome"]]["jour"]
        if len(manque):
            texte += (f" Hors couverture sur {_liste_j(manque)} : PE-ARPEGE prend le relais "
                      "s'il couvre le jour, sinon les ensembles mondiaux seuls.")
        out.append(("PE-AROME", texte))
    if d["pe_arpege"].any():
        out.append(("PE-ARPEGE",
                    f"Run {cycle(pe_arpege['run_date'].max())}, {SC.PE_ARPEGE_MEMBER_COUNT} "
                    f"membres, sur {_liste_j(d.loc[d['pe_arpege'], 'jour'])}. Cumuls de "
                    "24 heures glissantes, utilisés seulement quand PE-AROME ne couvre plus le jour."))
    couverts = d[d["pe_arome"] | d["pe_arpege"]]["jour"]
    if couverts.empty:
        out.append(("Portée", "Aucun jour n'est couvert par un ensemble régional : la répartition "
                    "vient à 100 % des ensembles mondiaux et renseigne mieux sur la masse d'air "
                    "que sur les quantités locales."))
    elif (d["jour"] > couverts.max()).any():
        out.append(("Portée", f"Après J+{int(couverts.max())}, la répartition vient à 100 % des "
                    "ensembles mondiaux : elle décrit la masse d'air et le moment des changements, "
                    "pas une quantité locale précise."))
    if d["n_non_classes"].gt(0).any():
        out.append(("Membres non classés",
                    f"Jusqu'à {int(d['n_non_classes'].max())} selon le jour, faute de précipitation "
                    "connue. Ils sont exclus du calcul, jamais comptés comme secs."))
    out.append(("Cumuls de neige",
                f"Un jour est tracé s'il atteint {pct(SC.DISPLAY_NEIGE_PROB_MIN)} % de probabilité "
                f"d'au moins {SC.SEUIL_NEIGE_JOUR_CM:.0f} cm, "
                f"{nombre(SC.DISPLAY_NEIGE_EXPECTED_MIN_CM)} cm attendu, ou "
                f"{SC.SEUIL_NEIGE_JOUR_CM:.0f} cm dans le scénario haut. Il est « à neige » dès "
                f"{pct(SC.KPI_NEIGE_PROB_MIN)} % de probabilité ou {SC.KPI_NEIGE_CUMUL_MIN_CM:.0f} cm "
                "attendus. Tous les membres pèsent ici le même poids."))
    out.append(("Limite pluie-neige",
                f"Iso 0° des ensembles moins {SC.LPN_MARGE_M} m. AIFS ne publie pas l'iso 0° et "
                "n'y participe pas."))
    return [{"titre": a, "texte": b} for a, b in out]


def construire_apercu(sig, maintenant):
    """Vue d'ensemble (dict sérialisable) à l'instant `maintenant` (avec fuseau)."""
    t = maintenant.tz_convert(LOCAL_TZ).tz_localize(None)
    sub, reduits = latest_complete_run_sub(sig)
    up = logic.upcoming(sub, t)
    if up.empty:
        return {"motif": "Aucune échéance à venir dans les derniers runs d'ensemble."}
    village, sommet = up[up["site"] == "village"], up[up["site"] == "sommet"]
    cumuls, lpn = logic.daily_snowfall(sommet), logic.lpn_series(village)
    pe_arome = db.latest_mf_local_members(db.mf_local_signature())
    pe_arpege = db.latest_mf_regional_members(db.mf_regional_signature())
    weather = W.ensemble_daily_weather_types(village, t, pe_arome, pe_arpege)
    mondial = W.ensemble_daily_weather_types(village, t)
    sources = {SC.PE_AROME_MODEL: pe_arome, SC.PE_ARPEGE_MODEL: pe_arpege}
    h48, hd_ref = _h48(t)
    runs = db.list_runs(sig)
    manquants = latest_refresh_status(runs, sig)[2]
    return {
        "motif": None,
        "runs": [{"modele": m, "cycle": cycle(rd), "reserve": reduits.get(m),
                  "hors_cycle": hors_cycle(m, rd)}
                 for m, rd in sub.groupby("model", observed=True)["run_date"].max().items()],
        # Aucun run plus récent n'est arrivé : simple attente, tant que le cycle est frais.
        "manquants": {"cycle": cycle(runs["run_date"].iloc[0]), "modeles": manquants,
                      "perime_le": (_paris(runs["run_date"].iloc[0])
                                    + pd.Timedelta(hours=SC.PEREMPTION_ENS_H)).isoformat()}
        if manquants else None,
        "tuiles": {"neige": _tuile_neige(cumuls), "lpn": _tuile_lpn(lpn, t),
                   "temps": _tuile_temps(weather, logic.pmsl_bascule(village))},
        "h48": h48,
        "tendance": {
            "motif_types": None if mondial.available else mondial.reason,
            "motif_neige": _message_neige(cumuls, sommet, t),
            "categories": [{"code": c, "libelle": _DEFINITIONS[c][0], "definition": _DEFINITIONS[c][1]}
                           for c in ("neigeux", "mixte", "pluvieux", "sec")],
            "jours": _jours(sommet, village, weather, mondial, sources, hd_ref, cumuls, t),
            "lpn": _lpn(lpn),
            "sites": [{"nom": B._libelle_site(s["code"]), "alt": s["alt"]} for s in SC.SITES],
            "contexte": logic.contexte_synoptique(village, t),
            "methode": _methode(weather, pe_arome, pe_arpege) if weather.available else []}}
