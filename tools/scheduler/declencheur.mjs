// Appel de workflow_dispatch, avec relances bornées.

const URL_DISPATCH =
  "https://api.github.com/repos/clav1stech/weather/actions/workflows/run_forecast.yml/dispatches";
const ATTENTES_MS = [2000, 8000];
const DELAI_MAX_MS = 15000;

const attendre = (ms) => new Promise((fin) => setTimeout(fin, ms));

/** Lance une collecte ; lève après épuisement des essais ou sur refus définitif. */
export async function declencher(cible, jeton, { appel = fetch, pause = attendre } = {}) {
  for (let essai = 0; ; essai += 1) {
    let motif;
    let transitoire = true;
    try {
      const reponse = await appel(URL_DISPATCH, {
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
        // target toujours explicite : la valeur par défaut « both » lancerait le legacy.
        body: JSON.stringify({ ref: "main", inputs: { target: cible } }),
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
