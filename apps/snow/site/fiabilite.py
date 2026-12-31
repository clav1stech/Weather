# -*- coding: utf-8 -*-
"""Export JSON de la page « Fiabilité » du site statique neige : `fiabilite.json`.

Mêmes calculs que les pages « Convergence des runs » (moyennes d'ensemble, jamais
les membres) et « Contrôle des runs ». Chaque série n'est exportée qu'une fois :
le navigateur garde les N derniers runs. Seul le mode « Tous modèles » dépend de
ce nombre, par les modèles communs à tous les runs choisis : le choix est
précalculé ici, une composition n'étant écrite qu'une fois."""

import numpy as np
import pandas as pd

from apps.snow import snow_config as SC
from apps.snow.app.data import db, store
from apps.snow.app.data.quality import expected_cycles, quality_report
from apps.snow.app.data.runsets import mean_runs, mean_runs_all, portees_membres
from apps.snow.app.pages.convergence import (N_RUNS, _all_models_pivots,
                                             _revision_pivot, _runs_pivot, _VARS)
from apps.snow.app.runtime import LOCAL_TZ
from apps.snow.site.commun import ExportRefuse, cycle, entete, iso, nombre, nul, utc
from apps.snow.site.modeles import _DECIMALES, _colonne

# À incrémenter à tout changement incompatible, avec SCHEMA dans fiabilite.js.
SCHEMA = 1

RUNS_MAX = 16
# Bornes des tranches d'échéance, en jours : celles des régimes de prévision.
_TRANCHES_J = [r["max_j"] for r in SC.HORIZON_REGIMES]
# Écart de T850 entre le seuil de neige au village et celui au sommet : l'ordre de
# grandeur qui change le lieu où il neige.
_REPERE_T850 = SC.SEUIL_T850_NEIGE["sommet"] - SC.SEUIL_T850_NEIGE["village"]

# Paliers de teinte de la carte, fixes : une même teinte vaut la même révision
# d'un modèle et d'un jour à l'autre.
_PALIERS = {"t850": [0.5, 1, 2, 4], "epaisseur": [10, 20, 40, 80],
            "iso0": [50, 150, 300, 600], "pmsl": [1, 2, 5, 10]}
_NOTES = {
    "t850": "Température vers 1 500 m, entre le village et le sommet : elle décide en grande "
            "partie si l'eau tombe en pluie ou en neige.",
    "epaisseur": "Épaisseur de la couche d'air entre 1000 et 500 hPa : plus elle est faible, plus "
                 "l'air est froid sur toute sa hauteur. 20 m valent environ 1 °C.",
    "iso0": "Altitude où l'air passe sous 0 °C. La neige tient en général jusqu'à "
            f"{SC.LPN_MARGE_M} m plus bas.",
    "pmsl": "Pression ramenée au niveau de la mer. Sa chute annonce un changement de temps ; "
            "les runs disent ici si sa date se confirme."}


def _serie(s, run, heures, dec):
    """Série d'un run, sans ses bords vides ; `debut` = rang dans l'axe commun."""
    s = s.dropna()
    axe = heures[(heures >= s.index.min()) & (heures <= s.index.max())]
    return {"run": run, "debut": int(heures.get_loc(axe[0])), "valeurs": _colonne(s, axe, dec)}


def _par_tranche(valeurs, jours):
    """Moyenne par tranche d'échéance, None pour une tranche vide."""
    bornes = [0, *_TRANCHES_J]
    return [nul(round(float(valeurs[(jours >= a) & (jours < b)].mean()), 2))
            for a, b in zip(bornes, bornes[1:])]


def _depart(run_date):
    return pd.Timestamp(iso(run_date)).tz_convert("UTC")


def _jeu(piv, rangs, heures, dec, maintenant, bas=None, haut=None):
    """Séries, bande du run récent et révisions d'un tableau échéances × runs.
    Deux runs ne se comparent que sur leurs heures communes : sans cela, un
    intervalle de 6 h couvert en partie simulerait une révision."""
    runs = sorted(piv.columns)
    x = {"series": [_serie(piv[r], rangs[r], heures, dec) for r in runs],
         "bande": None, "revisions": [], "echeances": []}
    if bas is not None:
        bornes = pd.concat([bas.rename("bas"), haut.rename("haut")], axis=1).dropna()
        if not bornes.empty:
            x["bande"] = {c: _serie(bornes[c], rangs[runs[-1]], heures, dec) for c in bornes}
    cartes, ecarts, avances = [], [], []
    for avant, apres in zip(runs, runs[1:]):
        commun = piv[[avant, apres]].dropna()
        d = commun[apres] - commun[avant]
        depuis = d[d.index >= _depart(apres)]
        ecarts.append(depuis.abs())
        avances.append((depuis.index - _depart(apres)) / pd.Timedelta(days=1))
        a_venir = d[d.index >= maintenant]
        if a_venir.empty:
            continue
        # Heure de Paris naïve : les pas de 6 h restent à 0, 6, 12 et 18 h toute l'année.
        cartes.append(_revision_pivot(
            commun.set_axis(commun.index.tz_convert(LOCAL_TZ).tz_localize(None)),
            now=maintenant.tz_convert(LOCAL_TZ).tz_localize(None)).iloc[:, 0])
        x["revisions"].append({
            "avant": rangs[avant], "apres": rangs[apres],
            "intervalle_h": int((_depart(apres) - _depart(avant)) / pd.Timedelta(hours=1)),
            "ecart": round(float(a_venir.abs().mean()), 2),
            "biais": round(float(a_venir.mean()), 2) + 0.0, "echeances": len(a_venir)})
    if cartes:
        axe = pd.date_range(min(c.index.min() for c in cartes),
                            max(c.index.max() for c in cartes), freq="6h")
        x["echeances"] = [iso(t) for t in axe]
        for r, c in zip(x["revisions"], cartes):
            r["carte"] = _colonne(c, axe, 2)
    if ecarts:
        x["stabilite"] = _par_tranche(pd.concat(ecarts), np.concatenate(avances))
        x["intervalle_h"] = round(float((_depart(runs[-1]) - _depart(runs[0]))
                                        / pd.Timedelta(hours=len(runs) - 1)), 1)
    return x


def _consensus(sub, site, col):
    """Consensus multi-modèles de la page, limité aux heures où TOUS les modèles
    communs sont présents : ailleurs, la moyenne changerait de composition."""
    consensus, bas, haut, communs = _all_models_pivots(sub, site, col)
    if consensus is None:
        return None, None, None, communs
    s = sub[(sub["site"] == site) & sub["model"].isin(communs) & sub[col].notna()]
    complet = s.pivot_table(index="valid_time", columns="run_date", values=col,
                            aggfunc="count").reindex_like(consensus) == len(communs)
    return (*(p.where(complet).dropna(how="all").dropna(axis=1, how="all")
              for p in (consensus, bas, haut)), communs)


def _familles(labels):
    """Labels `_MEAN` → familles, dans l'ordre de la configuration."""
    return [m for m in SC.ENS_LABELS if SC.MEAN_LABEL_BY_BASE[m] in labels]


def _en_utc(df):
    return df.assign(valid_time=utc(df, ["run_date", "model", "site"]))


def _liste_runs(dates, modele=None):
    """Runs du plus ancien au plus récent. `hors_cycle` : cycle non attendu du
    modèle, donc nativement plus court que l'horizon."""
    attendus = SC.EXPECTED_CYCLES_BY_LABEL.get(modele)
    return [{"cycle": cycle(d), "date": iso(d),
             "hors_cycle": attendus is not None and db.utc_cycle(d).hour not in attendus}
            for d in dates]


def _convergence(sig, maintenant):
    par_modele = {m: _en_utc(mean_runs(sig, m, RUNS_MAX)) for m in SC.ENS_LABELS}
    par_modele = {m: s for m, s in par_modele.items() if not s.empty}
    ecarts_type = {m: _en_utc(mean_runs(sig, m, 1, kind="spread")) for m in par_modele}
    tous = _en_utc(mean_runs_all(sig, RUNS_MAX))
    temps = pd.concat([s["valid_time"] for s in (*par_modele.values(), tous)])
    heures = pd.date_range(temps.min(), temps.max(), freq="h")
    dates = {m: sorted(s["run_date"].unique()) for m, s in par_modele.items()}
    dates_tous = sorted(tous["run_date"].unique())
    variables = []
    for col, site, nom, unite in _VARS:
        dec, jeux = _DECIMALES[col], {}
        for m, sub in par_modele.items():
            piv = _runs_pivot(sub, site, col)
            if piv is None:
                continue
            recent, spread = max(piv.columns), _runs_pivot(ecarts_type[m], site, col)
            bornes = {}
            if spread is not None and recent in spread:
                bornes = {"bas": piv[recent] - spread[recent], "haut": piv[recent] + spread[recent]}
            jeux[m] = _jeu(piv, {d: i for i, d in enumerate(dates[m])}, heures, dec,
                           maintenant, **bornes)
        choix, retenus = [], {}
        for n in range(2, len(dates_tous) + 1):
            sub = tous[tous["run_date"].isin(dates_tous[-n:])]
            consensus, bas, haut, communs = _consensus(sub, site, col)
            communs = _familles(communs)
            cle = "+".join(communs) if consensus is not None and not consensus.empty else None
            choix.append({"n": n, "modeles": communs, "jeu": cle})
            if cle:   # le plus grand n d'une composition contient les plus petits
                retenus[cle] = consensus, bas, haut
        rangs = {d: i for i, d in enumerate(dates_tous)}
        for cle, (consensus, bas, haut) in retenus.items():
            r = max(consensus.columns)
            jeux[cle] = _jeu(consensus, rangs, heures, dec, maintenant, bas[r], haut[r])
        variables.append({
            "code": col, "nom": nom, "unite": unite, "decimales": dec, "note": _NOTES[col],
            "paliers": _PALIERS[col], "jeux": jeux, "tous": choix})
    return {"heures": [iso(h.tz_convert(LOCAL_TZ)) for h in heures],
            "tranches_j": _TRANCHES_J, "modeles": SC.ENS_LABELS,
            "runs": {**{m: _liste_runs(d, m) for m, d in dates.items()},
                     "tous": _liste_runs(dates_tous)},
            "runs_max": RUNS_MAX, "variables": variables}


def _largeur_bande(convergence, jeu, maintenant):
    """Largeur moyenne de la bande du run récent, par tranche d'échéance à venir."""
    b = jeu["bande"]
    d = pd.Series([None if x is None else y - x
                   for x, y in zip(b["bas"]["valeurs"], b["haut"]["valeurs"])], dtype=float)
    t = pd.DatetimeIndex(pd.to_datetime(
        convergence["heures"][b["bas"]["debut"]:][:len(d)], utc=True))
    return _par_tranche(d, ((t - maintenant) / pd.Timedelta(days=1)).to_numpy())


def _synthese(convergence, maintenant):
    """Trois mesures de l'incertitude sur T850, par tranche d'échéance : [mini, maxi]
    des modèles. La révision seule tromperait : une moyenne d'ensemble bouge peu à
    longue échéance parce qu'elle lisse, pas parce que la prévision est sûre."""
    v = convergence["variables"][0]
    seuls = {m: v["jeux"][m] for m in SC.ENS_LABELS if m in v["jeux"]}
    choix = next((c for c in v["tous"] if c["jeu"]), None)
    mesures = {
        "dispersion": [[None if x is None else x / 2 for x in
                        _largeur_bande(convergence, j, maintenant)]
                       for j in seuls.values() if j["bande"]],
        "desaccord": [_largeur_bande(convergence, v["jeux"][choix["jeu"]], maintenant)]
        if choix and v["jeux"][choix["jeu"]]["bande"] else [],
        "revision": [j["stabilite"] for j in seuls.values() if "stabilite" in j]}
    lignes, tenue, continu = [], 0, True
    for code, valeurs in mesures.items():
        cases = []
        for k in range(len(_TRANCHES_J)):
            x = [t[k] for t in valeurs if t[k] is not None]
            cases.append({"mini": round(min(x), 1), "maxi": round(max(x), 1),
                          "large": max(x) >= _REPERE_T850} if x else None)
        lignes.append({"code": code, "cases": cases})
    for k, borne in enumerate(_TRANCHES_J):
        cases = [li["cases"][k] for li in lignes]
        continu = continu and None not in cases and not any(c["large"] for c in cases)
        tenue = borne if continu else tenue
    return {"repere": _REPERE_T850, "lignes": lignes, "tenue_j": tenue,
            "complet": all(None not in li["cases"] for li in lignes),
            "modeles": choix["modeles"] if choix else []}


def _utc_iso(ts):
    return iso(pd.Timestamp(ts).tz_localize("UTC").tz_convert(LOCAL_TZ))


def _cycle_utc(ts):
    return None if nul(ts) is None else f"{pd.Timestamp(ts):%d/%m %HZ}"


def _flux(nom):
    return "scénarios" if nom == "membres" else "moyenne et dispersion"


def _controle(sig, maintenant):
    """Rapport de la page Contrôle des runs, et tableau de complétude où une case
    vide dit pourquoi elle l'est."""
    synthese, historique, anomalies = quality_report(
        db.mean_spread_db(sig), now_utc=maintenant, portees=portees_membres(sig),
        lire=lambda run_date, model: db.run_slice(sig, run_date, model))
    dernier = synthese.set_index("Modèle")["Dernier run UTC"]
    premier = historique.groupby("model")["run_utc"].min()
    attendus = expected_cycles(maintenant)
    # Même décompte que les anomalies : rien n'est attendu avant le premier run stocké.
    attendus = attendus[attendus["cycle_utc"] >= attendus["model"].map(premier).fillna(pd.Timestamp.min)]
    manque = {}
    for a in anomalies[anomalies["Type"] == "cycle manquant"].itertuples():
        suivi = nul(dernier[a.Modèle]) is not None and a[3] < dernier[a.Modèle]
        manque[(a.Modèle, a[3])] = "manquant" if suivi else "attente"
    # Mêmes runs que la page, dernier cycle entier compris.
    debut = historique.head(6 * 4 * SC.RUN_QUALITY_LOOKBACK_DAYS)["run_utc"].min()
    recents = historique[historique["run_utc"] >= debut]
    runs = {(r.model, r.run_utc): r for r in recents.itertuples()}
    labels = SC.ENS_LABELS + SC.MEAN_LABELS

    def case(label, t):
        r = runs.get((label, t))
        attendu = t.hour in SC.EXPECTED_CYCLES_BY_LABEL[label]
        if r is not None:
            etat = "partiel" if not r.complete else "complet" if attendu else "hors_cycle"
            return [etat, nombre(r.reach_h / 24)]
        return [manque.get((label, t), "hors_controle" if attendu else "non_attendu"), None]
    detail = {"manquant": "Jamais reçu : un run plus récent est arrivé depuis.",
              "attente": "Pas encore reçu : c'est peut-être un simple délai de parution."}
    return {
        "jours": SC.RUN_QUALITY_LOOKBACK_DAYS, "delai_h": SC.PUBLICATION_LAG_HOURS,
        "trou_h": SC.PERSIST_MAX_GAP_H, "peremption_h": SC.PEREMPTION_ENS_H,
        "attendus": len(attendus),
        "manquants": sum(e == "manquant" for e in manque.values()),
        "en_attente": sum(e == "attente" for e in manque.values()),
        "flux": [{
            "modele": s["Modèle"].removesuffix("_MEAN"), "flux": _flux(s["Flux"]),
            "cycle": _cycle_utc(s["Dernier run UTC"]),
            "date": None if nul(s["Dernier run UTC"]) is None else _utc_iso(s["Dernier run UTC"]),
            "perime_le": None if nul(s["Dernier run UTC"]) is None else
            _utc_iso(s["Dernier run UTC"] + pd.Timedelta(hours=SC.PEREMPTION_ENS_H)),
            "portee_h": round(s["Portée (h)"]), "completude": s["Complétude"],
            "fraicheur": s["Fraîcheur empirique"],
            "attendu": _cycle_utc(s["Dernier cycle attendu UTC"]),
            "publication": s["Publication"]} for s in synthese.to_dict("records")],
        "colonnes": [{"modele": m.removesuffix("_MEAN"),
                      "flux": _flux("mean" if m in SC.MEAN_LABELS else "membres")} for m in labels],
        "lignes": [{"cycle": _cycle_utc(t), "cases": [case(m, t) for m in labels]}
                   for t in sorted({*recents["run_utc"], *(t for _, t in manque)}, reverse=True)],
        "anomalies": [{
            "modele": a.Modèle.removesuffix("_MEAN"), "flux": _flux(a.Flux),
            "cycle": _cycle_utc(a[3]), "type": a.Type,
            "detail": detail[manque[(a.Modèle, a[3])]] if a.Type == "cycle manquant" else a[5]}
            for a in anomalies.itertuples()]}


def construire_fiabilite(maintenant):
    """Page complète (dict). Lève ExportRefuse sans moyenne d'ensemble, ou si le
    magasin demandé a cédé la place à la copie git gelée."""
    sig = db.db_signature()
    moyennes = db.mean_spread_db(sig)
    origine = moyennes.attrs.get("origine")
    if moyennes.empty:
        raise ExportRefuse("aucune moyenne d'ensemble lisible")
    if store.store_active() and origine != store.ORIGINE_MAGASIN:
        raise ExportRefuse("moyennes d'ensemble du magasin illisibles")
    convergence = _convergence(sig, maintenant)
    utiles = [c["n"] for c in convergence["variables"][0]["tous"] if c["jeu"]]
    return {
        **entete(SCHEMA, maintenant), "origine": origine,
        # « Tous modèles » s'ouvre sur le plus grand nombre de runs comparables.
        "defaut": {"modele": "tous", "runs": min(N_RUNS, max(utiles))} if utiles
        else {"modele": next(iter(convergence["variables"][0]["jeux"]), SC.ENS_LABELS[0]),
              "runs": N_RUNS},
        "synthese": _synthese(convergence, maintenant),
        "convergence": convergence, "controle": _controle(sig, maintenant)}
