// Table des collectes et logique « instant → cibles », sans effet de bord.
// Module séparé du worker : workerd n'accepte que des gestionnaires en export d'entrée.

const TOUTES_LES_HEURES = 1;
const HEURES_PAIRES = 2;
const TOUTES_LES_6_H = 6;

const SAISON_NEIGE = [1, 2, 3, 4, 11, 12];

// Heures, minutes et mois UTC, identiques aux crons des workflows (secours).
// Sans `decalage` ni `mois` : à partir de 0 h, toute l'année.
export const PLANNING = Object.freeze([
  { cible: "api", minutes: [15], pasHeures: HEURES_PAIRES },
  { cible: "t2m", minutes: [45], pasHeures: HEURES_PAIRES },
  { cible: "snow", minutes: [35], pasHeures: HEURES_PAIRES },
  { cible: "obs", minutes: [20], pasHeures: TOUTES_LES_HEURES },
  { cible: "snow-obs", minutes: [30], pasHeures: TOUTES_LES_HEURES },
  { cible: "vintages", minutes: [50], pasHeures: TOUTES_LES_HEURES },
  { cible: "obs6m", minutes: [10, 25, 40, 55], pasHeures: TOUTES_LES_HEURES },
  { cible: "sauvegarde", minutes: [5], pasHeures: TOUTES_LES_6_H },
  { cible: "site-neige", minutes: [5], pasHeures: HEURES_PAIRES, decalage: 1, mois: SAISON_NEIGE },
]);

/** Cibles à lancer pour un instant prévu (ms depuis l'époque, UTC). */
export function ciblesPour(instantMs) {
  const instant = new Date(instantMs);
  const heure = instant.getUTCHours();
  const minute = instant.getUTCMinutes();
  const mois = instant.getUTCMonth() + 1;
  return PLANNING
    .filter((c) => c.minutes.includes(minute) && heure % c.pasHeures === (c.decalage ?? 0)
      && (c.mois?.includes(mois) ?? true))
    .map((c) => c.cible);
}

/** Contrôle du magasin à :00, minute où aucune collecte n'est prévue. */
export function estControle(instantMs) {
  return new Date(instantMs).getUTCMinutes() === 0;
}
