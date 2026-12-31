// Table des collectes et logique « instant → cibles », sans effet de bord.
// Module séparé du worker : workerd n'accepte que des gestionnaires en export d'entrée.

const TOUTES_LES_HEURES = 1;
const HEURES_PAIRES = 2;
const TOUTES_LES_6_H = 6;

// Heures et minutes UTC, identiques aux crons de run_forecast.yml (secours).
export const PLANNING = Object.freeze([
  { cible: "api", minutes: [15], pasHeures: HEURES_PAIRES },
  { cible: "t2m", minutes: [45], pasHeures: HEURES_PAIRES },
  { cible: "snow", minutes: [35], pasHeures: HEURES_PAIRES },
  { cible: "obs", minutes: [20], pasHeures: TOUTES_LES_HEURES },
  { cible: "snow-obs", minutes: [30], pasHeures: TOUTES_LES_HEURES },
  { cible: "vintages", minutes: [50], pasHeures: TOUTES_LES_HEURES },
  { cible: "obs6m", minutes: [10, 25, 40, 55], pasHeures: TOUTES_LES_HEURES },
  { cible: "sauvegarde", minutes: [5], pasHeures: TOUTES_LES_6_H },
]);

/** Cibles à lancer pour un instant prévu (ms depuis l'époque, UTC). */
export function ciblesPour(instantMs) {
  const instant = new Date(instantMs);
  const heure = instant.getUTCHours();
  const minute = instant.getUTCMinutes();
  return PLANNING
    .filter((c) => c.minutes.includes(minute) && heure % c.pasHeures === 0)
    .map((c) => c.cible);
}

/** Contrôle du magasin à :00, minute où aucune collecte n'est prévue. */
export function estControle(instantMs) {
  return new Date(instantMs).getUTCMinutes() === 0;
}
