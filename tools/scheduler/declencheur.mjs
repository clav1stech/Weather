// Appel de workflow_dispatch, avec relances bornées.

const URL_WORKFLOWS = "https://api.github.com/repos/clav1stech/weather/actions/workflows";
const ATTENTES_MS = [2000, 8000];
const DELAI_MAX_MS = 15000;

const attendre = (ms) => new Promise((fin) => setTimeout(fin, ms));

/** Workflow et entrées d'une cible. */
export function demande(cible) {
  if (cible === "site-neige") return { workflow: "site_neige.yml", inputs: { publier: "true" } };
  // target toujours explicite : la valeur par défaut « both » lancerait le legacy.
  return { workflow: "run_forecast.yml", inputs: { target: cible } };
}

/** Lance une cible ; lève après épuisement des essais ou sur refus définitif. */
export async function declencher(cible, jeton, { appel = fetch, pause = attendre } = {}) {
  const { workflow, inputs } = demande(cible);
  for (let essai = 0; ; essai += 1) {
    let motif;
    let transitoire = true;
    try {
      const reponse = await appel(`${URL_WORKFLOWS}/${workflow}/dispatches`, {
        method: "POST",
        // Une redirection suivie pourrait emporter le jeton ailleurs.
        redirect: "manual",
        signal: AbortSignal.timeout(DELAI_MAX_MS),
        headers: {
          Authorization: `Bearer ${jeton}`,
          Accept: "application/vnd.github+json",
          "Content-Type": "application/json",
          "User-Agent": "weather-scheduler",
        },
        body: JSON.stringify({ ref: "main", inputs }),
      });
      if (reponse.ok) return; // 200 ou 204 selon la version de l'API
      motif = `HTTP ${reponse.status}`;
      transitoire = reponse.status >= 500;
    } catch (erreur) {
      motif = erreur?.name ?? "erreur réseau"; // nom seul : jamais les en-têtes
    }
    if (!transitoire || essai >= ATTENTES_MS.length) {
      throw new Error(`${cible} : déclenchement refusé (${motif}, essai ${essai + 1})`);
    }
    console.warn(`${cible} : ${motif}, nouvel essai`);
    await pause(ATTENTES_MS[essai]);
  }
}
