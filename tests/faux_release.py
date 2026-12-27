# -*- coding: utf-8 -*-
"""Faux release GitHub en mémoire, avec coupure programmable. Aucun réseau."""

import hashlib

from magasin_partitions import Partition


class Coupure(BaseException):
    """Process tué : aucun `except Exception` ne doit la rattraper."""


class FauxRelease:
    """`incident=(n, mode)` frappe la n-ième opération d'écriture :
      • « avant »  process tué, rien n'a eu lieu ;
      • « après »  process tué, l'opération a abouti ;
      • « refus »  erreur renvoyée, rien n'a eu lieu ;
      • « perdue » erreur renvoyée, l'opération a pourtant abouti ;
      • « débris » process tué pendant un envoi, fichier incomplet."""

    depot, tag = "o/r", "essai"

    def __init__(self):
        self.assets, self.prochain, self.n, self.incident = {}, 1, 0, None
        self.journal = []

    def _ecrire(self, nom_op, effet, debris=None):
        self.n += 1
        self.journal.append(nom_op)
        mode = self.incident[1] if self.incident and self.incident[0] == self.n else None
        if mode == "avant":
            raise Coupure
        if mode == "refus":
            raise RuntimeError("HTTP 502")
        if mode == "débris":
            (debris or effet)()
            raise Coupure
        effet()
        if mode == "après":
            raise Coupure
        if mode == "perdue":
            raise RuntimeError("connexion coupée")

    def poser(self, nom, octets, complete=True):
        assert nom not in self.assets, f"{nom} existe déjà"
        self.assets[nom] = (self.prochain, octets, complete)
        self.prochain += 1

    # ------------------------------------------------ interface de ReleaseGh
    def lister(self):
        return {n: Partition(i, n, len(o), "sha256:" + hashlib.sha256(o).hexdigest(),
                             f"maj{i}", c) for n, (i, o, c) in self.assets.items()}

    def _nom(self, partition):
        return next(n for n, a in self.assets.items() if a[0] == partition.id)

    def envoyer(self, nom, chemin):
        if nom in self.assets:
            raise RuntimeError("HTTP 422 already_exists")
        octets = open(chemin, "rb").read()
        self._ecrire(f"envoyer {nom}", lambda: self.poser(nom, octets),
                     lambda: self.poser(nom, octets[: len(octets) // 2], False))

    def telecharger(self, partition, dest):
        with open(dest, "wb") as f:
            f.write(self.assets[self._nom(partition)][1])

    def renommer(self, partition, nom):
        def effet():
            if nom in self.assets:
                raise RuntimeError("HTTP 422 already_exists")
            self.assets[nom] = self.assets.pop(self._nom(partition))
        self._ecrire(f"renommer vers {nom}", effet)

    def supprimer(self, partition):
        self._ecrire(f"supprimer {self._nom(partition)}",
                     lambda: self.assets.pop(self._nom(partition)))
