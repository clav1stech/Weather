// Outils partagés par toutes les pages : DOM, formats, navigation, chargement.
const NS = "http://www.w3.org/2000/svg";
export const $ = id => document.getElementById(id);

function noeud(el, attrs, enfants) {
  for (const [k, v] of Object.entries(attrs || {})) if (v !== null && v !== undefined) el.setAttribute(k, v);
  el.append(...enfants.flat(Infinity).filter(x => x !== null && x !== undefined));
  return el;
}
export const h = (nom, attrs, ...enfants) => noeud(document.createElement(nom), attrs, enfants);
export const s = (nom, attrs, ...enfants) => noeud(document.createElementNS(NS, nom), attrs, enfants);

export const pct = n => n === null || n === undefined ? "—" : `${n}\u00a0%`;
export const signe = n => n > 0 ? `+${n}` : n < 0 ? `−${-n}` : "0";
export const majuscule = t => t.charAt(0).toUpperCase() + t.slice(1);
// Nombre à décimales fixes, « — » si absent ; `ecart` y ajoute le signe.
export const nb = (v, dec) => v === null || v === undefined ? "—"
  : v.toLocaleString("fr-FR", {minimumFractionDigits: dec, maximumFractionDigits: dec}).replace("-", "−");
export const ecart = (v, dec) => v > 0 ? `+${nb(v, dec)}` : nb(v, dec);
export const liste = noms => noms.length < 2 ? noms.join("") : `${noms.slice(0, -1).join(", ")} et ${noms.at(-1)}`;
const format = opts => { const f = new Intl.DateTimeFormat("fr-FR", {timeZone: "Europe/Paris", ...opts}); return iso => f.format(new Date(iso)); };
export const instant = format({day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit"});
export const jourMois = format({day: "2-digit", month: "2-digit"});
export const depasse = iso => iso !== null && Date.now() > Date.parse(iso);

/* Texte de la pause saisonnière si elle est en cours, sinon null ; il remplace toute alerte d'âge. */
export const enSommeil = ({sommeil: x}) => depasse(x.debut) && !depasse(x.fin)
  ? `Site en sommeil jusqu’au ${x.reprise} : les données ne sont plus mises à jour automatiquement.` : null;

export function age(iso) {
  const min = Math.max(0, Math.floor((Date.now() - Date.parse(iso)) / 60000));
  if (min < 1) return "à l’instant";
  if (min < 60) return `il y a ${min} min`;
  if (min < 48 * 60) return `il y a ${Math.floor(min / 60)} h`;
  return `il y a ${Math.floor(min / 1440)} jours`;
}

export const tableau = (entetes, lignes, attrs) => h("table", attrs,
  h("thead", {}, h("tr", {}, entetes.map(t => h("th", {scope: "col"}, t)))),
  h("tbody", {}, lignes.map(([titre, ...cases]) => h("tr", {}, h("th", {scope: "row"}, titre), cases.map(t => h("td", {}, t))))));

/* Seules les pages terminées portent `prete` et paraissent dans la navigation. */
const PAGES = [
  {code: "prevision", nom: "Prévision", href: "./", prete: true},
  {code: "observations", nom: "Observations", href: "observations.html", prete: true},
  {code: "modeles", nom: "Modèles", href: "modeles.html", prete: true},
  {code: "fiabilite", nom: "Fiabilité", href: "fiabilite.html", prete: true},
];
export const naviguer = code => $("nav").replaceChildren(...PAGES.filter(p => p.prete).map(p =>
  h("a", {href: p.href, "aria-current": p.code === code ? "page" : null}, p.nom)));

/* Charge le JSON de la page dans #message ; `valide` renvoie un texte d'erreur ou null. */
export async function charger(url, schema, valide, afficher) {
  const erreur = texte => {
    const b = h("button", {type: "button"}, "Réessayer");
    b.addEventListener("click", () => charger(url, schema, valide, afficher));
    $("message").replaceChildren(h("p", {}, texte), b);
  };
  $("message").textContent = "Chargement des données…";
  let d;
  try {
    const rep = await fetch(url, {cache: "no-cache"});
    if (!rep.ok) throw new Error(`HTTP ${rep.status}`);
    d = await rep.json();
  } catch {
    return erreur("Les données n’ont pas pu être chargées. Vérifiez la connexion, puis réessayez.");
  }
  if (d.schema !== schema) return erreur("Le format des données a changé. Rechargez la page pour obtenir la dernière version.");
  const refus = valide(d);
  if (refus) return erreur(refus);
  $("message").hidden = true;
  document.querySelector("footer > p").append(` Version ${d.version}.`);
  afficher(d);
}

/* Suite d'un nom de run parti à un cycle où le modèle s'arrête normalement plus tôt. */
export const queue = r => r.hors_cycle ? " (au-delà de 6 jours, sans doute la fin d’un cycle antérieur)" : "";

/* Boutons d'un choix unique, conservés d'un choix à l'autre : le focus du clavier ne se perd pas. */
export function boutons(id, options, courant, choisir) {
  const boite = $(id);
  if (boite.childElementCount !== options.length) boite.replaceChildren(...options.map(([code, nom]) => {
    const b = h("button", {type: "button", "data-code": code}, nom);
    b.addEventListener("click", () => choisir(code));
    return b;
  }));
  for (const b of boite.children) b.setAttribute("aria-pressed", b.dataset.code === courant);
}
