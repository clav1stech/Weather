// Page Observations. Affichage seul : valeurs, arrondis et signaux viennent du JSON
// (apps/snow/site/observations.py). Seule l'horloge est évaluée ici.
import {$, h, s, tableau, majuscule, instant, depasse, enSommeil, age, naviguer, charger} from "./commun.js";
import {axeHeures, cadre, courbes, echelle, poser, surRedimension} from "./graphes.js";

const SCHEMA = 1;
// Doublent la couleur : trait plein pour la référence, tirets pour les vallées.
const TIRETS = {4: "7 4", 5: "2 4"};
let d = null;

const classe = st => `st${st.rang}`;
const parAltitude = () => [...d.stations].sort((a, b) => a.rang - b.rang);
const degres = v => v === null ? "—" : `${v > 0 ? "+" : ""}${v.toLocaleString("fr-FR", {minimumFractionDigits: 1})}`.replace("-", "−");
const cm = v => v === null ? "—" : `${v} cm`;
const valeurs = (serie, st) => d.historique[serie][st.code];

/* ---------- Stations et signaux ---------- */
function carte(st) {
  const vieille = st.heure !== null && depasse(st.perime_le);
  return h("article", {class: `tuile station ${classe(st)}${vieille ? " vieille" : ""}`},
    h("h3", {}, h("b", {}, st.nom), ` ${st.altitude}`),
    h("p", {class: "gros"}, st.temperature === null ? "—" : `${st.temperature} °C`),
    h("p", {class: vieille ? "ancienne" : "discret"}, st.heure === null ? "Aucun relevé reçu"
      : `${vieille ? "⌛ Mesure ancienne, " : ""}${instant(st.heure)} (${age(st.heure)})`),
    h("dl", {}, st.mesures.map(m => h("div", {}, h("dt", {}, m.nom),
      h("dd", {title: m.motif}, m.valeur === null ? "—" : `${m.valeur} ${m.unite}`,
        m.motif?.startsWith("absente") ? h("small", {}, ` ${m.motif}`) : null)))),
    h("p", {class: "discret petit"}, majuscule(st.profil)));
}

function signaux() {
  const {heure, perime_le: fin, iso0, gradient} = d.signaux;
  $("signaux-heure").textContent = heure === null ? "" : `${depasse(fin) ? "⌛ Mesures anciennes. " : ""}Relevés du ${instant(heure)}, à la même heure pour toutes les stations comparées.`;
  $("signaux").replaceChildren(...[["Iso 0° observée", iso0], ["Baisse de température avec l’altitude", gradient]].map(([titre, x]) =>
    h("div", {class: "tuile"}, h("h3", {}, titre), h("p", {class: "gros"}, x.valeur), h("p", {}, x.detail))));
}

function etats() {
  const vieux = depasse(d.perime_le), muettes = d.stations.every(x => x.heure === null || depasse(x.perime_le));
  $("age-export").textContent = `${age(d.genere_le)} (${instant(d.genere_le)})`;
  $("age-export").className = vieux ? "vieux" : "";
  $("age-releve").textContent = `${age(d.derniere)} (${instant(d.derniere)})`;
  $("age-releve").className = muettes ? "vieux" : "";
  const texte = enSommeil(d) ?? [vieux && `Cette page n’a pas été mise à jour depuis plus de ${d.alerte_h} heures.`,
    muettes && `Toutes les mesures ont plus de ${d.perimee_h} heures : elles ne décrivent plus le temps actuel.`].filter(Boolean).join(" ");
  // Réécrire un texte identique ferait répéter l'alerte par les lecteurs d'écran.
  if ($("alerte").textContent !== texte) $("alerte").textContent = texte;
  $("alerte").hidden = !texte;
  $("reference").replaceChildren(...d.stations.filter(x => x.reference).map(carte));
  $("vallees").replaceChildren(...d.stations.filter(x => !x.reference).map(carte));
  signaux();
}

/* ---------- Séries horaires ---------- */
function dessinerSerie(id, nom, texte, bornes) {
  const boite = $(id), {heures} = d.historique, n = heures.length;
  const stations = parAltitude().filter(st => valeurs(id, st));
  if (!stations.length) return;
  const lues = stations.flatMap(st => valeurs(id, st)).filter(v => v !== null);
  const large = boite.getBoundingClientRect().width >= 700;
  const g = cadre(boite, {droite: large ? 118 : 12, ...bornes(lues), texte: v => v.toLocaleString("fr-FR").replace("-", "−")});
  if (!g) return;
  const x = i => g.gauche + (n < 2 ? 0 : i * g.largeur / (n - 1));
  axeHeures(g, heures, x);
  if (id === "t") g.svg.append(s("line", {class: "seuil", x1: g.gauche, x2: g.W - g.droite, y1: g.y(0), y2: g.y(0)}));
  courbes(g, stations.map(st => ({classe: classe(st), tirets: TIRETS[st.rang], nom: st.nom, valeurs: valeurs(id, st)})), x);
  // La lecture s'ouvre sur l'heure la plus récente.
  boite.dataset.i ??= n - 1;
  poser(boite, g, {nom, n, x, lire: i => ({titre: instant(heures[i]),
    lignes: stations.map(st => ({classe: classe(st), valeur: texte(valeurs(id, st)[i]), nom: st.nom}))})});
}

function dessiner() {
  // L'axe contient toujours 0 °C, le repère de la page.
  dessinerSerie("t", "Température heure par heure, par station", v => v === null ? "—" : `${degres(v)} °C`,
    v => echelle(Math.max(0, ...v), 6, Math.min(0, ...v)));
  dessinerSerie("neige", "Hauteur de neige au sol heure par heure, par station", cm, v => echelle(Math.max(...v), 3));
}

function historique() {
  const x = d.historique, toutes = parAltitude();
  const cles = serie => toutes.filter(st => valeurs(serie, st)).map(st => h("span", {class: `trait ${classe(st)}`},
    s("svg", {viewBox: "0 0 26 8", "aria-hidden": "true"}, s("path", {class: "courbe", d: "M0 4H26", "stroke-dasharray": TIRETS[st.rang]})), h("b", {}, st.nom), ` ${st.altitude}`));
  $("t-legende").textContent = `Les ${x.fenetre_h} dernières heures relevées, en °C. Ligne pointillée horizontale : 0 °C. Courbe interrompue : heure non reçue.`;
  const vide = !Object.keys(x.t).length;
  $("t-vide").hidden = !vide;
  $("t-bloc").hidden = vide;
  $("t-cles").replaceChildren(...cles("t"));
  $("neige-vide").hidden = x.motif_neige === null;
  $("neige-vide").textContent = x.motif_neige || "";
  $("neige-bloc").hidden = x.motif_neige !== null;
  $("neige-cles").replaceChildren(...cles("neige"), h("span", {}, "En cm, stations équipées seulement."));
  const colonnes = [["t", "°C", degres], ["neige", "neige, cm", v => v ?? "—"]]
    .flatMap(([serie, unite, texte]) => toutes.filter(st => valeurs(serie, st)).map(st => [`${st.nom} (${unite})`, valeurs(serie, st), texte]));
  $("heures").replaceChildren(tableau(["Heure", ...colonnes.map(c => c[0])],
    x.heures.map((t, i) => [instant(t), ...colonnes.map(([, v, texte]) => texte(v[i]))]).reverse()));
}

/* ---------- Journées ---------- */
function journees() {
  const {lignes, min_h: min} = d.journees;
  $("jours-vide").hidden = lignes.length > 0;
  $("journees").hidden = $("jours-note").hidden = !lignes.length;
  $("journees").replaceChildren(tableau(["Jour", ...d.stations.map(st => st.nom)],
    lignes.map(l => [majuscule(l.jour), ...d.stations.map(st => { const c = l.cases[st.code]; return c ? `${c.tx} / ${c.tn}` : "—"; })])));
  $("jours-note").textContent = `Jours terminés comptant au moins ${min} heures de relevés. — : journée trop incomplète pour cette station. Chaque relevé couvre l’heure qui précède : la journée va donc de 23 h la veille à 23 h.`;
}

/* ---------- Pilotage ---------- */
function afficher(donnees) {
  d = donnees;
  for (const id of ["contenu", "ages"]) $(id).hidden = false;
  $("source").textContent = `Stations Météo-France, relevé horaire (paquet d’observations). ${d.origine === "git_gele" ? "⎇ Copie git gelée." : "Magasin de données."}`;
  etats(); historique(); journees(); dessiner();
  surRedimension(["t", "neige"].map($), dessiner);
}
setInterval(() => { if (d) etats(); }, 60000);
naviguer("observations");
charger("donnees/observations.json", SCHEMA, x => x.stations?.length ? null : "Aucune observation n’est disponible pour le moment.", afficher);
