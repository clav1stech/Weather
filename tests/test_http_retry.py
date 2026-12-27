# -*- coding: utf-8 -*-
"""Relances HTTP des collectes : erreurs transitoires seulement, bornées, et
sans fuite de clé dans les journaux. Aucun réseau, aucune attente réelle."""

import datetime as dt
import inspect
import os
import sys
from email.utils import format_datetime

import pytest
import requests

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)

import config as C  # noqa: E402
import fetch_montsouris_vintages as VINT  # noqa: E402
import fetch_observations as OBS  # noqa: E402
import fetch_observations_6m as OBS6  # noqa: E402
import Forecast as F  # noqa: E402
import forecast_t2m_hd as T2M  # noqa: E402
from core.pipeline import observations as CORE_OBS  # noqa: E402
from core.services import http_retry as HR  # noqa: E402
from core.services import openmeteo as OM  # noqa: E402

CLE = "cle-ultra-secrete"
INLINE = [F, T2M, VINT, OBS]
CLIENTS = [(m, "_get_with_retry") for m in INLINE] + [(HR, "get_with_retry")]
IDS = [m.__name__ for m, _ in CLIENTS]


def _rep(code=200, corps=b"[]", **entetes):
    r = requests.Response()
    r.status_code, r._content = code, corps
    r.url = "https://exemple.test/x"
    r.headers.update({k.replace("_", "-"): v for k, v in entetes.items()})
    return r


class Horloge:
    """Horloge factice : sleep avance le temps sans attendre."""

    def __init__(self, monkeypatch):
        self.t, self.pauses = 0.0, []
        monkeypatch.setattr("time.monotonic", lambda: self.t)
        monkeypatch.setattr("time.sleep", self._sleep)

    def _sleep(self, s):
        self.pauses.append(s)
        self.t += s


@pytest.fixture
def reseau(monkeypatch):
    """Joue une liste de réponses/exceptions ; la dernière se répète."""
    horloge = Horloge(monkeypatch)
    appels = []

    def installer(*sorties, duree=0.0):
        def faux_get(url, **kw):
            appels.append(kw)
            horloge.t += duree
            sortie = sorties[min(len(appels), len(sorties)) - 1]
            if isinstance(sortie, Exception):
                raise sortie
            return sortie
        monkeypatch.setattr(requests, "get", faux_get)
        return appels, horloge
    return installer


@pytest.mark.parametrize("mod,nom", CLIENTS, ids=IDS)
@pytest.mark.parametrize("panne", [
    _rep(429), _rep(502), _rep(503), _rep(504),
    requests.exceptions.ReadTimeout("lent"), requests.exceptions.ConnectionError("coupé"),
], ids=["429", "502", "503", "504", "timeout", "connexion"])
def test_erreur_transitoire_relancee(mod, nom, panne, reseau):
    appels, horloge = reseau(panne, panne, _rep(200))
    assert getattr(mod, nom)("u", timeout=1).status_code == 200
    assert len(appels) == 3 and horloge.pauses == [5, 15]


@pytest.mark.parametrize("mod,nom", CLIENTS, ids=IDS)
@pytest.mark.parametrize("code", [400, 401, 403, 404, 500])
def test_erreur_definitive_jamais_relancee(mod, nom, code, reseau):
    appels, horloge = reseau(_rep(code))
    assert getattr(mod, nom)("u").status_code == code
    assert len(appels) == 1 and horloge.pauses == []


@pytest.mark.parametrize("mod,nom", CLIENTS, ids=IDS)
def test_epuisement_rend_l_erreur_d_origine(mod, nom, reseau):
    appels, horloge = reseau(_rep(503))
    assert getattr(mod, nom)("u").status_code == 503
    assert len(appels) == 4 and horloge.pauses == [5, 15, 45]


@pytest.mark.parametrize("mod,nom", CLIENTS, ids=IDS)
def test_exception_relevee_apres_epuisement(mod, nom, reseau):
    reseau(requests.exceptions.ConnectionError("coupé"))
    with pytest.raises(requests.exceptions.ConnectionError):
        getattr(mod, nom)("u")


@pytest.mark.parametrize("mod,nom", CLIENTS, ids=IDS)
def test_retry_after_respecte(mod, nom, reseau):
    _, horloge = reseau(_rep(429, Retry_After="30"), _rep(200))
    getattr(mod, nom)("u")
    assert horloge.pauses == [30]


@pytest.mark.parametrize("mod,nom", CLIENTS, ids=IDS)
def test_retry_after_trop_long_abandonne(mod, nom, reseau):
    appels, horloge = reseau(_rep(429, Retry_After="3600"))
    assert getattr(mod, nom)("u").status_code == 429
    assert len(appels) == 1 and horloge.pauses == []


@pytest.mark.parametrize("mod,nom", CLIENTS, ids=IDS)
def test_retry_after_en_date_http(mod, nom):
    lire = getattr(mod, "_retry_after_s", None) or mod.retry_after_s
    dans_40s = dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=40)
    assert 30 < lire(_rep(429, Retry_After=format_datetime(dans_40s))) <= 40
    assert lire(_rep(429, Retry_After="n'importe quoi")) == 0
    assert lire(_rep(429)) == 0


@pytest.mark.parametrize("mod,nom", CLIENTS, ids=IDS)
def test_budget_total_borne_les_timeouts(mod, nom, reseau):
    """Connexion puis lecture au délai max (120 s) : très en dessous des 30 min."""
    _, horloge = reseau(requests.exceptions.ReadTimeout("lent"), duree=120)
    with pytest.raises(requests.exceptions.ReadTimeout):
        getattr(mod, nom)("u")
    assert horloge.t <= 6 * 60


def test_6min_pire_cas_sous_un_demi_delai_du_job(reseau):
    """Budget de relances commun : quatre stations muettes ne le multiplient pas."""
    _, horloge = reseau(requests.exceptions.ReadTimeout("lent"), duree=120)
    with pytest.raises(SystemExit):
        OBS6.fetch_paquet_6m(CLE)
    assert horloge.t <= 15 * 60


def test_copies_inline_identiques():
    for fonction in ("_get_with_retry", "_retry_after_s"):
        assert len({inspect.getsource(getattr(m, fonction)) for m in INLINE}) == 1


def test_reglages_racine_et_core_alignes():
    assert (C.HTTP_RETRY_STATUS, C.HTTP_RETRY_WAITS_S, C.HTTP_RETRY_AFTER_MAX_S,
            C.HTTP_RETRY_BUDGET_S) == (HR.RETRY_STATUS, HR.WAITS_S,
                                       HR.RETRY_AFTER_MAX_S, HR.BUDGET_S)


COLLECTES = [
    ("api", lambda: F.fetch_payload()),
    ("t2m", lambda: T2M.fetch_payload()),
    ("vintages", lambda: VINT.fetch_payload(past_days=1)),
    ("obs", lambda: OBS.fetch_paquet(CLE)),
    ("obs6m", lambda: OBS6.fetch_paquet_6m(CLE)),
    ("neige", lambda: OM.fetch_json("u", {}, 1)),
    ("snow-obs", lambda: CORE_OBS.fetch_paquet("u", CLE, "74", 1)),
]


@pytest.mark.parametrize("appel", [a for _, a in COLLECTES], ids=[n for n, _ in COLLECTES])
@pytest.mark.parametrize("panne", [_rep(503), _rep(401),
                                   requests.exceptions.ConnectionError(f"apikey={CLE}")],
                         ids=["503", "401", "connexion"])
def test_echec_explicite_et_sans_cle(appel, panne, reseau, capsys, request):
    reseau(panne)
    with pytest.raises(SystemExit) as sortie:
        appel()
    assert str(sortie.value).startswith("❌")
    if "obs" in request.node.callspec.id:  # seuls ces flux portent une clé
        assert CLE not in str(sortie.value) + capsys.readouterr().out


@pytest.mark.parametrize("appel", [a for _, a in COLLECTES], ids=[n for n, _ in COLLECTES])
def test_chaque_collecte_passe_par_les_relances(appel, reseau):
    _, horloge = reseau(_rep(502), _rep(200, b'[{"ok": 1}]'))
    assert appel()
    assert horloge.pauses == [5]
