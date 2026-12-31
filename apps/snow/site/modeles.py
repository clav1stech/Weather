# -*- coding: utf-8 -*-
"""Export JSON de la page « Modèles » du site statique neige : `modeles.json`
(liste des runs, variables, maille fine Météo-France) et un fichier par run dans
`runs/`, chargé par le navigateur au choix du run.

Mêmes calculs que les pages « Explorer un run » et « Maille fine Météo-France ».
Les runs sont traités un à la fois : seules les médianes par modèle sont gardées
d'un run à l'autre, pour l'écart au run précédent."""

import pandas as pd

from apps.snow import snow_config as SC
from apps.snow.app.data import db, store
from apps.snow.app.data.runsets import latest_complete_run_sub, latest_run_sub
from apps.snow.app.domains.neige import weather_type as W
from apps.snow.app.pages import meteofrance as MF
from apps.snow.app.pages.explore import _VARS, _seuils_repere
from apps.snow.app.runtime import LOCAL_TZ
from apps.snow.site.commun import (ExportRefuse, cycle, entete, hors_cycle, iso,
                                   nombre, nul, serialiser, utc)
from core.stats.ensemble import model_data, super_ensemble

# À incrémenter à tout changement incompatible, avec SCHEMA dans modeles.js.
SCHEMA = 1

# Décimales affichées et exportées, par variable.
_DECIMALES = {"t2m": 1, "t850": 1, "t500": 1, "pmsl": 1, "raf": 1, "epaisseur": 0,
              "iso0": 0, "z500": 0, "neige": 2, "hneige": 2}
_NOTES = {
    "t2m": "Température de l'air à 2 m, à l'altitude de la maille du modèle.",
    "t850": "Température vers 1 500 m, entre le village et le sommet. Elle dit si la masse "
            "d'air est assez froide : sous les tirets, la neige devient probable au sommet ou "
            "au village.",
    "pmsl": "Pression ramenée au niveau de la mer. Une chute rapide annonce un changement de "
            "temps ; elle ne dit rien à elle seule de la neige.",
    "epaisseur": "Épaisseur de la couche d'air entre 1000 et 500 hPa. Plus elle est faible, "
                 "plus l'air est froid sur toute sa hauteur. Sous les tirets, il l'est assez "
                 "pour favoriser la neige à ce lieu.",
    "iso0": "Altitude où l'air passe sous 0 °C. La neige tient en général jusqu'à "
            f"{SC.LPN_MARGE_M} m plus bas.",
    "z500": "Altitude du niveau 500 hPa. Haute : temps anticyclonique. Basse : temps perturbé. "
            "Élément de contexte, sans seuil.",
    "t500": "Température vers 5 500 m. Élément de contexte, sans seuil.",
    "neige": "Neige tombée pendant l'heure qui précède. La médiane reste souvent proche de 0 "
             "même quand il va neiger, car les scénarios ne placent pas la chute à la même "
             "heure. Les cumuls par jour sont sur la page Prévision.",
    "hneige": "Manteau calculé par chaque modèle sur sa propre maille, pas une mesure. Les "
              "modèles partent de hauteurs différentes : comparez leur évolution, pas leur niveau.",
    "raf": "Rafale la plus forte de l'heure qui précède."}

_STATS = {"min": "Min", "p10": "P10", "p25": "P25", "mediane": "Médiane", "p75": "P75",
          "p90": "P90", "max": "Max", "dispersion": "Spread"}
_CLE = ["run_date", "model", "member", "site"]
_MF_DETERMINISTES = (SC.AROME_PI_MODEL, SC.AROME_IFS_MODEL)


def _colonne(serie, heures, decimales):
    """Série indexée en UTC → liste alignée sur `heures`, None pour une absence."""
    v = serie.reindex(heures).astype(float).round(decimales) + 0.0
    if not decimales:
        return [None if pd.isna(x) else int(x) for x in v]
    return [nul(x) for x in v]


def _ruptures(presents, depart):
    """Changements des modèles présents après le départ du run : [{i, modeles}].
    Un éventail qui perd un modèle change de largeur sans que la prévision change."""
    out, avant = [], None
    for i, ligne in enumerate(presents.itertuples(index=False)):
        noms = [m for m, la in zip(presents.columns, ligne) if la]
        if i >= depart and noms and avant is not None and noms != avant:
            out.append({"i": i, "modeles": noms})
        avant = noms or avant
    return out


def _variable(sub_site, var, heures, depart, medianes, precedentes):
    """Super-ensemble et détail par modèle d'une variable, None si aucun modèle ne
    la fournit. Range les médianes par modèle dans `medianes`."""
    if not sub_site[var].notna().any():
        return None
    dec = _DECIMALES[var]
    sub_site = sub_site[["valid_time", "model", "member", var]].dropna(subset=[var])
    # Échéances groupées par effectif : sans case vide dans la matrice des membres,
    # les quantiles se calculent en bloc. Mêmes valeurs, bien plus vite.
    effectif = sub_site.groupby("valid_time")[var].transform("size")
    se = pd.concat([super_ensemble(g, var, seuil=0.0)
                    for _, g in sub_site.groupby(effectif)]).set_index("valid_time")
    out = {c: _colonne(se[nom], heures, dec) for c, nom in _STATS.items()}
    out["membres"] = _colonne(se["n_membres"], heures, 0)
    out["nb_modeles"] = _colonne(se["n_models"], heures, 0)
    out["modeles"], presents = {}, {}
    for modele in SC.ENS_LABELS:
        data = model_data(sub_site, modele, var)
        if data is None:
            continue
        stats, membres, controle = data
        stats = stats.set_index("valid_time")
        medianes[(modele, var)] = stats["median"]
        presents[modele] = stats["median"].reindex(heures).notna()
        avant = precedentes.get((modele, var))
        out["modeles"][modele] = {
            "mediane": _colonne(stats["median"], heures, dec),
            "p10": _colonne(stats["p10"], heures, dec),
            "p90": _colonne(stats["p90"], heures, dec),
            "controle": None if controle is None else _colonne(controle, heures, dec),
            "membres": _colonne(membres.notna().sum(axis=1), heures, 0),
            "ecart": None if avant is None else
            _colonne(stats["median"] - avant, heures, dec)}
    out["ruptures"] = _ruptures(pd.DataFrame(presents), depart)
    return out


def _absent(modele, run_date):
    """Pourquoi un modèle manque à un cycle : non attendu, ou non reçu."""
    attendus = SC.EXPECTED_CYCLES_BY_LABEL[modele]
    if db.utc_cycle(run_date).hour in attendus:
        return {"modele": modele, "motif": "aucun run complet reçu pour ce cycle"}
    return {"modele": modele, "motif": "pas attendu à ce cycle (run complet à "
            + " et ".join(f"{c:02d}Z" for c in attendus) + ")"}


def _run(sub, historique, reduits=None, cycle_unique=None):
    """Fichier d'un run ou d'un assemblage (dict). `historique` : modèle →
    {run_date: médianes}, complété par les runs de `sub`."""
    sub = sub.assign(valid_time=utc(sub, _CLE))
    heures = pd.date_range(sub["valid_time"].min(), sub["valid_time"].max(), freq="h")
    dates = sub.groupby("model", observed=True)["run_date"].max()
    sources, precedentes = [], {}
    for modele, rd in dates.items():
        anterieurs = [d for d in historique.get(modele, {}) if d < rd]
        avant = max(anterieurs, default=None)
        if avant is not None:
            precedentes.update({(modele, *c): m
                                for c, m in historique[modele][avant].items()})
        sources.append({
            "modele": modele, "cycle": cycle(rd), "date": iso(rd),
            "reserve": (reduits or {}).get(modele), "hors_cycle": hors_cycle(modele, rd),
            "precedent": None if avant is None else cycle(avant)})
    # Première échéance postérieure au départ du run le plus récent du lot.
    depart = int((heures < pd.Timestamp(iso(dates.max())).tz_convert("UTC")).sum())
    sites = {}
    for site, variables in _VARS.items():
        sub_site = sub[sub["site"] == site]
        medianes = {}
        avant = {(m, v): x for (m, s, v), x in precedentes.items() if s == site}
        sites[site] = {v: _variable(sub_site, v, heures, depart, medianes, avant)
                       for v, *_ in variables}
        for (m, v), x in medianes.items():
            historique.setdefault(m, {}).setdefault(dates[m], {})[(site, v)] = x
    return {
        "schema": SCHEMA, "sources": sources,
        "absents": [] if cycle_unique is None else
        [_absent(m, cycle_unique) for m in SC.ENS_LABELS if m not in dates.index],
        "depart": depart,
        "heures": [iso(h.tz_convert(LOCAL_TZ)) for h in heures], "sites": sites}


def _runs(sig):
    """({chemin: octets}, liste des choix), un run en mémoire à la fois."""
    fichiers, historique, cycles = {}, {}, []
    for run in db.membres_par_run(sig):
        valides = run[SC.ENS_VAR_COLS].notna().any(axis=1).groupby(
            run["model"], observed=True).transform("any")
        run = run[valides]
        if run.empty:
            continue
        rd = run["run_date"].iloc[0]
        x = _run(run, historique, cycle_unique=rd)
        nom = f"runs/{db.utc_cycle(rd):%Y%m%d%H}.json"
        fichiers[nom] = serialiser(x)
        cycles.append({"nom": db.run_label_text(rd), "fichier": nom,
                       "modeles": [s["modele"] for s in x["sources"]]})
    choix = []
    for code, nom, (sub, reduits) in (
            ("frais", "Le plus frais", (latest_run_sub(sig), {})),
            ("plein", "Horizon plein", latest_complete_run_sub(sig))):
        x = _run(sub, historique, reduits)
        fichiers[f"runs/{code}.json"] = serialiser(x)
        choix.append({"code": code, "nom": nom, "fichier": f"runs/{code}.json",
                      "cycles": [f"{s['modele']} {s['cycle']}" for s in x["sources"]]})
    return fichiers, choix, cycles[::-1]


def _deterministe(sig, modele, t):
    """Météogramme horaire d'AROME-PI ou AROME-IFS, échéances à venir, par lieu."""
    det = db.latest_mf_local_deterministic(sig, modele)
    if det.empty:
        return {"modele": modele, "motif": f"Aucun run {modele} disponible.", "sites": {}}
    rd, sites = det["run_date"].max(), {}
    for site in SC.SITE_CODES:
        s = MF._deterministic_series(det, site, t)
        if s.empty:
            continue
        s = s.set_index(pd.DatetimeIndex(utc(s, [])))
        heures = pd.date_range(s.index.min(), s.index.max(), freq="h")
        eau = s["pluie_mm"] + s["neige_mm"]
        sites[site] = {
            "heures": [iso(h.tz_convert(LOCAL_TZ)) for h in heures],
            "pluie": _colonne(s["pluie_mm"], heures, 1),
            "neige": _colonne(s["neige_mm"], heures, 1),
            "t2m": _colonne(s["t2m_c"], heures, 1),
            "bilan": f"{nombre(eau.sum())} mm d'eau en {len(s)} h, "
                     f"dont {nombre(s['neige_mm'].sum())} mm sous forme de neige"}
    return {"modele": modele, "cycle": cycle(rd), "date": iso(rd), "origine": det.attrs.get("origine"),
            "motif": None if sites else
            f"Toutes les échéances du dernier run ({cycle(rd)}) sont passées.", "sites": sites}


def _ensemble(modele, membres, attendus):
    """Cumuls de neige des membres d'un ensemble régional, par fenêtre de 24 h
    glissantes : jamais rangés dans une journée civile."""
    base = {"modele": modele, "membres": attendus, "sites": {}}
    if membres is None or membres.empty:
        return {**base, "motif": f"Aucun cycle {modele} dans le magasin de données pour le moment."}
    rd = membres["run_date"].max()
    depart = db.utc_cycle(rd)
    for site in SC.SITE_CODES:
        dist = MF._member_windows(membres, site)
        table = MF._exceedance_table(dist)
        if table.empty:
            continue
        probas = table.set_index("Fenêtre")
        fenetres = []
        for fin_h, g in dist.groupby("window_order"):
            nom, neige = g["window"].iloc[0], g["neige_cm"].dropna()
            if neige.empty:
                continue
            debut_h = int(nom.split("–")[0])
            q = neige.quantile([.1, .25, .5, .75, .9])
            fenetres.append({
                "nom": nom, **{c: iso((depart + pd.Timedelta(hours=n)).tz_convert(LOCAL_TZ))
                               for c, n in (("debut", debut_h), ("fin", int(fin_h)))},
                "valeurs": [round(v, 1) for v in sorted(neige)],
                "quantiles": [round(v, 1) for v in q],
                "probas": [str(probas.at[nom, f"≥ {s:.0f} cm"]) for s in SC.PALIERS_NEIGE_CM],
                "membres": len(neige)})
        base["sites"][site] = fenetres
    return {**base, "cycle": cycle(rd), "date": iso(rd), "origine": membres.attrs.get("origine"),
            "perime_le": iso(depart.tz_convert(LOCAL_TZ) + pd.Timedelta(hours=SC.PEREMPTION_ENS_H)),
            "motif": None if base["sites"] else f"{modele} : aucune valeur exploitable."}


def _type_precipitation(sig, t):
    """Frise du type de précipitation AROME-PI, une ligne par lieu."""
    pi = db.latest_mf_local_deterministic(sig, SC.AROME_PI_MODEL)
    lignes = {s: MF._ptype_frise(pi, s, t) for s in SC.SITE_CODES}
    lignes = {s: {iso(r.valid_time): {"categorie": r.categorie, "libelle": r.label,
                                      "code": int(r.code)} for r in f.itertuples()}
              for s, f in lignes.items() if not f.empty}
    heures = sorted({h for li in lignes.values() for h in li})
    return {"cycle": None if pi.empty else cycle(pi["run_date"].max()), "heures": heures,
            "lignes": {s: [li.get(h) for h in heures] for s, li in lignes.items()}}


_PORTEES = (
    f"{SC.AROME_PI_MODEL} jusqu'à {SC.AROME_PI_HORIZON_H} h, "
    f"{SC.AROME_IFS_MODEL} jusqu'à {SC.AROME_IFS_HORIZON_H} h, "
    f"{SC.PE_AROME_MODEL} ({SC.PE_AROME_MEMBER_COUNT} scénarios) jusqu'à "
    f"{SC.PE_AROME_DAILY_STEPS_S[-1] // 3600} h, {SC.PE_ARPEGE_MODEL} "
    f"({SC.PE_ARPEGE_MEMBER_COUNT} scénarios) jusqu'à {SC.PE_ARPEGE_DAILY_STEPS_S[-1] // 3600} h")


def _maille_fine(maintenant):
    sig = db.mf_local_signature()
    t = maintenant.tz_convert(LOCAL_TZ).tz_localize(None)
    return {
        "deterministes": [_deterministe(sig, m, t) for m in _MF_DETERMINISTES],
        "ensembles": [
            _ensemble(SC.PE_AROME_MODEL, db.latest_mf_local_members(sig),
                      SC.PE_AROME_MEMBER_COUNT),
            _ensemble(SC.PE_ARPEGE_MODEL,
                      db.latest_mf_regional_members(db.mf_regional_signature()),
                      SC.PE_ARPEGE_MEMBER_COUNT)],
        "portees": _PORTEES,
        "paliers": [f"{s:.0f}" for s in SC.PALIERS_NEIGE_CM],
        "ratio": nombre(W.RATIO_NEIGE_CM_PAR_MM, 0),
        "types": _type_precipitation(sig, t)}


def construire_modeles(maintenant):
    """{nom de fichier: contenu} de la page, l'index en dernier : un visiteur ne
    voit jamais un run annoncé avant d'être servi. Lève ExportRefuse sans run
    d'ensemble, ou si le magasin demandé a cédé la place à la copie git gelée."""
    sig = db.db_signature()
    origine = db.members_db(sig).attrs.get("origine")
    fichiers, choix, cycles = _runs(sig)
    if not cycles:
        raise ExportRefuse("aucun run d'ensemble lisible")
    if store.store_active() and origine != store.ORIGINE_MAGASIN:
        raise ExportRefuse("runs d'ensemble du magasin illisibles")
    index = {
        **entete(SCHEMA, maintenant), "origine": origine,
        "fenetre_jours": SC.ENS_MEMBERS_WINDOW_DAYS, "modeles": SC.ENS_LABELS,
        "choix": choix, "cycles": cycles,
        "sites": [{"code": s, "nom": SC.SITE_BY_CODE[s]["nom"], "variables": [
            {"code": v, "nom": nom, "unite": unite, "decimales": _DECIMALES[v],
             "note": _NOTES[v],
             "reperes": [{"nom": n, "valeur": x} for n, x in sorted(
                 (_seuils_repere(v) or {}).items(), key=lambda r: -r[1])]}
            for v, nom, unite in variables]} for s, variables in _VARS.items()],
        "maille_fine": _maille_fine(maintenant)}
    return {**fichiers, "modeles.json": index}
