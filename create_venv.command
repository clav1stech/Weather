#!/bin/bash
# Installe les prerequis du projet sur un nouveau poste macOS — double-clic.
# Cree un environnement virtuel (.venv/) puis installe requirements.txt.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
VENV="$SCRIPT_DIR/.venv"

cd "$SCRIPT_DIR"

# --- Python ---
if command -v python3 &>/dev/null; then
    PYTHON=python3
else
    echo "❌  Python 3 introuvable. Installe-le via https://www.python.org ou Homebrew (brew install python)."
    exit 1
fi

# --- Environnement virtuel ---
if [ ! -f "$VENV/bin/activate" ]; then
    echo "📦  Création du venv (.venv/)…"
    "$PYTHON" -m venv "$VENV"
fi

source "$VENV/bin/activate"

# --- Dépendances ---
echo "📥  Mise à jour de pip et installation des dépendances (requirements.txt)…"
pip install --upgrade pip
pip install -r requirements.txt

# --- Garde git : refuse le commit d'un parquet suivi (copies gelées) ---
git config core.hooksPath .githooks

echo ""
echo "✅  Environnement prêt. Lance le dashboard avec lancer_dashboard_Mac.command"
