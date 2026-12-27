# -*- coding: utf-8 -*-
"""GET HTTP relancé sur erreur transitoire — config-agnostique.

Relance : 429, 502, 503, 504, timeouts et coupures de connexion. Jamais 400,
401 ni 403, qu'un nouvel essai ne corrige pas. Les pipelines racine portent
leur propre copie inline (ils n'importent jamais core/)."""

import datetime as dt
import time
from email.utils import parsedate_to_datetime

import requests

RETRY_STATUS = frozenset({429, 502, 503, 504})
WAITS_S = (5, 15, 45)      # la somme couvre un quota Open-Meteo à la minute
RETRY_AFTER_MAX_S = 60     # au-delà, échec immédiat : le poll suivant reprendra
BUDGET_S = 180             # deux appels doivent tenir dans les 15 min d'un flux neige


def retry_after_s(resp):
    """Délai demandé par le serveur (secondes ou date HTTP), 0 si absent."""
    raw = resp.headers.get("Retry-After", "").strip()
    if raw.isdigit():
        return float(raw)
    try:
        target = parsedate_to_datetime(raw)
        return max((target - dt.datetime.now(dt.timezone.utc)).total_seconds(), 0.0)
    except (TypeError, ValueError, IndexError):
        return 0.0


def get_with_retry(url, *, waits_s=WAITS_S, retry_after_max_s=RETRY_AFTER_MAX_S,
                   budget_s=BUDGET_S, log=print, **kwargs):
    """`requests.get` avec relances bornées. Après épuisement, la dernière
    réponse ou exception est rendue telle quelle : l'appelant garde ses messages."""
    start = time.monotonic()
    for wait in (*waits_s, None):
        resp = error = None
        try:
            resp = requests.get(url, **kwargs)
            if resp.status_code not in RETRY_STATUS:
                return resp
            reason = f"HTTP {resp.status_code}"
        except (requests.exceptions.Timeout, requests.exceptions.ConnectionError,
                requests.exceptions.ChunkedEncodingError) as exc:
            error, reason = exc, type(exc).__name__
        asked = retry_after_s(resp) if resp is not None else 0.0
        pause = max(wait or 0.0, asked)
        if (wait is None or asked > retry_after_max_s
                or time.monotonic() - start + pause > budget_s):
            break
        # Motif seul : ni URL ni en-têtes, la clé API ne doit jamais être journalisée.
        log(f"   🔁 {reason} — nouvel essai dans {pause:.0f} s")
        time.sleep(pause)
    if error is not None:
        raise error
    return resp
