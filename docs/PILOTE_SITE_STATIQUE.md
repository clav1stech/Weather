# Pilote : site statique neige

Les pages « Prévision » (Bulletin neige et Vue d'ensemble réunis), « Observations », « Modèles » (Explorer un run et Maille fine Météo-France réunis) et « Fiabilité »
(Convergence des runs et Contrôle des runs réunis) existent en version web statique, à côté du dashboard
Streamlit, qui reste la référence. Python calcule et exporte un JSON, le navigateur
l'affiche. Il n'y a ni serveur ni base de données.

| Fichier | Rôle |
|---|---|
| `apps/snow/site/export_json.py` | Calcule le bulletin avec les fonctions du dashboard et écrit toutes les pages dans `public/donnees/` (non versionné) |
| `apps/snow/site/apercu.py` | Partie Vue d'ensemble du même fichier : tuiles, 48 heures, tendance |
| `apps/snow/site/observations.py` | Contenu de `observations.json` : stations, iso 0°, séries horaires, Tx/Tn |
| `apps/snow/site/modeles.py` | Contenu de `modeles.json` (liste des runs, maille fine) et un fichier par run dans `runs/` |
| `apps/snow/site/fiabilite.py` | Contenu de `fiabilite.json` : moyennes par run, révisions, état des flux |
| `public/commun.js`, `public/graphes.js` | Partagés par toutes les pages : navigation, chargement, formats ; cadre SVG et lecture des valeurs |
| `public/prevision.js`, `public/apercu.js` | La page Prévision |
| `public/observations.html`, `public/observations.js` | La page Observations |
| `public/modeles.html`, `public/modeles.js` | La page Modèles ; elle charge un fichier de `runs/` au choix du run |
| `public/fiabilite.html`, `public/fiabilite.js` | La page Fiabilité |
| `apps/snow/site/public/` | La page : HTML, CSS et JavaScript natifs, sans étape de build |
| `apps/snow/site/public/_headers` | En-têtes Cloudflare : `noindex`, politique de sécurité, cache |
| `apps/snow/site/wrangler.toml` | Configuration Cloudflare, fichiers statiques seulement |
| `.github/workflows/site_neige.yml` | Export et publication, toutes les 2 h en saison ou à la demande |
| `tests/test_snow_site_statique.py` | Export identique au contrat et au bulletin, cas limites |

## Lancer en local

À la racine du dépôt, dans PowerShell :

```powershell
$env:WEATHER_STORE = "1"
.venv\Scripts\python.exe apps\snow\site\export_json.py
.venv\Scripts\python.exe -m http.server 8000 -d apps\snow\site\public
```

Ouvrir ensuite <http://localhost:8000>. Sous Bash, la première ligne devient
`export WEATHER_STORE=1`. Sans ce réglage, l'export lit les copies gelées du dépôt, trop
anciennes pour couvrir les jours à venir, et refuse d'écrire.

Tests : `.venv\Scripts\python.exe tests\test_snow_site_statique.py`

## Quand l'export refuse d'écrire

Les fichiers en place sont conservés si aucun jour n'est classable, si aucune observation
ou moyenne d'ensemble n'est lisible, ou si le magasin est illisible et que seule la copie gelée répond. Les pages
sont publiées toutes ensemble ou pas du tout. `--sortie` désigne un dossier.

Les runs sortis de la fenêtre de 10 jours sont supprimés de `runs/` après la publication, et
remis en place si elle échoue. Seuls les fichiers nommés par cycle (`2026123106.json`) sont
concernés.

## Coût de l'export

Mesuré le 2026-12-31 sur PC, 41 fichiers de runs : 141 s, pic de 728 Mio, 17,3 Mio de JSON,
dont 516 Kio pour Fiabilité (123 s et 620 Mio avant cette page).
En CI, téléchargement du magasin compris : 51 s, et 1 min 36 s pour le job entier.
Remesuré le même jour après le contrôle de parité : 83 à 127 s selon la charge du PC, pic de 695 à 734 Mio.
Un run pèse 505 Kio au plus, environ 75 Kio une fois compressé ; le visiteur n'en charge
qu'un à la fois. La durée suit le nombre de runs, à raison d'environ 2 s chacun.

## Fraîcheur

La page affiche deux âges, calculés par le navigateur :

- **Page générée** : date de l'export, avec une alerte au-delà de 6 h (`ALERTE_EXPORT_H`),
  remplacée hors saison par le bandeau de sommeil ;
- **Prévisions sources** : run le plus ancien des ensembles, avec une alerte au-delà du
  seuil du contrat (`PEREMPTION_ENS_H`, 18 h).

Sur « Prévision », un modèle absent du dernier cycle est dit « pas encore reçu », comme dans
« Fiabilité » : aucun run plus récent de ce modèle n'est arrivé. Au-delà de `PEREMPTION_ENS_H` (18 h)
après le départ du cycle, le texte devient « il manque ».

L'âge de chaque modèle se lit dans « Sources et couverture ». Sur « Observations », chaque
station est dite « ancienne » au-delà de `OBS_PERIMEE_H` (3 h).

## Publication

Le site est en ligne depuis le 31/12/2026, à une adresse publique non indexée :
<https://weather-bulletin-neige.clav1stech.workers.dev> (Worker `weather-bulletin-neige`).

**Automatique, de novembre à avril inclus** : toutes les 2 h, à la minute 5 des heures
impaires (UTC), une demi-heure après le départ de la collecte neige. Deux déclencheurs :

- le planificateur externe (`tools/scheduler/planning.mjs`, cible `site-neige`), à l'heure ;
- le cron de `site_neige.yml`, en secours, souvent en retard ou sauté par GitHub.

Un double déclenchement est sans danger : l'export ne fait que lire le magasin, et le groupe
`site-neige` exécute les passages l'un après l'autre. Le second republie les mêmes pages, ou
des pages plus fraîches. Un troisième remplace celui qui attendait. Coût : environ 2 minutes
de GitHub Actions par passage, gratuites pour un dépôt public.

**Manuelle, toute l'année** : Actions → « Site statique neige (pilote) » → Run workflow. Sans
cocher « Publier », le site est seulement exporté et conservé en artefact pendant 7 jours.

Les secrets GitHub Actions `CLOUDFLARE_API_TOKEN` (limité à la modification des Workers) et
`CLOUDFLARE_ACCOUNT_ID` sont nécessaires. Un export refusé ou une publication en échec laisse
en ligne la version précédente ; l'alerte de 6 h finit alors par s'afficher.

## Hors saison

Du 1er mai au 31 octobre, rien n'est publié automatiquement. Le bandeau « Site en sommeil
jusqu'au 1er novembre » remplace alors les alertes d'âge. Les dates viennent de `sommeil`
(`commun.py`) et sont dans chaque export : le dernier export d'avril suffit à les afficher tout
l'été. Le 1er novembre, l'alerte de 6 h ne revient que si le premier export tarde de plus de 6 h.

Changer la saison se fait à trois endroits, dont des tests vérifient l'accord : `commun.py`
(`MOIS_REPRISE`, `MOIS_SOMMEIL`), le cron de `site_neige.yml` et `planning.mjs`.

GitHub désactive les crons d'un dépôt public resté 60 jours sans activité. À la reprise,
vérifier dans Actions que le workflow est actif.

## Revenir en arrière

- **Version précédente du site** : `npx wrangler rollback` dans `apps/snow/site`, ou
  Cloudflare → Workers → `weather-bulletin-neige` → Deployments. Les données reviennent
  aussi à leur ancienne version : relancer un export ensuite.
- **Retirer le site** : `npx wrangler delete` dans `apps/snow/site`.
- **Abandonner le pilote** : supprimer les fichiers du tableau. Rien d'autre n'en dépend.

## Ajouter une page

1. Créer `public/<page>.html` et son script, sur le modèle de `index.html` : un `<nav id="nav">`,
   un `<div id="message">`, puis `naviguer("<code>")` et `charger("donnees/<page>.json", …)`.
2. Écrire son contenu dans un module Python et l'ajouter à l'appel d'`ecrire` dans `export_json.py`.
3. Une fois la page terminée, ajouter `prete: true` à sa ligne dans `PAGES` (`commun.js`) :
   elle paraît alors dans la navigation de toutes les pages.

## Modifier le format du JSON

Tout changement incompatible incrémente le `SCHEMA` de la page, dans son module Python
(`export_json.py`, `observations.py`, `modeles.py`, `fiabilite.py`) **et** dans son script (un test vérifie l'égalité). Une page ouverte avec un autre schéma affiche un message au
lieu de valeurs fausses.
