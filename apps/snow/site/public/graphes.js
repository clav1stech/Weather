// Module graphique partagé : cadre SVG, courbes, colonnes par jour, et lecture
// des valeurs au survol, au toucher ou aux flèches du clavier.
import {h, s} from "./commun.js";

// Teinte et tirets par modèle : l'identité ne tient jamais à la couleur seule.
export const STYLE = {ECMWF: ["st1", null], AIFS: ["st3", "7 4"], GEFS: ["st2", "2 4"]};
export const cleTrait = (classe, tirets, nom, suite) => h("span", {class: `trait ${classe}`},
  s("svg", {viewBox: "0 0 26 8", "aria-hidden": "true"}, s("path", {class: "courbe", d: "M0 4H26", "stroke-dasharray": tirets})), h("b", {}, nom), suite);

/* Cadre avec graduations horizontales. `y` convertit une valeur en pixels. */
export function cadre(boite, {gauche = 44, droite = 12, haut = 10, bas = 24, min = 0, max = 1, pas, texte = String}) {
  const {width: W, height: H} = boite.getBoundingClientRect();
  if (!W || !H) return null;
  const svg = s("svg", {"aria-hidden": "true"}), sol = H - bas;
  const y = v => sol - (v - min) / (max - min) * (sol - haut);
  if (pas) for (let v = min; v <= max + 1e-9; v += pas)
    svg.append(s("line", {class: "grille", x1: gauche, x2: W - droite, y1: y(v), y2: y(v)}),
      s("text", {x: gauche - 7, y: y(v) + 4, "text-anchor": "end"}, texte(v)));
  return {svg, W, H, gauche, droite, haut, sol, y, largeur: W - gauche - droite};
}

/* Pas « rond » visant `n` intervalles, et bornes d'axe associées. */
export function echelle(maximum, n = 4, minimum = 0) {
  const brut = Math.max(maximum - minimum, 1e-9) / n, p = 10 ** Math.floor(Math.log10(brut));
  const pas = [1, 2, 2.5, 5, 10].map(k => k * p).find(k => k >= brut);
  const min = Math.floor(minimum / pas + 1e-9) * pas, max = Math.ceil(maximum / pas - 1e-9) * pas;
  return {pas, min, max: max > min ? max : min + pas};
}

export const chemin = points => points.map(([x, y], i) => `${i ? "L" : "M"}${x.toFixed(1)} ${y.toFixed(1)}`).join("");

/* Courbes horaires de plusieurs stations ou modèles. Une valeur null interrompt le trait :
   un trou reste un trou. `series` = [{classe, tirets, nom, valeurs}]. */
export function courbes(g, series, x) {
  const fins = [];
  for (const serie of series) {
    let d = "", leve = true;
    serie.valeurs.forEach((v, i, t) => {
      if (v === null) { leve = true; return; }
      d += `${leve ? "M" : "L"}${x(i).toFixed(1)} ${g.y(v).toFixed(1)}`;
      // Isolée entre deux trous, une mesure ne forme aucun trait : elle devient un point.
      if (leve && (t[i + 1] ?? null) === null) g.svg.append(s("circle", {class: `point ${serie.classe}`, cx: x(i), cy: g.y(v), r: 3}));
      leve = false;
    });
    g.svg.append(s("path", {class: `courbe ${serie.classe}`, d, "stroke-dasharray": serie.tirets, "stroke-opacity": serie.opacite}));
    const derniere = serie.valeurs.findLast(v => v !== null);
    if (derniere !== undefined) fins.push({nom: serie.nom, y: g.y(derniere) + 4});
  }
  // Noms au bout des courbes, écartés d'une ligne au moins ; écran étroit : légende seule.
  if (g.droite < 60) return;
  fins.sort((a, b) => a.y - b.y).forEach((f, i) => { if (i) f.y = Math.max(f.y, fins[i - 1].y + 13); });
  const trop = Math.max(0, (fins.at(-1)?.y ?? 0) - g.sol - 4);
  for (const f of fins) g.svg.append(s("text", {class: "fort", x: g.W - g.droite + 8, y: f.y - trop}, f.nom));
}

/* Axe d'une série horaire : minuit daté, puis toutes les 6 ou 12 heures (chaque heure sur 8 h
   ou moins). L'heure
   est lue dans le texte ISO, donc à Paris quel que soit le navigateur. */
export function axeHeures(g, heures, x) {
  heures.forEach((t, i) => {
    const hh = Number(t.slice(11, 13));
    if (hh % (heures.length <= 8 ? 1 : g.largeur < 420 ? 12 : 6)) return;
    g.svg.append(s("line", {class: hh ? "tic" : "minuit", x1: x(i), x2: x(i), y1: hh ? g.sol : g.haut, y2: g.sol + 4}),
      s("text", {class: hh ? null : "fort", x: x(i), y: g.sol + 16, "text-anchor": "middle"}, hh ? `${hh} h` : `${t.slice(8, 10)}/${t.slice(5, 7)}`));
  });
}

/* Axe de plusieurs jours : un trait à chaque minuit de Paris, daté selon la place.
   `parJour` = nombre d'échéances par jour. */
export function axeDates(g, heures, x, parJour = 24) {
  const minuits = heures.flatMap((t, i) => t.slice(11, 13) === "00" ? [i] : []);
  const saut = Math.ceil(40 / (parJour * g.largeur / heures.length));
  minuits.forEach((i, k) => {
    const date = k % saut === 0;
    g.svg.append(s("line", {class: "tic", x1: x(i), x2: x(i), y1: date ? g.haut : g.sol, y2: g.sol + 4}));
    if (date) g.svg.append(s("text", {class: "fort", x: x(i), y: g.sol + 16, "text-anchor": "middle"}, `${heures[i].slice(8, 10)}/${heures[i].slice(5, 7)}`));
  });
}

/* Zone entre deux séries, interrompue là où l'une manque. */
export function bande(g, bas, haut, x, classe) {
  let d = "";
  for (let i = 0, j; i < bas.length; i = j) {
    j = i + 1;
    if (bas[i] === null || haut[i] === null) continue;
    while (j < bas.length && bas[j] !== null && haut[j] !== null) j++;
    const points = serie => serie.slice(i, j).map((v, k) => [x(i + k), g.y(v)]);
    d += chemin(points(haut)) + chemin(points(bas).reverse()).replace("M", "L") + "z";
  }
  g.svg.append(s("path", {class: classe, d}));
}

/* Colonne à sommet arrondi, posée sur sa base ; carrée si trop basse pour l'arrondi. */
export function colonne(x, y, largeur, hauteur, attrs) {
  const r = Math.min(4, largeur / 2, hauteur);
  return s("path", {...attrs, d: `M${x} ${y + hauteur}V${y + r}q0 ${-r} ${r} ${-r}h${largeur - 2 * r}q${r} 0 ${r} ${r}V${y + hauteur}z`});
}

/* Une bande par jour : libellés, position du centre, largeur utile d'une colonne. */
export function bandesJours(g, jours) {
  const bande = g.largeur / jours.length, x = i => g.gauche + (i + .5) * bande;
  jours.forEach((j, i) => g.svg.append(
    s("text", {x: x(i), y: g.sol + 14, "text-anchor": "middle"}, bande < 34 ? j.abrege[0].toUpperCase() : j.abrege),
    s("text", {class: "fort", x: x(i), y: g.sol + 27, "text-anchor": "middle"}, j.quantieme + (j.complet ? "" : "*"))));
  return {bande, x, large: Math.min(24, bande - 4)};
}

/* Pose le graphique et sa lecture. `x(i)` = abscisse du point i, `lire(i)` =
   {titre, lignes: [{classe, valeur, nom}], pied}. Une carte ajoute `rangs` = {n, y, haut} :
   n lignes de `haut` pixels centrées sur y(k), parcourues par ↑ et ↓ ; `lire(i, k)`. */
export function poser(boite, g, {nom, n, x, lire, rangs}) {
  const bulle = h("div", {class: "bulle", "aria-hidden": "true"});
  const repere = rangs ? s("rect", {class: "visee", width: rangs.large, height: rangs.haut, visibility: "hidden"})
    : s("line", {class: "repere", y1: g.haut, y2: g.sol, visibility: "hidden"});
  g.svg.append(repere);
  boite.replaceChildren(g.svg, bulle);
  bulle.hidden = true;
  let courant = Math.min(Number(boite.dataset.i || 0), n - 1), rang = 0;
  const attrs = {tabindex: 0, role: "slider", "aria-label": nom, "aria-valuemin": 1, "aria-valuemax": n, "aria-orientation": "horizontal"};
  for (const [k, v] of Object.entries(attrs)) boite.setAttribute(k, v);
  const decrire = () => {
    const l = lire(courant, rang);
    boite.dataset.i = courant;
    boite.setAttribute("aria-valuenow", courant + 1);
    boite.setAttribute("aria-valuetext", `${l.titre} : ` + l.lignes.map(r => `${r.valeur} ${r.nom}`).join(", ") + (l.pied ? `. ${l.pied}` : ""));
    return l;
  };
  const montrer = (i, k = rang) => {
    courant = Math.max(0, Math.min(n - 1, i));
    if (rangs) rang = Math.max(0, Math.min(rangs.n - 1, k));
    const l = decrire(), px = x(courant);
    for (const [a, v] of Object.entries(rangs ? {x: px - rangs.large / 2, y: rangs.y(rang) - rangs.haut / 2} : {x1: px, x2: px})) repere.setAttribute(a, v);
    repere.setAttribute("visibility", "visible");
    bulle.replaceChildren(h("b", {}, l.titre), h("ul", {}, l.lignes.map(r => h("li", {class: r.classe}, h("b", {}, r.valeur), ` ${r.nom}`))),
      l.pied ? h("p", {}, l.pied) : "");
    bulle.hidden = false;
    // Écran étroit : au-dessus du tracé, sinon la bulle le masquerait presque entier.
    bulle.classList.toggle("dessus", g.W < 560);
    const L = bulle.offsetWidth, cote = px + 14 + L <= g.W ? px + 14 : px - 14 - L;
    bulle.style.left = `${Math.max(0, Math.min(g.W - L, cote))}px`;
  };
  const cacher = () => { bulle.hidden = true; repere.setAttribute("visibility", "hidden"); };
  const viser = ev => {
    const bord = boite.getBoundingClientRect(), px = ev.clientX - bord.left;
    let i = 0;
    for (let k = 1; k < n; k++) if (Math.abs(x(k) - px) < Math.abs(x(i) - px)) i = k;
    montrer(i, rangs && Math.round((ev.clientY - bord.top - rangs.y(0)) / rangs.haut));
  };
  // Propriétés et non addEventListener : un nouveau tracé remplace les précédentes.
  boite.onpointermove = boite.onpointerdown = viser;
  boite.onpointerleave = ev => { if (ev.pointerType === "mouse") cacher(); };
  boite.onblur = cacher;
  boite.onfocus = () => { if (boite.matches(":focus-visible")) montrer(courant); };
  boite.onkeydown = ev => {
    const page = Math.max(1, Math.round(n / 10));
    const cible = {ArrowRight: courant + 1, ArrowUp: courant + 1, ArrowLeft: courant - 1, ArrowDown: courant - 1,
      PageUp: courant + page, PageDown: courant - page, Home: 0, End: n - 1}[ev.key];
    if (ev.key === "Escape") cacher();
    const saut = rangs && {ArrowUp: -1, ArrowDown: 1}[ev.key];
    if (saut) { ev.preventDefault(); return montrer(courant, rang + saut); }
    if (cible === undefined) return;
    ev.preventDefault();
    montrer(cible);
  };
  decrire();
}

/* Redessine à chaque changement de largeur, sans observer la hauteur (fixée en CSS). */
export function surRedimension(boites, dessiner) {
  const largeurs = new Map();
  const o = new ResizeObserver(es => {
    let change = false;
    for (const e of es) {
      const l = Math.round(e.contentRect.width);
      if (largeurs.get(e.target) !== l) { largeurs.set(e.target, l); change = true; }
    }
    if (change) dessiner();
  });
  boites.forEach(b => o.observe(b));
}
