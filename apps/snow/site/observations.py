# -*- coding: utf-8 -*-
"""Export JSON de la page « Observations » du site statique neige : mêmes
fonctions que `domains/observations/page.py`, sur les mêmes données.

Deux écarts voulus avec Streamlit, pour ne rien afficher de trompeur :
- une carte ne montre que le dernier relevé de sa station. `latest_obs` retient la
  dernière valeur connue de CHAQUE colonne, donc une mesure ancienne sous une
  heure récente quand un champ manque ;
- iso 0° et gradient comparent des stations relevées à la même heure."""

import pandas as pd

from apps.snow import snow_config as SC
from apps.snow.app.data import store
from apps.snow.app.data.observations import (daily_txtn_obs, load_obs,
                                             obs_signature, obs_window)
from apps.snow.app.domains.observations import logic
from apps.snow.app.runtime import LOCAL_TZ
from apps.snow.site.commun import (ExportRefuse, degres, entete, entier, iso,
                                   nul)
from core.ui.dates import date_fr

# À incrémenter à tout changement incompatible, avec SCHEMA dans observations.js.
SCHEMA = 1

# (colonne, libellé, unité, facteur) : m/s → km/h pour le vent.
_MESURES = (("hneige", "Neige au sol", "cm", 1), ("raf", "Rafales", "km/h", 3.6),
            ("vent_ff", "Vent moyen", "km/h", 3.6), ("humidite", "Humidité", "%", 1))


def _perime(ts):
    return iso(ts + pd.Timedelta(hours=SC.OBS_PERIMEE_H))


def _metres(x):
    return f"{x:,.0f}".replace(",", " ")


def _station(station, rang, obs):
    """Dernier relevé d'une station. Valeur absente → None, avec sa raison."""
    g = obs[obs["station_id"] == station["id"]]
    r = g.iloc[-1] if len(g) else None

    def mesure(col, nom, unite, facteur):
        v = None if r is None else nul(r[col])
        return {"nom": nom, "unite": unite,
                "valeur": None if v is None else str(entier(v * facteur)),
                "motif": None if v is not None else
                "absente du dernier relevé" if g[col].notna().any() else "non fournie par cette station"}
    return {"code": station["id"], "nom": station["nom"],
            "altitude": f"{_metres(station['alt'])} m", "rang": rang,
            "reference": station["reference"],
            "profil": station["profil"].split(" — ")[0],
            "heure": None if r is None else iso(r["valid_time"]),
            "perime_le": None if r is None else _perime(r["valid_time"]),
            "temperature": None if r is None or nul(r["t"]) is None else degres(r["t"]),
            "mesures": [mesure(*m) for m in _MESURES]}


def _simultanees(obs):
    """Relevés de l'heure récente où le plus de stations donnent une température."""
    recent = obs[(obs["valid_time"] > obs["valid_time"].max()
                  - pd.Timedelta(hours=SC.OBS_PERIMEE_H)) & obs["t"].notna()]
    if recent.empty:
        return recent
    n = recent.groupby("valid_time").size()
    return recent[recent["valid_time"] == n[n == n.max()].index.max()]


def _signaux(obs):
    """Iso 0° et gradient observés, avec les stations qui les portent."""
    r = _simultanees(obs)
    if len(r) < 2:
        vide = {"valeur": "—", "detail": "Moins de deux stations relevées à la même heure."}
        return {"heure": None, "perime_le": None, "iso0": {**vide, "altitude": None},
                "gradient": {**vide, "inversion": False}}
    r = (r.assign(alt=r["station_id"].map({s["id"]: s["alt"] for s in SC.OBS_STATIONS}))
          .sort_values("alt"))
    bas, haut = r.iloc[0], r.iloc[-1]
    altitude = logic.iso0_observee(r)
    if altitude is not None:
        a = r[r["alt"] <= altitude].iloc[-1]
        b = r[r["alt"] > altitude].iloc[0]
        valeur = f"≈ {_metres(round(altitude, -1))} m"
        detail = (f"Estimée entre {a['station_nom']} ({degres(a['t'])} °C) et "
                  f"{b['station_nom']} ({degres(b['t'])} °C).")
    elif (r["t"] >= 0).all():
        valeur = f"Au-dessus de {_metres(haut['alt'])} m"
        detail = "Toutes les stations sont à 0 °C ou plus."
    elif (r["t"] < 0).all():
        valeur = f"Sous {_metres(bas['alt'])} m"
        detail = "Il gèle à toutes les stations."
    else:
        valeur, detail = "—", "Il fait plus froid en bas qu'en haut : pas d'estimation."
    grad = logic.gradient_thermique(r)
    inversion = logic.inversion_probable(grad)
    seuil = f"{logic.INVERSION_GRADIENT_MAX:.0f} °C"
    return {
        "heure": iso(bas["valid_time"]), "perime_le": _perime(bas["valid_time"]),
        "iso0": {"valeur": valeur, "detail": detail, "altitude": altitude},
        "gradient": {
            "valeur": f"{degres(grad).lstrip('+')} °C par 1 000 m", "inversion": inversion,
            "detail": (f"Inversion probable : moins de {seuil} par 1 000 m."
                       if inversion else f"Pas d'inversion d'ensemble ({seuil} ou plus).")
            + f" Mesure prise entre {bas['station_nom']} et {haut['station_nom']}."}}


def _utc(df):
    """Heures de Paris naïves → UTC. Au passage à l'heure d'hiver, le premier des
    deux relevés de 02:00 d'une station est celui de l'heure d'été."""
    ete = ~df.duplicated(["station_id", "valid_time"])
    return (df["valid_time"].dt.tz_localize(LOCAL_TZ, ambiguous=ete.to_numpy())
            .dt.tz_convert("UTC"))


def _historique(sig, obs):
    """Séries horaires alignées sur une grille SANS trou : une heure non relevée y
    vaut None, donc une interruption de la courbe."""
    f = obs_window(sig, SC.OBS_FENETRE_GRAPHE_H)
    f = f.assign(utc=_utc(f))
    heures = pd.date_range(f["utc"].min(), f["utc"].max(), freq="h")

    def series(col, decimales):
        table = (f.pivot(index="utc", columns="station_id", values=col)
                  .reindex(heures).astype(float).round(decimales) + 0.0)
        return {c: [nul(v) for v in table[c]] for c in table if table[c].notna().any()}
    neige = series("hneige", 0)
    debut = obs["valid_time"].min()
    return {"fenetre_h": SC.OBS_FENETRE_GRAPHE_H,
            "heures": [iso(h.tz_convert(LOCAL_TZ)) for h in heures],
            "t": series("t", 1), "neige": neige,
            "motif_neige": None if neige else
            f"Aucune hauteur de neige reçue sur les {SC.OBS_FENETRE_GRAPHE_H} dernières heures."
            if obs["hneige"].notna().any() else
            "Aucune hauteur de neige reçue de ces stations depuis le début du suivi, "
            f"le {debut.day} {date_fr(debut, '%B %Y')}."}


def _journees(sig, maintenant):
    """Tx/Tn des derniers jours révolus complets, une case par station."""
    d = logic.txtn_jours_complets(
        daily_txtn_obs(sig), now=maintenant.tz_convert(LOCAL_TZ).tz_localize(None))
    par = {(r.date, r.station_id): r for r in d.itertuples()}

    def case(r):
        if r is None or nul(r.tx) is None or nul(r.tn) is None:
            return None
        return {"tx": degres(r.tx), "tn": degres(r.tn)}
    return {"min_h": SC.OBS_JOUR_COMPLET_MIN_H, "lignes": [
        {"date": f"{j:%Y-%m-%d}", "jour": date_fr(j, "%a %d %b"),
         "cases": {s["id"]: case(par.get((j, s["id"]))) for s in SC.OBS_STATIONS}}
        for j in sorted(d["date"].unique())]}


def construire_observations(maintenant):
    """Page complète (dict sérialisable). Lève ExportRefuse si la base est vide ou
    si le magasin demandé a cédé la place à la copie git gelée."""
    sig = obs_signature()
    obs = load_obs(sig)
    if obs.empty:
        raise ExportRefuse("aucune observation lisible")
    origine = store.read_flux(SC.DB_OBS_PATH, columns=["valid_time"])
    origine = None if origine is None else origine.attrs["origine"]
    if store.store_active() and origine != store.ORIGINE_MAGASIN:
        raise ExportRefuse("observations du magasin illisibles")
    rangs = {s["id"]: i + 1 for i, s in enumerate(
        sorted(SC.OBS_STATIONS, key=lambda s: -s["alt"]))}
    return {**entete(SCHEMA, maintenant), "perimee_h": SC.OBS_PERIMEE_H,
            "origine": origine, "derniere": iso(obs["valid_time"].max()),
            "stations": [_station(s, rangs[s["id"]], obs) for s in SC.OBS_STATIONS],
            "signaux": _signaux(obs), "historique": _historique(sig, obs),
            "journees": _journees(sig, maintenant)}
