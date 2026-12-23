# -*- coding: utf-8 -*-
"""Page « Lancer le pipeline » : déclenchement d'une collecte, import ciblé
legacy → parquet et historique du contrôle croisé.

VISIBLE PARTOUT, mais les capacités diffèrent selon l'environnement :
  • **Consultation (partout, sans mot de passe)** : état du stock legacy,
    historique du contrôle croisé — lecture seule.
  • **Déclenchement d'une collecte** : en LOCAL, exécution directe des scripts
    en sous-processus (comme avant) ; sur le CLOUD, `workflow_dispatch` du job
    CI existant, protégé par mot de passe (app/services/pipeline_auth.py). Un
    sous-processus lancé sur Streamlit Cloud n'écrirait que sur un disque
    éphémère, sans aucun effet : le dashboard déployé ne collecte JAMAIS
    lui-même, la CI reste l'unique écrivain des données.
  • **Import ciblé legacy → parquet : LOCAL UNIQUEMENT.** C'est la seule
    fonction qui ÉCRIT dans le parquet ; elle n'est jamais exposée en ligne
    (invariant d'intégrité des données), et passe toujours par les garde-fous
    de app/data/legacy_import.py et Forecast.persist."""

import os
from datetime import datetime
from zoneinfo import ZoneInfo

import pandas as pd
import streamlit as st

import config as C
import run_dual
from app.data.legacy_import import import_legacy_run, legacy_import_candidates
from app.data.presence import legacy_signature
from app.runtime import IS_LOCAL
from app.services import github_dispatch, pipeline_auth
from core.ui.components import empty_state, page_header, table_style
from core.ui.dates import date_fr
from core.ui.pipeline import (
    execute as _core_execute,
    render_execution_results,
    run_script as _core_run_script,
)


def _run_script(*args, timeout=300):
    """Adaptateur historique : exécute un script depuis la racine canicule."""
    return _core_run_script(C.BASE_DIR, *args, timeout=timeout)


def _execute(entries):
    """Exécute une séquence de (label, script, timeout) avec spinner, et renvoie
    la liste [(label, code, output)] — stockée en session_state puis rendue
    PLEINE LARGEUR sous les colonnes (le déroulé d'un fetch ne doit pas être
    tassé dans une des 4 colonnes). code None = exception gérée (timeout/erreur),
    `output` porte alors le message."""
    def _historical_runner(_base_dir, *args, timeout):
        return _run_script(*args, timeout=timeout)

    return _core_execute(entries, base_dir=C.BASE_DIR, runner=_historical_runner)


def cross_check_log_signature():
    try:
        return os.path.getmtime(C.CROSS_CHECK_LOG_PATH)
    except OSError:
        return None


@st.cache_data(show_spinner=False)
def load_cross_check_log(sig):
    if sig is None or not os.path.exists(C.CROSS_CHECK_LOG_PATH):
        return pd.DataFrame()
    df = pd.read_csv(C.CROSS_CHECK_LOG_PATH, parse_dates=["checked_at", "run_date", "valid_time"])
    return df.sort_values("checked_at", ascending=False).reset_index(drop=True)


def _render_remote_launcher():
    """Bloc de déclenchement du CLOUD : POST workflow_dispatch sur le job CI,
    derrière mot de passe et cooldown. Le cooldown est vérifié AVANT tout appel
    réseau (garde-fou, pas un confort d'UX) et n'est consommé qu'après un
    déclenchement réussi."""
    st.subheader("Déclencher une collecte")
    st.caption("La collecte est exécutée par l'intégration continue (le job "
               "GitHub Actions habituel), jamais par ce dashboard : les "
               "données sont écrites exactement comme lors d'un passage "
               "automatique. Comptez une à deux minutes avant de voir le "
               "résultat, puis rafraîchissez la page.")

    if not pipeline_auth.gate():
        return

    labels = [label for label, _, _ in C.PIPELINE_DISPATCH_TARGETS]
    choix = st.radio("Flux à collecter", labels, horizontal=False)
    label, target, aide = next(t for t in C.PIPELINE_DISPATCH_TARGETS
                               if t[0] == choix)
    st.caption(aide)

    autorise, restant = github_dispatch.can_trigger()
    if not autorise:
        st.info(f"Déclenchement possible dans {int(restant // 60)} min "
                f"{int(restant % 60)} s (limite anti-abus partagée).")
        return

    if st.button(f"Lancer — {label}", type="primary"):
        with st.spinner("Demande envoyée à l'intégration continue…"):
            ok, msg = github_dispatch.trigger_workflow(target)
        if ok:
            github_dispatch.record_trigger()  # jamais avant : un échec ne consomme pas
            st.success(f"{msg} Le job tourne côté CI ; rafraîchissez dans "
                       "une à deux minutes.")
        else:
            st.error(msg)


def _render_local_launcher():
    """Bloc de lancement LOCAL : exécution directe des scripts en
    sous-processus, comportement historique inchangé."""
    col1, col2, col3, col4 = st.columns(4)
    with col1:
        st.subheader("1. Open-Meteo seul")
        st.caption("`Forecast.py` : interroge l'API, détecte le cycle par modèle, met à jour "
                  "`data/database_paris.parquet`. ~10-30 s.")
        if st.button("Lancer Forecast.py", type="secondary"):
            st.session_state["pipeline_results"] = _execute(
                [("Pipeline Open-Meteo", "Forecast.py", 300)])

    with col2:
        st.subheader("2. Double run + contrôle croisé")
        st.caption("`run_dual.py` : Open-Meteo, puis (si créneau favorable) scrape Météociel "
                  "+ comparaison ECMWF/AIFS/GEFS échéance par échéance. ~30-90 s.")
        if st.button("Lancer le double run", type="primary"):
            st.session_state["pipeline_results"] = _execute(
                [("Double run", "run_dual.py", 600)])

    with col3:
        st.subheader("3. Tx/Tn haute résolution")
        st.caption("`forecast_t2m_hd.py` : API Forecast standard (Météo-France/DWD ICON), "
                  "met à jour `data/database_paris_t2m.parquet` (flux annexe, 4 j). ~5-15 s.")
        if st.button("Lancer Tx/Tn HD", type="secondary"):
            st.session_state["pipeline_results"] = _execute(
                [("Pipeline Tx/Tn HD", "forecast_t2m_hd.py", 300)])

    # Les trois flux annexes d'observation/prévision fine : indépendants
    # (parquets, crons et scripts séparés), donc relançables isolément — le
    # bouton groupé reste le geste courant (tout remettre à jour d'un coup),
    # les boutons unitaires servent au diagnostic d'un flux en particulier
    # sans consommer les appels API des deux autres.
    _FLUX_OBS = [
        ("Observations Météo-France", "fetch_observations.py", 60,
         "Obs horaires seules"),
        ("Observations 6 min", "fetch_observations_6m.py", 60,
         "Obs 6 min seules"),
        ("Prévision Montsouris (vintages 15 min)", "fetch_montsouris_vintages.py", 60,
         "Vintages seuls"),
    ]
    with col4:
        st.subheader("4. Observations + vintages")
        st.caption("`fetch_observations.py` (paquet horaire Météo-France, "
                  "4 stations), `fetch_observations_6m.py` (infra-horaire 6 min, "
                  "4 stations) puis `fetch_montsouris_vintages.py` (Open-Meteo "
                  "minutely_15, prévision Montsouris 15 min) — flux annexes "
                  "indépendants, à la suite. ~15-30 s.")
        if st.button("Lancer obs + 6 min + vintages", type="secondary"):
            st.session_state["pipeline_results"] = _execute(
                [(label, script, timeout) for label, script, timeout, _ in _FLUX_OBS])
        st.caption("Ou un seul flux, isolément :")
        for label, script, timeout, bouton in _FLUX_OBS:
            if st.button(bouton, type="secondary"):
                st.session_state["pipeline_results"] = _execute(
                    [(label, script, timeout)])

    # Déroulé de la dernière exécution — rendu PLEINE LARGEUR sous les colonnes
    # (jamais tassé dans une seule des 4 colonnes ci-dessus).
    render_execution_results(st.session_state.get("pipeline_results"))


def _render_legacy_import(sig):
    """Import ciblé legacy → parquet. LOCAL UNIQUEMENT : seule fonction de la
    page qui écrit dans les données, jamais exposée en ligne."""
    st.markdown("---")
    st.subheader("Import ciblé depuis le legacy")
    st.caption("Comble une **absence avérée** du parquet Open-Meteo depuis un xlsx "
               "Météociel (même principe que `migrate.py`, mais un seul couple "
               "run × modèle à la fois). Ne liste que les couples présents en "
               "legacy et **sans aucune donnée valide** côté Open-Meteo — jamais "
               "d'écrasement. Sauvegarde datée du parquet avant écriture ; les "
               "xlsx restent en lecture seule.")
    cands = legacy_import_candidates(sig, legacy_signature())
    if cands.empty:
        st.info("Aucune absence à combler : tous les runs legacy sont déjà "
                "couverts par des données valides dans le parquet Open-Meteo.")
    else:
        def _cand_label(r):
            reach = "" if pd.isna(r["lead_h"]) else f" · portée {r['lead_h']/24:.1f} j"
            return (f"{r['model']} — run {r['run_date']:%d/%m/%Y} "
                    f"{r['run_date'].hour}Z · {int(r['n_members'])} membres"
                    f"{reach} · {r['file']}")

        choice = st.selectbox("Run legacy à importer (absent du parquet)",
                              cands.to_dict("records"), format_func=_cand_label)
        confirm = st.checkbox("Je confirme l'import de ce run dans le parquet "
                              "(sauvegarde datée créée automatiquement avant écriture).")
        if st.button("Importer ce run", type="primary", disabled=not confirm):
            with st.spinner("Import en cours…"):
                try:
                    ok, msg = import_legacy_run(choice["file"], choice["model"],
                                                choice["run_date"])
                except Exception as e:  # noqa: BLE001
                    ok, msg = False, f"Erreur inattendue : {e}"
            if ok:
                st.success(msg)
                st.cache_data.clear()
            else:
                st.error(msg)


def _render_cross_check():
    """Historique du contrôle croisé — lecture seule, visible de tous."""
    st.markdown("---")
    st.subheader("Historique du contrôle croisé")
    st.caption("Comparaison **médiane d'ensemble** (ECMWF/AIFS/GEFS) entre Open-Meteo et "
              "Météociel, échéance par échéance. Seuil de signalement élargi avec "
              f"l'échéance, de {C.CROSS_CHECK_TOLERANCE_BASE_C:.1f} à "
              f"{C.CROSS_CHECK_TOLERANCE_CAP_C:.1f} °C (un bug pipeline ressort à courte "
              "échéance ; à longue échéance deux ensembles distincts divergent légitimement).")
    log_sig = cross_check_log_signature()
    log = load_cross_check_log(log_sig)
    if log.empty:
        empty_state("Aucun contrôle croisé enregistré pour l'instant. Lance le double run à un "
               "créneau favorable (10:15 ou 22:15 UTC) pour en générer un.")
    else:
        latest_check = log["checked_at"].max()
        latest = log[log["checked_at"] == latest_check]
        st.caption(f"Dernier contrôle : **{latest_check:%d/%m/%Y %Hh%M}** UTC · "
                  f"run **{date_fr(latest['run_date'].iloc[0], '%d %b %Hh')}** UTC")
        summary = latest.groupby(["model", "metric"]).agg(
            n=("diff", "size"), mean_abs=("diff", lambda s: s.abs().mean()),
            max_abs=("diff", lambda s: s.abs().max()), n_flag=("flag", "sum")).reset_index()
        summary.columns = ["Modèle", "Métrique", "N", "Écart moyen abs.", "Écart max abs.", "Flags"]
        st.dataframe(table_style(summary, formats={"Écart moyen abs.": "{:.2f}",
                                                   "Écart max abs.": "{:.2f}"}),
                     width="stretch", hide_index=True)

        if int(latest["flag"].sum()):
            st.warning(f"{int(latest['flag'].sum())} échéance(s) au-delà du seuil sur le "
                      "dernier contrôle — détail ci-dessous.")
        with st.expander("Détail du dernier contrôle"):
            detail_cols = ["model", "metric", "valid_time", "lead_h", "legacy_value",
                           "openmeteo_value", "diff", "tol", "flag"]
            # Rétro-compat : un log antérieur au format lead-aware n'a ni lead_h ni tol.
            show = latest[[c for c in detail_cols if c in latest.columns]].sort_values(
                "diff", key=lambda s: s.abs(), ascending=False)
            styler = table_style(
                show, alerte=lambda r: bool(r["flag"]),
                formats={"legacy_value": "{:.1f}", "openmeteo_value": "{:.1f}",
                         "diff": "{:+.2f}", "tol": "{:.2f}"})
            st.dataframe(styler, width="stretch", height=400, hide_index=True)

        with st.expander("Historique complet (tous contrôles)"):
            st.dataframe(log, width="stretch", height=400, hide_index=True)
            st.download_button("Télécharger l'historique (CSV)",
                               log.to_csv(index=False).encode("utf-8-sig"),
                               file_name="cross_check_log.csv", mime="text/csv")


# --------------------------------------------------------------------------- #
#  Entrée de page
# --------------------------------------------------------------------------- #
def page_run(runs, sig):
    """Page complète. Consultation libre partout ; le DÉCLENCHEMENT d'une
    collecte passe par les scripts en local et par le job CI (mot de passe) en
    ligne ; l'import legacy, seule écriture directe dans le parquet, reste
    strictement local."""
    page_header("Lancer le pipeline", eyebrow="Données")

    now_utc = datetime.now(ZoneInfo("UTC"))
    missing = run_dual._missing_legacy_slots(now_utc)
    st.caption(f"Heure UTC actuelle : **{now_utc:%H:%M}**")
    if missing:
        st.info(f"À rattraper côté Météociel : **{', '.join(missing)}** (publié mais pas "
                "encore en stock) — le double run le scrapera.")
    else:
        st.success("Stock legacy à jour : rien à rattraper pour l'instant.")

    if IS_LOCAL:
        _render_local_launcher()
        _render_legacy_import(sig)
    else:
        _render_remote_launcher()
    _render_cross_check()
