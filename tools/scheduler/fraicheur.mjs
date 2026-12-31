// Surveillance du magasin : signale à Healthchecks.io que chaque flux est à jour.
// Le silence alerte aussi : worker arrêté, jeton expiré ou GitHub injoignable.

const URL_MAGASIN =
  "https://api.github.com/repos/clav1stech/weather/releases/tags/data-store";
const DELAI_MAX_MS = 15000;
const HEURE_MS = 3_600_000;

// Âge maximal de la dernière écriture, en heures. Un flux de modèle n'écrit que sur nouveau run.
// PE-ARPEGE est absent : aucune partition n'existe encore (issue #46).
export const AGE_MAX_H = Object.freeze({
  database_paris: 24,
  database_paris_t2m: 24,
  database_paris_observations: 6,
  database_paris_observations_6m: 6,
  database_paris_montsouris_vintages: 6,
  db_megeve: 24,
  db_megeve_hd: 24,
  db_megeve_mf_local: 24,
  db_obs_alpes: 6,
});

/** Une ligne par flux absent ou trop ancien ; liste vide si tout est à jour. */
export function retards(assets, maintenantMs) {
  return Object.entries(AGE_MAX_H).flatMap(([flux, max]) => {
    // « .ancien » tient lieu de partition pendant un remplacement.
    const motif = new RegExp(`^${flux}_\\d{4}-\\d{2}\\.parquet(\\.ancien)?$`);
    const dates = assets
      .filter((a) => a.state === "uploaded" && motif.test(a.name))
      .map((a) => Date.parse(a.updated_at));
    if (dates.length === 0) return [`${flux} : aucune partition`];
    const age = (maintenantMs - Math.max(...dates)) / HEURE_MS;
    return age > max ? [`${flux} : ${Math.floor(age)} h sans écriture (max ${max} h)`] : [];
  });
}

/** Lit le magasin et envoie le bilan ; lève sans rien signaler si la lecture échoue. */
export async function surveiller(jeton, urlAlerte, maintenantMs, { appel = fetch } = {}) {
  const demander = async (quoi, url, options) => {
    let reponse;
    try {
      reponse = await appel(url, {
        ...options, redirect: "manual", signal: AbortSignal.timeout(DELAI_MAX_MS),
      });
    } catch (erreur) {
      throw new Error(`${quoi} : ${erreur?.name ?? "erreur réseau"}`); // jamais l'URL, secrète
    }
    if (!reponse.ok) throw new Error(`${quoi} : HTTP ${reponse.status}`);
    return reponse;
  };

  // Le jeton sert aussi de contrôle : expiré, il coupe le signal et donc alerte.
  const magasin = await demander("lecture du magasin", URL_MAGASIN, {
    headers: {
      Authorization: `Bearer ${jeton}`,
      Accept: "application/vnd.github+json",
      "User-Agent": "weather-scheduler",
    },
  });
  const liste = retards((await magasin.json()).assets, maintenantMs);
  await demander("envoi du bilan", liste.length ? `${urlAlerte}/fail` : urlAlerte, {
    method: "POST",
    body: liste.length ? liste.join("\n") : "Tous les flux sont à jour.",
  });
  return liste;
}
