# -*- coding: utf-8 -*-
"""Remplacement sûr d'une partition du magasin (assets d'un release GitHub).

Conception : docs/DESIGN_remplacement_partitions.md.

DEUX EXEMPLAIRES IDENTIQUES : `magasin_partitions.py` (pipelines racine, qui
n'importent jamais core/) et `core/store/magasin_partitions.py` (neige). Un test
refuse tout écart : modifier l'un, recopier dans l'autre.

Invariant : à tout instant, une copie complète et vérifiée de la partition `N`
existe sur le release, sous l'un de ces noms :
  • N           partition en service ;
  • N.nouveau   version envoyée, en attente de vérification ;
  • N.ancien    version précédente, gardée jusqu'à la fin de la bascule.
`N.temoin` liste les mois connus du flux : il distingue un mois neuf d'une
partition perdue. Ces suffixes suivent « .parquet », donc aucun filtre de
partition ne les retient.

Un pipeline appelle `preparer` avant de lire l'existant, puis `remplacer`."""

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from typing import NamedTuple

import pandas as pd
import pyarrow.parquet as pq

NOUVEAU, ANCIEN, TEMOIN = ".nouveau", ".ancien", ".temoin"
_NOM = re.compile(r"^(?P<flux>.+)_(?P<mois>\d{4}-\d{2})\.parquet"
                  r"(?P<suffixe>\.nouveau|\.ancien|\.temoin)?$")
_TEMOINS_GARDES = 2        # mois dont le témoin est conservé
_ESSAIS = 3                # relectures et renommages
_PAUSE_S = 3
_DELAI_MAX_S = 300         # un `gh` figé ne doit pas consommer tout le job
_pause = time.sleep        # remplacé dans les tests


class MagasinIncoherent(RuntimeError):
    """État qu'aucune reprise automatique ne peut trancher sans risque."""


class Partition(NamedTuple):
    id: int
    nom: str
    taille: int
    empreinte: str         # « sha256:… » calculé par GitHub
    maj: str
    complete: bool         # False : reste d'un envoi coupé, jamais une copie


# --------------------------------------------------------------------------- #
#  Accès au release
# --------------------------------------------------------------------------- #
class ReleaseGh:
    """Opérations élémentaires via `gh`. Aucune ne remplace un asset existant.
    Toute consultation en échec lève : elle ne passe jamais pour une liste vide."""

    def __init__(self, depot, tag):
        self.depot, self.tag = depot, tag
        self._id = None

    def _gh(self, args, sortie=None):
        res = subprocess.run(["gh", *args], stdout=sortie or subprocess.PIPE,
                             stderr=subprocess.PIPE, timeout=_DELAI_MAX_S)
        if res.returncode != 0:
            motif = res.stderr.decode("utf-8", "replace").strip()[:300]
            raise RuntimeError(f"gh {args[0]} : {motif}")
        return res.stdout

    def _lire(self, args, sortie=None):
        """Lecture seule, donc rejouable sans risque."""
        for essai in range(1, _ESSAIS + 1):
            try:
                if sortie is None:
                    return self._gh(args)
                with open(sortie, "wb") as f:
                    return self._gh(args, f)
            except (RuntimeError, subprocess.TimeoutExpired):
                if essai == _ESSAIS:
                    raise
                _pause(_PAUSE_S)

    def lister(self):
        """{nom: Partition} de TOUS les assets du release."""
        base = f"repos/{self.depot}/releases"
        if self._id is None:
            self._id = json.loads(self._lire(["api", f"{base}/tags/{self.tag}"]))["id"]
        assets, page = {}, 1
        while True:
            lot = json.loads(self._lire(
                ["api", f"{base}/{self._id}/assets?per_page=100&page={page}"]))
            for a in lot:
                assets[a["name"]] = Partition(
                    a["id"], a["name"], a["size"], a.get("digest") or "",
                    a["updated_at"], a["state"] == "uploaded")
            if len(lot) < 100:
                return assets
            page += 1

    def envoyer(self, nom, chemin):
        """Sans --clobber : échoue si `nom` existe déjà."""
        with tempfile.TemporaryDirectory() as tmp:
            copie = os.path.join(tmp, nom)   # gh nomme l'asset d'après le fichier
            shutil.copyfile(chemin, copie)
            self._gh(["release", "upload", self.tag, copie, "--repo", self.depot])

    def telecharger(self, partition, dest):
        """Par IDENTIFIANT et empreinte contrôlée : l'adresse publique d'un nom sert
        encore l'ancien contenu quelques secondes après un remplacement."""
        for essai in range(1, _ESSAIS + 1):
            self._lire(["api", "-H", "Accept: application/octet-stream",
                        f"repos/{self.depot}/releases/assets/{partition.id}"], dest)
            if not partition.empreinte or empreinte(dest) == partition.empreinte:
                return
            if essai < _ESSAIS:
                _pause(_PAUSE_S)
        raise RuntimeError(f"{partition.nom} : contenu reçu différent de l'attendu")

    def renommer(self, partition, nom):
        self._gh(["api", "-X", "PATCH", "-f", f"name={nom}",
                  f"repos/{self.depot}/releases/assets/{partition.id}"])

    def supprimer(self, partition):
        self._gh(["api", "-X", "DELETE",
                  f"repos/{self.depot}/releases/assets/{partition.id}"])


# Versions lues par ce process, {(dépôt, tag, nom): id} : la bascule refuse
# d'écraser une partition qui n'est pas celle dont le lot est issu.
_LUES = {}
_FLUX_PREPARES = set()


def _cle(release, nom):
    return release.depot, release.tag, nom


# --------------------------------------------------------------------------- #
#  Vérifications
# --------------------------------------------------------------------------- #
def empreinte(chemin):
    h = hashlib.sha256()
    with open(chemin, "rb") as f:
        for bloc in iter(lambda: f.read(1 << 20), b""):
            h.update(bloc)
    return "sha256:" + h.hexdigest()


def _lisible(release, partition):
    """True si l'asset se télécharge à l'identique et se lit EN ENTIER. Une panne
    de réseau lève : elle ne prouve pas que la copie est mauvaise."""
    if not partition.complete:
        return False
    with tempfile.TemporaryDirectory() as tmp:
        dest = os.path.join(tmp, "copie.parquet")
        release.telecharger(partition, dest)
        if partition.empreinte and empreinte(dest) != partition.empreinte:
            return False
        try:
            with pq.ParquetFile(dest) as f:
                for _ in f.iter_batches():
                    pass
        except Exception:  # noqa: BLE001 — parquet tronqué ou corrompu
            return False
    return True


def cles_perdues(existant, fusion, col_temps):
    """Clés présentes dans `existant` et absentes de `fusion`. Une collecte ajoute
    ou remplace, elle ne retire jamais un run, une heure ou une station (la
    compaction des vintages garde au moins une ligne par échéance)."""
    if existant is None or existant.empty:
        return []
    cols = [col_temps] + [c for c in ("model", "station_id") if c in existant.columns]

    def cles(df):
        u = df[cols].drop_duplicates()
        return set(zip(pd.to_datetime(u[col_temps]), *(u[c].astype(str) for c in cols[1:])))
    return sorted(cles(existant) - cles(fusion))


def refuser_perte(existant, fusion, col_temps):
    perdues = cles_perdues(existant, fusion, col_temps)
    if perdues:
        raise MagasinIncoherent(
            f"{len(perdues)} clé(s) déjà stockée(s) absente(s) du nouveau lot, "
            f"dont {perdues[0]} : aucune écriture")


# --------------------------------------------------------------------------- #
#  Reprise d'une bascule interrompue
# --------------------------------------------------------------------------- #
def _renommer(release, partition, cible):
    """Renomme et constate le résultat : une réponse perdue ne dit pas si le
    renommage a eu lieu, seule la liste tranche."""
    for essai in range(1, _ESSAIS + 1):
        erreur = None
        try:
            release.renommer(partition, cible)
        except Exception as exc:  # noqa: BLE001 — tranché par la liste
            erreur = exc
        for _ in range(_ESSAIS):
            assets = release.lister()
            occupant = assets.get(cible)
            if occupant and occupant.id == partition.id:
                return assets
            if erreur:
                break
            _pause(_PAUSE_S)      # liste en retard sur un renommage accepté
        if occupant:
            raise MagasinIncoherent(f"{cible} occupé par un autre fichier")
        if essai < _ESSAIS:
            _pause(_PAUSE_S)
    raise RuntimeError(f"renommage vers {cible} impossible : {erreur}")


def reprendre(release, nom, assets, log=print):
    """Ramène `nom` à un seul fichier en service, d'après les seuls noms présents.
    Rejouable à tout moment. Ne supprime jamais une copie sans avoir relu avec
    succès celle qui la remplace. Renvoie la liste à jour."""
    for _ in range(8):
        n, nouveau, ancien = (assets.get(nom + s) for s in ("", NOUVEAU, ANCIEN))
        if n and not n.complete:
            raise MagasinIncoherent(f"{nom} incomplet sur le magasin")
        if not nouveau and not ancien:
            return assets
        log(f"   🔧 reprise d'une bascule interrompue : {nom}")
        if nouveau and (n or not nouveau.complete):
            release.supprimer(nouveau)       # jamais entré en service
        elif n:
            if not _lisible(release, n):
                raise MagasinIncoherent(f"{nom} illisible, {nom}{ANCIEN} conservé")
            release.supprimer(ancien)
        elif nouveau and _lisible(release, nouveau):
            assets = _renommer(release, nouveau, nom)
            continue
        elif ancien and _lisible(release, ancien):
            assets = _renommer(release, ancien, nom)
            continue
        else:
            raise MagasinIncoherent(f"aucune copie lisible de {nom}")
        assets = release.lister()
    raise MagasinIncoherent(f"reprise de {nom} sans fin")


# --------------------------------------------------------------------------- #
#  Témoin des mois connus
# --------------------------------------------------------------------------- #
def _du_flux(assets, flux, suffixe=None):
    """{mois: Partition} d'un flux, préfixe STRICTEMENT égal."""
    out = {}
    for nom, a in assets.items():
        m = _NOM.match(nom)
        if m and m["flux"] == flux and m["suffixe"] == suffixe:
            out[m["mois"]] = a
    return out


def _mois_attendus(release, assets, flux):
    """Mois attestés par le témoin le plus récent, ensemble vide sans témoin."""
    temoins = {k: a for k, a in _du_flux(assets, flux, TEMOIN).items() if a.complete}
    if not temoins:
        return set()
    with tempfile.TemporaryDirectory() as tmp:
        dest = os.path.join(tmp, "temoin.json")
        release.telecharger(temoins[max(temoins)], dest)
        with open(dest, encoding="utf-8") as f:
            return set(json.load(f)["mois"])


def _attester(release, assets, flux, mois):
    """Crée le témoin de `mois` s'il manque, puis retire les plus anciens."""
    temoins = _du_flux(assets, flux, TEMOIN)
    if mois in temoins and temoins[mois].complete:
        return
    if mois in temoins:
        release.supprimer(temoins[mois])
    connus = sorted(set(_du_flux(assets, flux)) | _mois_attendus(release, assets, flux) | {mois})
    nom = f"{flux}_{mois}.parquet{TEMOIN}"
    with tempfile.TemporaryDirectory() as tmp:
        chemin = os.path.join(tmp, "t")
        with open(chemin, "w", encoding="utf-8") as f:
            json.dump({"mois": connus}, f)
        attendu = empreinte(chemin)
        release.envoyer(nom, chemin)
    assets = release.lister()
    if nom not in assets or assets[nom].empreinte != attendu:
        raise RuntimeError(f"{nom} non confirmé")
    temoins = _du_flux(assets, flux, TEMOIN)
    for ancien in sorted(temoins)[:-_TEMOINS_GARDES]:
        release.supprimer(temoins[ancien])


# --------------------------------------------------------------------------- #
#  Points d'entrée
# --------------------------------------------------------------------------- #
def preparer(release, flux, log=print):
    """À appeler AVANT de lire l'existant : termine une bascule interrompue, refuse
    un magasin où une partition a disparu, renvoie {nom: Partition} en service."""
    for essai in range(1, _ESSAIS + 1):
        assets = release.lister()
        noms = {m.group(0).removesuffix(m["suffixe"]) for m in map(_NOM.match, assets)
                if m and m["flux"] == flux and m["suffixe"] in (NOUVEAU, ANCIEN)}
        for nom in sorted(noms):
            assets = reprendre(release, nom, assets, log)
        en_service = _du_flux(assets, flux)
        for a in en_service.values():
            if not a.complete:
                raise MagasinIncoherent(f"{a.nom} incomplet sur le magasin")
        absents = sorted(_mois_attendus(release, assets, flux) - set(en_service))
        if not absents:
            break
        if essai == _ESSAIS:
            raise MagasinIncoherent(
                f"partition(s) perdue(s) pour {flux} : {', '.join(absents)}. "
                "Restaurer depuis la sauvegarde (docs/COMMANDES.md), aucune écriture")
        _pause(_PAUSE_S)           # la liste peut avoir du retard
    _FLUX_PREPARES.add(_cle(release, flux))
    for cle in [c for c in _LUES if c[:2] == _cle(release, "")[:2]
                and _NOM.match(c[2])["flux"] == flux]:
        del _LUES[cle]
    for a in en_service.values():
        _LUES[_cle(release, a.nom)] = a.id
    return {a.nom: a for _, a in sorted(en_service.items())}


def remplacer(release, nom, chemin, verifier, log=print):
    """Met le fichier local `chemin` en service sous `nom`. `verifier(copie)` reçoit
    la version re-téléchargée et lève si elle diffère du lot attendu. Un échec
    lève ; le magasin garde alors une copie complète, que `preparer` remettra en
    ordre à la collecte suivante."""
    m = _NOM.match(nom)
    if not m or m["suffixe"]:
        raise ValueError(f"nom de partition invalide : {nom}")
    flux, mois = m["flux"], m["mois"]
    if _cle(release, flux) not in _FLUX_PREPARES:
        raise MagasinIncoherent(f"{flux} écrit sans avoir été lu dans le magasin")

    def controler(assets):
        actuel = assets.get(nom)
        if (actuel.id if actuel else None) != _LUES.get(_cle(release, nom)):
            raise MagasinIncoherent(f"{nom} modifié depuis sa lecture, écriture abandonnée")
        return actuel

    assets = release.lister()
    controler(assets)
    if nom + NOUVEAU in assets or nom + ANCIEN in assets:
        raise MagasinIncoherent(f"bascule de {nom} déjà en cours")

    attendue = empreinte(chemin)
    release.envoyer(nom + NOUVEAU, chemin)
    nouveau = None
    for essai in range(1, _ESSAIS + 1):
        nouveau = release.lister().get(nom + NOUVEAU)
        if nouveau and nouveau.complete:
            break
        _pause(_PAUSE_S)
    if not nouveau or not nouveau.complete or nouveau.empreinte != attendue:
        raise RuntimeError(f"{nom}{NOUVEAU} non confirmé par GitHub")
    with tempfile.TemporaryDirectory() as tmp:
        copie = os.path.join(tmp, "copie.parquet")
        release.telecharger(nouveau, copie)
        if empreinte(copie) != attendue:
            raise RuntimeError(f"{nom}{NOUVEAU} relu différent")
        verifier(copie)

    actuel = controler(release.lister())
    if actuel:
        _renommer(release, actuel, nom + ANCIEN)
    assets = _renommer(release, nouveau, nom)
    if assets[nom].empreinte != attendue:
        raise MagasinIncoherent(f"{nom} inattendu après bascule")
    _LUES[_cle(release, nom)] = nouveau.id
    # Le lot est en service : la suite n'est que du rangement, rejoué au besoin.
    try:
        if actuel:
            release.supprimer(assets[nom + ANCIEN])
        _attester(release, assets, flux, mois)
    except Exception as exc:  # noqa: BLE001
        log(f"   ⚠️  rangement de {nom} remis à la prochaine collecte : {exc}")
