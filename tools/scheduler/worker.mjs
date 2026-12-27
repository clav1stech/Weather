// Planificateur externe des collectes : déclenche GitHub Actions, ne collecte rien.
// Aucun gestionnaire fetch : le worker n'est pas appelable par HTTP.

import { declencher } from "./declencheur.mjs";
import { ciblesPour } from "./planning.mjs";

export default {
  async scheduled(controller, env) {
    // Instant PRÉVU, pas l'horloge : un passage en retard garde sa cible.
    const cibles = ciblesPour(controller.scheduledTime);
    if (cibles.length === 0) return;
    if (!env.GITHUB_TOKEN) throw new Error("Secret GITHUB_TOKEN absent");

    const bilans = await Promise.allSettled(
      cibles.map((cible) => declencher(cible, env.GITHUB_TOKEN)),
    );
    const echecs = bilans.filter((b) => b.status === "rejected").map((b) => b.reason.message);
    for (const [i, bilan] of bilans.entries()) {
      if (bilan.status === "fulfilled") console.log(`${cibles[i]} : collecte lancée`);
    }
    // Lever marque le passage en erreur dans l'historique Cloudflare.
    if (echecs.length > 0) {
      console.error(echecs.join(" ; "));
      throw new Error(echecs.join(" ; "));
    }
  },
};
