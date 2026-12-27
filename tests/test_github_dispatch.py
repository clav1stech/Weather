# -*- coding: utf-8 -*-
"""Déclenchement de workflow : codes de retour de GitHub. Aucun réseau."""

import os
import sys

import pytest
import requests

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)

from core.services import github_dispatch as GD  # noqa: E402


def _declencher(monkeypatch, code):
    reponse = requests.Response()
    reponse.status_code = code
    monkeypatch.setattr(GD.requests, "post", lambda *a, **k: reponse)
    return GD.trigger_workflow("o", "r", "w.yml", "jeton-secret", "obs6m")


def test_code_204_accepte(monkeypatch):
    assert _declencher(monkeypatch, 204) == (True, "Collecte lancée.")


def test_code_200_accepte(monkeypatch):
    assert _declencher(monkeypatch, 200) == (True, "Collecte lancée.")


@pytest.mark.parametrize("code", [401, 403, 404, 422, 500])
def test_autres_codes_refuses_sans_jeton(monkeypatch, code):
    ok, message = _declencher(monkeypatch, code)
    assert ok is False and "jeton-secret" not in message
