# -*- coding: utf-8 -*-
"""Sauvegarde du magasin de données. Ne modifie JAMAIS le magasin lui-même.

    python tools/sauvegarde_magasin.py                  # CI : vers le release de sauvegarde
    python tools/sauvegarde_magasin.py --local          # copie complète sur ce PC
    python tools/sauvegarde_magasin.py --local E:/copie

Release de sauvegarde (`C.STORE_BACKUP_TAG`) : un fichier `<date>__<partition>` par
partition modifiée, une version par jour au plus. Les versions de plus de
`C.STORE_BACKUP_DAYS` jours sont retirées, sauf la dernière de chaque partition :
un mois clos garde donc sa copie sans limite de durée.

Une partition disparue ou devenue bien plus petite met le job en échec, et ses
anciennes versions sont alors toutes conservées."""

import argparse
import datetime as dt
import json
import os
import re
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)

import config as C  # noqa: E402
import magasin_partitions as MP  # noqa: E402

_PARTITION = re.compile(r"^.+_\d{4}-\d{2}\.parquet$")
_COPIE = re.compile(r"^(?P<jour>\d{4}-\d{2}-\d{2})__(?P<nom>.+\.parquet)$")
RETRECISSEMENT = 0.5       # part de la taille précédente sous laquelle on alerte


def en_service(release):
    """{nom: Partition}. Pendant un remplacement, `N.ancien` tient lieu de `N`."""
    assets = release.lister()
    out = {n: a for n, a in assets.items() if _PARTITION.match(n)}
    for n, a in assets.items():
        if n.endswith(MP.ANCIEN):
            out.setdefault(n.removesuffix(MP.ANCIEN), a)
    return out


def telecharger_verifie(release, partition, dest):
    release.telecharger(partition, dest)
    if MP.empreinte(dest) != partition.empreinte:
        raise RuntimeError(f"{partition.nom} relu différent")


def versions(cible):
    """{nom de partition: [(jour, Partition), …]} du plus ancien au plus récent."""
    out = {}
    for nom, a in sorted(cible.lister().items()):
        m = _COPIE.match(nom)
        if m and a.complete:
            out.setdefault(m["nom"], []).append((m["jour"], a))
    return out


def sauvegarder(source, cible, jour, garde_jours, log=print):
    """Copie les partitions modifiées. Renvoie la liste des anomalies."""
    for nom, a in cible.lister().items():
        if not a.complete:
            cible.supprimer(a)     # reste d'un envoi coupé
    copies, anomalies, suspectes = versions(cible), [], set()
    parts = en_service(source)
    for nom in sorted(set(copies) - set(parts)):
        anomalies.append(f"{nom} : sauvegardée mais absente du magasin")
        suspectes.add(nom)
    envoyees = {}
    for nom, part in sorted(parts.items()):
        derniere = copies.get(nom, [("", None)])[-1]
        if derniere[1] and derniere[1].empreinte == part.empreinte:
            continue
        if derniere[1] and part.taille < RETRECISSEMENT * derniere[1].taille:
            anomalies.append(f"{nom} : {derniere[1].taille:,} → {part.taille:,} octets")
            suspectes.add(nom)
        if derniere[0] == jour:
            continue
        try:
            with tempfile.TemporaryDirectory() as tmp:
                chemin = os.path.join(tmp, "copie")
                telecharger_verifie(source, part, chemin)
                cible.envoyer(f"{jour}__{nom}", chemin)
            envoyees[nom] = part.empreinte
        except Exception as exc:  # noqa: BLE001 — les autres partitions continuent
            anomalies.append(f"{nom} : copie en échec ({exc})")
            suspectes.add(nom)
    copies = versions(cible)
    for nom, attendue in envoyees.items():
        if copies.get(nom, [("", None)])[-1][1] is None \
                or copies[nom][-1][1].empreinte != attendue:
            anomalies.append(f"{nom} : copie non confirmée")
            suspectes.add(nom)
        else:
            log(f"   💾 {nom} sauvegardée")
    limite = (dt.date.fromisoformat(jour) - dt.timedelta(days=garde_jours)).isoformat()
    for nom, liste in copies.items():
        if nom in suspectes:
            continue
        for date, a in liste[:-1]:
            if date < limite:
                cible.supprimer(a)
    log(f"✅ {len(envoyees)} partition(s) copiée(s), {len(parts)} en service")
    return anomalies


def creer_release(depot, tag):
    """Crée le release de sauvegarde s'il manque. Seule l'absence avérée le permet."""
    vue = subprocess.run(["gh", "release", "view", tag, "--repo", depot],
                         capture_output=True, text=True, encoding="utf-8", errors="replace")
    if vue.returncode == 0:
        return
    if "release not found" not in vue.stderr:
        raise RuntimeError(f"release {tag} injoignable : {vue.stderr.strip()[:200]}")
    subprocess.run(["gh", "release", "create", tag, "--repo", depot, "--latest=false",
                    "--title", "Données — sauvegarde quotidienne",
                    "--notes", "Copies datées des partitions du magasin. Ne pas supprimer."],
                   check=True, capture_output=True)


def copier_en_local(source, dossier):
    """Copie complète et vérifiée ; un fichier déjà identique n'est pas repris."""
    os.makedirs(dossier, exist_ok=True)

    def une(item):
        nom, part = item
        dest = os.path.join(dossier, nom)
        if not (os.path.exists(dest) and MP.empreinte(dest) == part.empreinte):
            telecharger_verifie(source, part, dest + ".part")
            os.replace(dest + ".part", dest)
        return part._asdict() | {"nom": nom}
    with ThreadPoolExecutor(6) as ex:
        faits = list(ex.map(une, sorted(en_service(source).items())))
    with open(os.path.join(dossier, "manifeste.json"), "w", encoding="utf-8") as f:
        json.dump(faits, f, indent=1)
    print(f"✅ {len(faits)} partitions copiées et vérifiées dans {dossier}")


def main():
    jour = dt.datetime.now(dt.timezone.utc).date().isoformat()
    p = argparse.ArgumentParser(description="Sauvegarde du magasin de données.")
    p.add_argument("--local", nargs="?", metavar="DOSSIER",
                   const=os.path.join(_ROOT, "data", "backups", f"magasin_{jour}"),
                   help="copie complète sur ce PC (défaut : data/backups/, hors git)")
    args = p.parse_args()
    source = MP.ReleaseGh(C.STORE_REPO, C.STORE_TAG)
    if args.local:
        copier_en_local(source, args.local)
        return
    creer_release(C.STORE_REPO, C.STORE_BACKUP_TAG)
    anomalies = sauvegarder(source, MP.ReleaseGh(C.STORE_REPO, C.STORE_BACKUP_TAG),
                            jour, C.STORE_BACKUP_DAYS)
    for a in anomalies:
        print(f"::error title=Sauvegarde du magasin::{a}")
    if anomalies:
        sys.exit(1)


if __name__ == "__main__":
    main()
