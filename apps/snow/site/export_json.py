# -*- coding: utf-8 -*-
"""Export JSON du site statique neige, un fichier par page : Prévision (bulletin
ici, vue d'ensemble dans `apercu.py`), Observations (`observations.py`), Modèles
(`modeles.py`, avec un fichier par run dans `runs/`) et Fiabilité (`fiabilite.py`).

Aucune règle métier ici : contrat, repondération, révisions, scénario et coupe
par altitude viennent des fonctions des pages Streamlit. Le navigateur ne fait
qu'afficher ces fichiers et comparer l'horloge aux échéances `perime_le`.

Lecture seule des données. Usage (racine du dépôt), magasin externe :
    WEATHER_STORE=1 python apps/snow/site/export_json.py
"""

import argparse
import os
import re
import sys
import time

_ICI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(_ICI))))

import pandas as pd  # noqa: E402

from apps.snow import snow_config as SC  # noqa: E402
from apps.snow.app.data import db, store  # noqa: E402
from apps.snow.app.domains.neige import bulletin as B  # noqa: E402
from apps.snow.app.domains.neige import logic  # noqa: E402
from apps.snow.app.domains.neige.contrat import (_paris, contrat,  # noqa: E402
                                                 jour_civil)
from apps.snow.app.domains.neige.page import profil_maille_fine  # noqa: E402
from apps.snow.app.domains.neige.revisions import (METHODE_REVISIONS,  # noqa: E402
                                                   revisions)
from apps.snow.app.runtime import LOCAL_TZ  # noqa: E402
from apps.snow.site.apercu import construire_apercu  # noqa: E402
from apps.snow.site.commun import (ExportRefuse, cycle, entete, iso,  # noqa: E402
                                   nul, pct, serialiser, type_connu)
from apps.snow.site.fiabilite import construire_fiabilite  # noqa: E402
from apps.snow.site.modeles import construire_modeles  # noqa: E402
from apps.snow.site.observations import construire_observations  # noqa: E402
from core.ui.dates import date_fr  # noqa: E402

# À incrémenter à tout changement incompatible, avec SCHEMA dans prevision.js.
SCHEMA = 3
N_JOURS = 15
SORTIE = os.path.join(_ICI, "public", "donnees")
# Seuls fichiers que l'export peut supprimer : ceux des runs, nommés par cycle.
_FICHIER_RUN = re.compile(r"\d{10}\.json")

_BLOCS = (("ensemble", "Ensembles mondiaux", "run", SC.PEREMPTION_ENS_H),
          ("maille_fine", "Maille fine", "collecte", SC.PEREMPTION_HD_H),
          ("regional", "Ensembles Météo-France", "run", SC.PEREMPTION_ENS_H))


def _ligne(r, proba):
    """Une ligne du contrat avec sa proba affichée et ses états en clair."""
    return {
        "evenement": r["evenement"], "court": B._COURT[r["evenement"]],
        "seuil": None if nul(r["seuil"]) is None else B._seuil(r),
        "proba": nul(proba), "pct": pct(proba),
        "disponibilite": r["disponibilite"], "motif": nul(r["motif"]),
        "fraicheur": nul(r["fraicheur"]), "origine": nul(r["origine"]),
        "support": r["support"], "debut": iso(r["debut"]), "fin": iso(r["fin"]),
        "fenetre": B._fenetre(r), "heures_attendues": int(r["heures_attendues"]),
        "heures_couvertes": int(r["heures_couvertes"]),
        "membres_oui": int(r["membres_oui"]),
        "membres_classables": int(r["membres_classables"]),
        "detail": B._detail_modeles(r["par_modele"])}


def _revisions(series):
    """Séries d'un jour → {motif, delta, series} ; `e` = date de l'édition."""
    n_max = max((int(s["proba"].notna().sum()) for s in series.values()), default=0)
    if n_max < 2:
        cause = ("une seule édition reconstructible" if n_max
                 else "aucune édition n'atteint encore ce jour")
        return {"motif": f"Historique insuffisant : {cause} dans la fenêtre "
                         "des membres conservés.", "delta": None, "series": {}}
    ref = next(iter(series.values()))
    delta = nul(ref["delta_pp"].iloc[-1]) if len(ref) else None
    return {"motif": None, "delta": None if delta is None else round(delta),
            "trous": int(ref["proba"].isna().sum()),
            "changements": int((ref["composition_changee"] == True).sum()),  # noqa: E712
            "series": {e: [
                {"e": iso(p.edition), "proba": nul(p.proba), "pct": pct(p.proba),
                 "delta": None if nul(p.delta_pp) is None else round(p.delta_pp),
                 "disponibilite": p.disponibilite, "motif": nul(p.motif),
                 "modeles_changes": p.composition_changee is True,
                 "detail": p.detail or None}
                for p in s.itertuples(index=False)] for e, s in series.items()}}


def _site(site, c, sig, j0):
    """Bulletin d'un site, même assemblage que `bulletin.page_bulletin`."""
    evenements = B._EVENEMENTS[site]
    ens = c[(c["bloc"] == "ensemble") & (c["site"] == site)].copy()
    ens["jour"] = ens["debut"].map(lambda d: d.tz_localize(None))
    ens["proba_aff"] = [logic.proba_ponderee(pm, B._avance(j, j0))
                        for pm, j in zip(ens["par_modele"], ens["jour"])]
    par = {(r.evenement, r.jour): r for r in ens.itertuples(index=False)}
    jours_ens = sorted(pd.Timestamp(j) for j in ens["jour"].unique())[:N_JOURS]

    autres = c[(c["site"] == site) & c["fin"].notna()].copy()
    autres["jour"] = [r.debut.tz_localize(None) if r.bloc == "maille_fine"
                      else jour_civil(pd.Series([r.fin.tz_localize(None)])).iloc[0]
                      for r in autres.itertuples()]
    editions, jours = {}, []
    for jour in jours_ens:
        series = revisions(sig, site, tuple(e for e, *_ in evenements), jour)
        for s in series.values():
            editions.update({iso(t): x for t, x in zip(s["edition"], s["sources"])})
        valeurs = {}
        for e, *_ in evenements:
            r = par[(e, jour)]._asdict()
            valeurs[e] = {**_ligne(r, r["proba_aff"]),
                          "niveau": logic.niveau_proba(r["proba_aff"])}
        du_jour = autres[autres["jour"] == jour]
        jours.append({
            "date": f"{jour:%Y-%m-%d}", "abrege": date_fr(jour, "%a"),
            "quantieme": f"{jour:%d}", "long": date_fr(jour, "%A %d %B"),
            "scenario": B._scenario(site, par, jour, evenements),
            "valeurs": valeurs,
            "maille_fine": [_ligne(r, r["proba"]) for r in
                            du_jour[du_jour["bloc"] == "maille_fine"].to_dict("records")],
            "regional": [_ligne(r, logic.proba_ponderee(r["par_modele"],
                                                        B._avance(jour, j0)))
                         for r in du_jour[du_jour["bloc"] == "regional"].to_dict("records")],
            "revisions": _revisions(series)})
    return {
        "code": site, "nom": SC.SITE_BY_CODE[site]["nom"],
        "libelle": B._libelle_site(site), "principal": evenements[0][0],
        "evenements": [
            {"code": e, "libelle": lib, "court": B._COURT[e],
             "definition": d or B._seuil(par[(e, jours_ens[0])]._asdict()),
             # Proche du complément de « sec » : repliée, comme dans Streamlit.
             "trace": e != "precip"} for e, lib, d in evenements],
        "editions": editions, "jours": jours}


def _coupe(heure):
    """Coupe par altitude, commune aux deux sites → (coupe, sources)."""
    profil, (pi, _), (ifs, _) = profil_maille_fine(
        db.load_hd(db.hd_signature()), db.mf_local_signature(), heure.tz_localize(None))
    jours = {}
    if profil.available:
        # Une heure de type inconnu n'entre dans aucun créneau.
        d = profil.daily[type_connu(profil.daily)]
        for jour, g in d.groupby(pd.to_datetime(d["date"])):
            colonnes, lignes = B.creneaux_phase(g)
            jours[f"{jour:%Y-%m-%d}"] = {"colonnes": colonnes, "lignes": [
                {"altitude": alt, "cellules": [
                    {"phase": None if x.get("vide") else x["texte"], "aide": x["aide"]}
                    for x in cellules]} for alt, cellules in lignes]}
    sources = [{"modele": m, "date": iso(df["run_date"].max()),
                "cycle": cycle(df["run_date"].max())}
               for m, df in ((SC.AROME_PI_MODEL, pi), (SC.AROME_IFS_MODEL, ifs))
               if df is not None and not df.empty]
    return {"motif": (profil.reason or "Maille fine indisponible.") if not jours
            else "Maille fine hors couverture pour cette date (fenêtre glissante de 48 h).",
            "sources": sources, "jours": jours}


def _blocs(c):
    """Sources effectivement lues par bloc, et instant où la plus ancienne
    franchit le seuil de péremption du contrat."""
    out = []
    for code, nom, nature, seuil_h in _BLOCS:
        lignes = c[(c["bloc"] == code) & (c["sources"].map(len) > 0)]
        src = lignes["sources"].iloc[0] if len(lignes) else []
        dates = [_paris(t) for _, t, _ in src]
        out.append({
            "code": code, "nom": nom, "nature": nature, "seuil_h": seuil_h,
            "origine": nul(lignes["origine"].iloc[0]) if len(lignes) else None,
            "plus_ancienne": min(dates).isoformat() if dates else None,
            "perime_le": (min(dates) + pd.Timedelta(hours=seuil_h)).isoformat()
            if dates else None,
            "sources": [{"modele": m, "date": iso(t), "origine": o,
                         "cycle": cycle(t) if nature == "run" else None}
                        for m, t, o in src]})
    return out


def construire(maintenant=None):
    """Bulletin complet (dict sérialisable). `maintenant` = instant avec fuseau,
    None = horloge. Lève ExportRefuse si aucun jour n'est classable, ou si le
    magasin demandé a cédé la place à la copie git gelée."""
    maintenant = (pd.Timestamp.now(tz="UTC") if maintenant is None
                  else pd.Timestamp(maintenant).tz_convert("UTC"))
    heure = maintenant.floor("h").tz_convert(LOCAL_TZ)
    sig = db.db_signature()
    c = contrat(sig, db.hd_signature(), db.mf_local_signature(),
                db.mf_regional_signature(), heure)
    ens = c[c["bloc"] == "ensemble"]
    if not ens["membres_classables"].sum():
        raise ExportRefuse("aucun jour classable dans les ensembles")
    if store.store_active() and (ens["origine"] == store.ORIGINE_GIT).any():
        raise ExportRefuse("magasin illisible, seule la copie git gelée répond")
    j0 = heure.tz_localize(None).normalize()
    return {
        **entete(SCHEMA, maintenant), "methode_revisions": METHODE_REVISIONS,
        "blocs": _blocs(c), "coupe": _coupe(heure),
        "apercu": construire_apercu(sig, maintenant),
        "sites": [_site(s, c, sig, j0) for s in SC.SITE_CODES]}


def _runs_sortis(noms, dossier):
    """Fichiers de runs en place, absents de la publication. Une publication sans
    aucun run n'en supprime aucun."""
    runs = os.path.join(dossier, "runs")
    if not os.path.isdir(runs) or not any(n.startswith("runs/") for n in noms):
        return []
    return [os.path.join(runs, n) for n in sorted(os.listdir(runs))
            if _FICHIER_RUN.fullmatch(n) and f"runs/{n}" not in noms]


def _lire(chemin):
    if not os.path.exists(chemin):
        return None
    with open(chemin, "rb") as f:
        return f.read()


def ecrire(pages, dossier=SORTIE):
    """Publie toutes les pages {nom de fichier: contenu, ou octets déjà sérialisés}
    ou aucune : tout est sérialisé et posé à côté avant la première substitution.
    Les runs sortis de la fenêtre sont supprimés en dernier. Un échec en cours de
    route remet les fichiers précédents, supprimés compris. Renvoie les tailles."""
    octets = {nom: page if isinstance(page, bytes) else serialiser(page)
              for nom, page in pages.items()}
    chemins = {nom: os.path.join(dossier, *nom.split("/")) for nom in octets}
    avant = {}
    try:
        for nom, chemin in chemins.items():
            os.makedirs(os.path.dirname(chemin), exist_ok=True)
            with open(f"{chemin}.tmp", "wb") as f:
                f.write(octets[nom])
        for chemin in chemins.values():
            ancien = _lire(chemin)
            os.replace(f"{chemin}.tmp", chemin)
            avant[chemin] = ancien
        for chemin in _runs_sortis(octets, dossier):
            ancien = _lire(chemin)
            os.remove(chemin)
            avant[chemin] = ancien
    except BaseException:
        for chemin, ancien in avant.items():
            if ancien is None:
                os.remove(chemin)
            else:
                with open(chemin, "wb") as f:
                    f.write(ancien)
        raise
    finally:
        for chemin in chemins.values():
            if os.path.exists(f"{chemin}.tmp"):
                os.remove(f"{chemin}.tmp")
    return {nom: len(o) for nom, o in octets.items()}


def main():
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--sortie", default=SORTIE, help="dossier des fichiers JSON")
    dossier = p.parse_args().sortie
    debut = time.monotonic()
    # Même instant pour toutes les pages : elles décrivent un seul état.
    maintenant = pd.Timestamp.now(tz="UTC")
    try:
        tailles = ecrire({"prevision.json": construire(maintenant),
                          "observations.json": construire_observations(maintenant),
                          **construire_modeles(maintenant),
                          "fiabilite.json": construire_fiabilite(maintenant)}, dossier)
    except ExportRefuse as e:
        sys.exit(f"Export refusé : {e}. Les fichiers en place sont conservés.")
    runs = [t for nom, t in tailles.items() if nom.startswith("runs/")]
    print(f"{os.path.join(dossier, 'runs')} : {len(runs)} fichiers, "
          f"{sum(runs) / 1024:.0f} Kio au total, {max(runs) / 1024:.0f} Kio au plus")
    for nom, taille in tailles.items():
        if nom.startswith("runs/"):
            continue
        print(f"{os.path.join(dossier, nom)} : {taille / 1024:.0f} Kio")
    print(f"Export en {time.monotonic() - debut:.1f} s")


if __name__ == "__main__":
    main()
