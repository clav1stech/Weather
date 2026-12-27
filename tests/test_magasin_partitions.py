# -*- coding: utf-8 -*-
"""Remplacement sûr des partitions : coupure à CHAQUE opération, y compris pendant
la reprise. Release simulé en mémoire, aucun réseau."""

import io
import json
import os
import sys

import pandas as pd
import pytest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [_ROOT, os.path.join(_ROOT, "tests")]

import magasin_partitions as MP  # noqa: E402
from faux_release import Coupure, FauxRelease  # noqa: E402

N = "flux_2026-12.parquet"
MUET = lambda *_: None  # noqa: E731
MODES = ("avant", "après", "refus", "perdue", "débris")


@pytest.fixture(autouse=True)
def _isole(monkeypatch):
    monkeypatch.setattr(MP, "_pause", lambda s: None)
    nouveau_process()


def nouveau_process():
    MP._LUES.clear()
    MP._FLUX_PREPARES.clear()


def df(vals):
    return pd.DataFrame({"t": pd.date_range("2026-12-01", periods=len(vals), freq="h"),
                         "v": [float(v) for v in vals]})


def octets(d):
    b = io.BytesIO()
    d.to_parquet(b, index=False)
    return b.getvalue()


def lire(rel, nom):
    return list(pd.read_parquet(io.BytesIO(rel.assets[nom][1]))["v"])


def collecte(rel, tmp_path, ajout, nom=N):
    """Lecture de l'existant, ajout d'une valeur, remplacement — comme un pipeline."""
    parts = MP.preparer(rel, "flux", MUET)
    base = lire(rel, nom) if nom in parts else []
    lot = df(base + [ajout])
    chemin = str(tmp_path / "lot.parquet")
    lot.to_parquet(chemin, index=False)

    def verifier(copie):
        assert pd.read_parquet(copie).equals(lot)
    MP.remplacer(rel, nom, chemin, verifier, MUET)
    return base + [ajout]


def magasin(vals=(1, 2), temoin=True):
    rel = FauxRelease()
    rel.poser(N, octets(df(vals)))
    if temoin:
        rel.poser(N + MP.TEMOIN, json.dumps({"mois": ["2026-12"]}).encode())
    return rel


def copies_completes(rel):
    return [lire(rel, n) for n, (_, _, complet) in rel.assets.items()
            if n.startswith(N) and not n.endswith(MP.TEMOIN) and complet]


def test_cas_nominal(tmp_path):
    rel = magasin()
    collecte(rel, tmp_path, 3)
    assert lire(rel, N) == [1, 2, 3]
    assert set(rel.assets) == {N, N + MP.TEMOIN}
    assert rel.journal == [f"envoyer {N}.nouveau", f"renommer vers {N}.ancien",
                           f"renommer vers {N}", f"supprimer {N}.ancien"]


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("temoin", [True, False])
def test_coupure_a_chaque_operation(tmp_path, mode, temoin):
    """Après toute coupure : une copie complète existe, puis la collecte suivante
    retrouve toutes les lignes et range le magasin."""
    for k in range(1, 50):
        nouveau_process()
        rel = magasin(temoin=temoin)
        rel.incident = (k, mode)
        try:
            collecte(rel, tmp_path, 3)
        except (Coupure, Exception):  # noqa: BLE001
            pass
        if rel.n < k:
            break
        assert any(c[:2] == [1, 2] for c in copies_completes(rel)), (k, rel.journal)
        rel.incident = None
        nouveau_process()
        final = collecte(rel, tmp_path, 4)
        assert final in ([1, 2, 4], [1, 2, 3, 4]), (k, final)
        assert lire(rel, N) == final
        assert set(rel.assets) == {N, N + MP.TEMOIN}, (k, rel.journal)
    assert k > 4


@pytest.mark.parametrize("mode1", ("avant", "après", "débris"))
@pytest.mark.parametrize("mode2", MODES)
def test_coupure_pendant_la_reprise(tmp_path, mode1, mode2):
    for k1 in range(1, 5):          # les 4 opérations d'un remplacement
        for k2 in range(1, 12):
            nouveau_process()
            rel = magasin()
            for k, mode, ajout in ((k1, mode1, 3), (k2, mode2, 4)):
                rel.n, rel.incident = 0, (k, mode)
                nouveau_process()
                try:
                    collecte(rel, tmp_path, ajout)
                except (Coupure, Exception):  # noqa: BLE001
                    pass
                assert any(c[:2] == [1, 2] for c in copies_completes(rel)), (k1, k2)
            if rel.n < k2:
                break               # plus aucune opération à interrompre
            rel.incident = None
            nouveau_process()
            assert collecte(rel, tmp_path, 5)[:2] == [1, 2]
            assert set(rel.assets) == {N, N + MP.TEMOIN}, (k1, k2)


@pytest.mark.parametrize("mode", MODES)
def test_coupure_a_la_premiere_partition_du_mois(tmp_path, mode):
    janvier = "flux_2027-01.parquet"
    for k in range(1, 8):
        nouveau_process()
        rel = magasin()
        rel.incident = (k, mode)
        try:
            collecte(rel, tmp_path, 7, janvier)
        except (Coupure, Exception):  # noqa: BLE001
            pass
        rel.incident = None
        nouveau_process()
        assert collecte(rel, tmp_path, 8, janvier)[-1] == 8
        assert lire(rel, N) == [1, 2]
        assert json.loads(rel.assets[janvier + MP.TEMOIN][1])["mois"] == ["2026-12", "2027-01"]


# --------------------------------------------------------------- refus d'écrire
def test_partition_perdue_arrete_la_collecte(tmp_path):
    rel = magasin()
    del rel.assets[N]
    with pytest.raises(MP.MagasinIncoherent, match="perdue"):
        collecte(rel, tmp_path, 3)
    assert set(rel.assets) == {N + MP.TEMOIN} and rel.n == 0


def test_mois_clos_perdu_detecte_par_le_temoin_courant(tmp_path):
    rel = magasin()
    collecte(rel, tmp_path, 7, "flux_2027-01.parquet")
    del rel.assets[N], rel.assets[N + MP.TEMOIN]
    nouveau_process()
    with pytest.raises(MP.MagasinIncoherent, match="2026-12"):
        MP.preparer(rel, "flux", MUET)


def test_mois_sans_donnees_n_est_pas_une_perte(tmp_path):
    """Un flux peut rester muet tout un mois (PE-ARPEGE bloqué par quota)."""
    rel = magasin()
    collecte(rel, tmp_path, 7, "flux_2027-02.parquet")
    nouveau_process()
    assert len(MP.preparer(rel, "flux", MUET)) == 2


def test_temoins_anciens_retires(tmp_path):
    rel = magasin()
    for m in ("2027-01", "2027-02", "2027-03"):
        collecte(rel, tmp_path, 7, f"flux_{m}.parquet")
    temoins = sorted(n for n in rel.assets if n.endswith(MP.TEMOIN))
    assert temoins == ["flux_2027-02.parquet.temoin", "flux_2027-03.parquet.temoin"]
    assert len(json.loads(rel.assets[temoins[-1]][1])["mois"]) == 4


def test_partition_modifiee_entre_lecture_et_ecriture(tmp_path):
    rel = magasin()
    MP.preparer(rel, "flux", MUET)
    rel.assets.pop(N)
    rel.poser(N, octets(df([1, 2, 9])))
    chemin = str(tmp_path / "x")
    df([1, 2, 3]).to_parquet(chemin, index=False)
    with pytest.raises(MP.MagasinIncoherent, match="modifié"):
        MP.remplacer(rel, N, chemin, MUET, MUET)
    assert lire(rel, N) == [1, 2, 9] and rel.n == 0


def test_ecriture_refusee_sans_lecture_du_magasin(tmp_path):
    rel = magasin()
    chemin = str(tmp_path / "x")
    df([3]).to_parquet(chemin, index=False)
    with pytest.raises(MP.MagasinIncoherent, match="sans avoir été lu"):
        MP.remplacer(rel, N, chemin, MUET, MUET)
    assert lire(rel, N) == [1, 2]


def test_lot_divergent_jamais_mis_en_service(tmp_path):
    rel = magasin()
    MP.preparer(rel, "flux", MUET)
    chemin = str(tmp_path / "x")
    df([1, 2, 3]).to_parquet(chemin, index=False)

    def divergent(copie):
        raise RuntimeError("divergente")
    with pytest.raises(RuntimeError, match="divergente"):
        MP.remplacer(rel, N, chemin, divergent, MUET)
    assert lire(rel, N) == [1, 2]


def test_aucune_copie_supprimee_si_la_remplacante_est_illisible():
    rel = FauxRelease()
    rel.poser(N, b"pas un parquet")
    rel.poser(N + MP.ANCIEN, octets(df([1, 2])))
    with pytest.raises(MP.MagasinIncoherent, match="illisible"):
        MP.preparer(rel, "flux", MUET)
    assert rel.n == 0


def test_nouveau_illisible_l_ancien_reprend_le_service():
    rel = FauxRelease()
    rel.poser(N + MP.NOUVEAU, b"pas un parquet")
    rel.poser(N + MP.ANCIEN, octets(df([1, 2])))
    MP.preparer(rel, "flux", MUET)
    assert set(rel.assets) == {N} and lire(rel, N) == [1, 2]


def test_liste_en_erreur_jamais_prise_pour_une_liste_vide(monkeypatch):
    rel = MP.ReleaseGh("o/r", "t")

    def panne(args, sortie=None):
        raise RuntimeError("gh api : proxyconnect")
    monkeypatch.setattr(rel, "_gh", panne)
    with pytest.raises(RuntimeError, match="proxyconnect"):
        MP.preparer(rel, "flux", MUET)


def test_prefixe_strictement_egal(tmp_path):
    rel = magasin()
    rel.poser("flux_hd_2026-12.parquet", octets(df([9])))
    rel.poser("flux_hd_2026-12.parquet.nouveau", b"debris", False)
    assert list(MP.preparer(rel, "flux", MUET)) == [N]
    assert "flux_hd_2026-12.parquet.nouveau" in rel.assets


def test_cles_perdues():
    a = pd.DataFrame({"r": pd.to_datetime(["2026-12-01", "2026-12-02"]),
                      "model": ["A", "B"], "v": [1.0, 2.0]})
    assert MP.cles_perdues(a, a.iloc[::-1].assign(v=0.0), "r") == []
    assert MP.cles_perdues(a.iloc[:0], a, "r") == []
    assert MP.cles_perdues(a, a.astype({"model": "category"}), "r") == []
    with pytest.raises(MP.MagasinIncoherent):
        MP.refuser_perte(a, a.iloc[:1], "r")


def test_les_deux_exemplaires_sont_identiques():
    lus = [open(os.path.join(_ROOT, *p), encoding="utf-8").read() for p in
           (("magasin_partitions.py",), ("core", "store", "magasin_partitions.py"))]
    assert lus[0] == lus[1]


def test_suffixes_ignores_des_filtres_de_partition():
    from core.store import parse_partition_name
    for s in (MP.NOUVEAU, MP.ANCIEN, MP.TEMOIN):
        assert parse_partition_name(N + s) is None
        assert not (N + s).endswith(".parquet")
