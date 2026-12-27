# -*- coding: utf-8 -*-
"""Lecture SEULE des assets d'un GitHub Release via l'API REST + HTTPS — backend
du DASHBOARD (core/store/base.py), sans dépendre de la CLI `gh`.

Raison d'être : Streamlit Cloud n'a pas `gh` installé. Sur un dépôt PUBLIC, les
assets d'un release sont listables (API REST) et téléchargeables (URL directe)
SANS authentification. L'ÉCRITURE reste au pipeline via `gh`
(core/store/github.py) — ce store lève sur upload/delete.

Un token (GITHUB_TOKEN/GH_TOKEN) est utilisé s'il est présent (relève la limite
de débit de l'API à 5000/h au lieu de 60/h), mais n'est jamais requis."""

import hashlib
import os
import time

import requests
from requests import HTTPError

from core.store.base import Asset
from core.store.magasin_partitions import ANCIEN

_API = "https://api.github.com"

# Cache PROCESSUS de la métadonnée du release, clé (repo, tag), avec TTL court.
# Tous les flux d'un même rerun (flux principal + annexes, chacun instancie son
# propre store) partagent ainsi UN SEUL appel API `releases/tags` — sans quoi la
# limite anonyme de 60 req/h serait vite atteinte (≈5 flux × pages). Les
# téléchargements d'assets, eux, ne comptent pas dans ce quota. TTL court : un
# changement de release est détecté au pas du rerun + TTL (données au rythme ≥
# horaire, aucune urgence à la seconde).
_REL_CACHE = {}          # (repo, tag) -> (t_monotonic, json_or_None)
_REL_TTL = 30.0


def reset_release_cache():
    """Vide la mémoïsation du release — à appeler quand l'utilisateur demande
    explicitement des données fraîches (bouton « Rafraîchir »), le TTL étant
    calibré pour le rythme automatique et non pour une demande manuelle."""
    _REL_CACHE.clear()


class _Perime(RuntimeError):
    """Contenu reçu différent de celui qu'annonce la liste."""


class GitHubReleaseHttpStore:
    """`repo` = « owner/nom », `tag` = release porteur des assets."""

    def __init__(self, repo, tag="data-store", token=None, timeout=30):
        self.repo = repo
        self.tag = tag
        self.token = token or os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
        self.timeout = timeout

    def _headers(self):
        h = {"Accept": "application/vnd.github+json"}
        if self.token:
            h["Authorization"] = f"Bearer {self.token}"
        return h

    def _release(self, frais=False):
        """JSON du release (métadonnées + assets), ou None si absent (404 →
        magasin pas encore amorcé). Mémoïsé au niveau PROCESSUS avec TTL : tous
        les flux d'un rerun ne déclenchent qu'un appel API, préservant le quota
        anonyme.

        `frais` : adresse unique, GitHub servant sinon à un lecteur anonyme une
        réponse vieille de 60 s au plus."""
        key = (self.repo, self.tag)
        hit = _REL_CACHE.get(key)
        if not frais and hit is not None and time.monotonic() - hit[0] < _REL_TTL:
            return hit[1]
        url = f"{_API}/repos/{self.repo}/releases/tags/{self.tag}" \
            + (f"?frais={time.time_ns()}" if frais else "")
        r = requests.get(url, headers=self._headers(), timeout=self.timeout)
        data = None if r.status_code == 404 else (r.raise_for_status() or r.json())
        _REL_CACHE[key] = (time.monotonic(), data)
        return data

    def _assets(self, frais=False) -> dict:
        """{nom servi: asset}. Pendant un remplacement, une partition absente est
        servie par sa version précédente (`N.ancien`), complète et vérifiée —
        sinon le dashboard se replierait sur le parquet gelé de git."""
        bruts = {a.get("name", ""): a for a in (self._release(frais) or {}).get("assets", [])}
        servis = dict(bruts)
        for name, a in bruts.items():
            if name.endswith(ANCIEN):
                servis.setdefault(name.removesuffix(ANCIEN), a)
        return servis

    def list(self, prefix: str = "") -> list[Asset]:
        # updated_at = jeton de changement (etag) ; size en octets. L'id s'y
        # ajoute pour N.ancien : jamais la même clé de cache que N.
        return sorted(
            (Asset(name, int(a.get("size", 0)), str(a.get("updated_at", ""))
                   + ("" if a.get("name") == name else f"-{a.get('id')}"))
             for name, a in self._assets().items() if name.startswith(prefix)),
            key=lambda x: x.name)

    def download(self, name: str, dest: str) -> None:
        try:
            self._download(name, dest)
        except (HTTPError, FileNotFoundError, _Perime) as e:
            # Nom absent, 404 ou contenu inattendu : liste périmée par un remplacement.
            if isinstance(e, HTTPError) and (
                    e.response is None or e.response.status_code != 404):
                raise
            self._download(name, dest, frais=True)

    def _download(self, name: str, dest: str, frais: bool = False) -> None:
        """Adresse publique d'abord (hors quota d'API). Elle peut servir quelques
        secondes l'ANCIEN contenu après un remplacement : l'empreinte est contrôlée,
        et tout écart fait relire par identifiant. Sans ce contrôle, le vieux
        contenu resterait en cache sous l'etag de la nouvelle version."""
        a = self._assets(frais).get(name)
        if not a or not a.get("browser_download_url"):
            raise FileNotFoundError(
                f"Asset introuvable sur le release {self.tag} : {name}")
        os.makedirs(os.path.dirname(os.path.abspath(dest)), exist_ok=True)
        tmp = dest + ".part"
        try:
            if self._recevoir(a["browser_download_url"], self._headers(), tmp, a):
                os.replace(tmp, dest)  # atomique, jamais de fichier partiel
                return
        except HTTPError:
            if not a.get("url"):
                raise
        if a.get("url") and self._recevoir(
                a["url"], self._headers() | {"Accept": "application/octet-stream"}, tmp, a):
            os.replace(tmp, dest)
            return
        raise _Perime(f"{name} : contenu reçu différent de l'attendu")

    def _recevoir(self, url, headers, tmp, a) -> bool:
        """Télécharge vers `tmp` ; True si le contenu est celui annoncé."""
        h = hashlib.sha256()
        with requests.get(url, headers=headers, stream=True, timeout=self.timeout) as r:
            r.raise_for_status()
            with open(tmp, "wb") as f:
                for chunk in r.iter_content(chunk_size=1 << 20):
                    f.write(chunk)
                    h.update(chunk)
        return a.get("digest") in (None, "", "sha256:" + h.hexdigest())

    def upload(self, name: str, src: str, overwrite: bool = False) -> None:
        raise NotImplementedError(
            "GitHubReleaseHttpStore est en lecture seule (écriture via gh, "
            "core/store/github.py, côté pipeline).")

    def delete(self, name: str) -> None:
        raise NotImplementedError("GitHubReleaseHttpStore est en lecture seule.")
