#!/usr/bin/env bash
# Restaure les parquets suivis (data/, apps/snow/data/) depuis origin/main et les
# marque skip-worktree (invisibles pour git status / git add).
# Ce sont des copies GELÉES (repli local) : pour une donnée fraîche, lire le
# magasin externe (WEATHER_STORE=1, cf. CLAUDE.md § Magasin de données externe).
# Une branche de travail ne doit JAMAIS committer de modification de ces parquets
# (binaires : conflit non auto-résoluble au merge).
# Usage : bash tools/refresh_data_from_main.sh  (depuis la racine du dépôt)
# Annulation : git update-index --no-skip-worktree data/<fichier>.parquet
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"

git fetch origin main

git ls-tree -r --name-only origin/main -- data/ apps/snow/data/ | grep '\.parquet$' | while read -r f; do
    git checkout origin/main -- "$f"
    git update-index --skip-worktree "$f"
    echo "rafraîchi + skip-worktree : $f"
done
