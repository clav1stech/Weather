# Planificateur externe des collectes

> **Ne déployer qu'une fois la 3.2.1 sur `main`**, avec des collectes vertes sur chaque
> flux et une première sauvegarde. Les versions antérieures suppriment la partition du
> mois avant d'envoyer la nouvelle, et ce worker multiplie par environ 7 le nombre de
> remplacements.

Le planificateur de GitHub Actions n'exécute qu'une petite partie des lancements prévus.
Ce worker Cloudflare (offre gratuite) les déclenche à l'heure par `workflow_dispatch`.
GitHub Actions reste l'exécuteur et l'unique écrivain des données. Les crons GitHub
restent actifs en secours : un doublon attend son tour (un groupe `concurrency` par flux).

| Cible | Minutes (UTC) | Heures | Par jour |
|---|---|---|---|
| `api` | :15 | paires | 12 |
| `t2m` | :45 | paires | 12 |
| `snow` | :35 | paires | 12 |
| `obs` | :20 | toutes | 24 |
| `snow-obs` | :30 | toutes | 24 |
| `vintages` | :50 | toutes | 24 |
| `obs6m` | :10 :25 :40 :55 | toutes | 96 |
| `sauvegarde` | :05 | 0, 6, 12, 18 | 4 |
| `site-neige` | :05 | impaires, de novembre à avril | 12 |

`site-neige` lance `site_neige.yml` avec publication ; toutes les autres cibles lancent
`run_forecast.yml`. La table est dans `planning.mjs`. Toute modification se reporte dans les
crons du workflow concerné : un test vérifie que les deux concordent. `legacy`, `both` et `all`
n'y figurent jamais, le scrape legacy restant manuel.

Limites de l'offre gratuite utilisées ici : 5 crons par compte (un seul consommé),
10 ms de calcul et 50 requêtes sortantes par passage (3 au plus)
([documentation](https://developers.cloudflare.com/workers/platform/limits/)).

## 1. Créer le jeton GitHub

GitHub → Settings → Developer settings → Fine-grained tokens → Generate new token :

- **Repository access** : Only select repositories → `weather` ;
- **Permissions** : Actions → *Read and write*, rien d'autre ;
- **Expiration** : noter la date dans un agenda, avec un rappel une semaine avant.

Utiliser un jeton **dédié**, distinct du `GITHUB_DISPATCH_TOKEN` de Streamlit : l'un peut
alors être révoqué sans couper l'autre. À l'expiration, chaque passage échoue en
`HTTP 401` et seuls les crons GitHub continuent.

## 2. Tester en local

```sh
node --test tools/scheduler/scheduler.test.mjs
```

Pour simuler un passage dans l'environnement Cloudflare, sans vrai jeton :

```sh
cd tools/scheduler
echo 'GITHUB_TOKEN=faux' > .dev.vars        # ignoré par git
npx wrangler dev
# dans un autre terminal : 27/12/2026 00:20 UTC, cible obs
curl "http://localhost:8787/cdn-cgi/local/scheduled?time=1798330800000"
```

Résultat attendu : un échec `obs : déclenchement refusé (HTTP 401…)`. Avec un vrai jeton,
cette commande lancerait une **vraie** collecte.

## 3. Déployer

Seulement une fois le préalable en tête de page levé, et les groupes `concurrency`
présents sur `main` (le worker cible cette branche).

```sh
cd tools/scheduler
npx wrangler login
npx wrangler deploy
npx wrangler secret put GITHUB_TOKEN        # coller le jeton à l'invite
```

Les passages situés entre le déploiement et l'ajout du secret échouent, sans conséquence.
Un changement de cron met jusqu'à 15 minutes à se propager.

Après une modification de `planning.mjs`, relancer seulement `npx wrangler deploy` : les
secrets sont conservés. Fusionner d'abord sur `main` le workflow visé.

### Alerte de fraîcheur (secret `ALERTE_URL`)

À chaque heure pile, le worker lit l'âge des flux du magasin (`fraicheur.mjs`, seuils
`AGE_MAX_H`) et envoie le bilan à [Healthchecks.io](https://healthchecks.io), qui
prévient par e-mail :

- **flux en retard ou absent** : alerte immédiate, avec la liste des flux ;
- **aucun signal** (worker arrêté, jeton expiré, GitHub injoignable) : alerte après la
  période et la marge.

Créer un check `weather-magasin` : période **1 heure**, marge (*grace*) **2 heures**.
Copier son adresse de ping (`https://hc-ping.com/…`, sans `/` final) dans Cloudflare →
`weather-scheduler` → Settings → Variables and Secrets, secret `ALERTE_URL`. Qui a cette
adresse peut fausser l'alerte : ne pas la versionner. Sans ce secret, seul le contrôle
échoue, les collectes continuent. PE-ARPEGE n'est pas surveillé (issue #46).

## 4. Vérifier

- Cloudflare → Workers & Pages → `weather-scheduler` → Settings → Trigger Events →
  View events : les 100 derniers passages. Un déclenchement refusé y est en erreur.
- `npx wrangler tail` : journaux en direct.
- `gh run list --workflow run_forecast.yml --event workflow_dispatch`
- `python tools/mesure_collectes.py --jours 7` : prévu et exécuté par flux.

## 5. Désactiver

- **Suspendre** : `crons = []` dans `wrangler.toml`, puis `npx wrangler deploy`.
- **Supprimer** : `npx wrangler delete`, puis révoquer le jeton dans GitHub.

Les crons GitHub reprennent seuls le relais, avec leur irrégularité.
