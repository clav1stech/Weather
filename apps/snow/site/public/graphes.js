// Module graphique partagé : cadre SVG, courbes, colonnes par jour, et lecture
// des valeurs au survol, au toucher ou aux flèches du clavier.
import {h, s} from "./commun.js";

/* Cadre avec graduations horizontales. `y` convertit une valeur en pixels. */
export function cadre(boite, {gauche = 44, droite = 12, haut = 10, bas = 24, max = 1, pas, texte = String}) {
  const {width: W, height: H} = boite.getBoundingClientRect();
  if (!W || !H) return null;
  const svg = s("svg", {"aria-hidden": "true"}), sol = H - bas;
  const y = v => sol - v / max * (sol - haut);
  if (pas) for (let v = 0; v <= max + 1e-9; v += pas)
    svg.append(s("line", {class: "grille", x1: gauche, x2: W - droite, y1: y(v), y2: y(v)}),
      s("text", {x: gauche - 7, y: y(v) + 4, "text-anchor": "end"}, texte(v)));
  return {svg, W, H, gauche, droite, haut, sol, y, largeur: W - gauche - droite};
}

/* Pas « rond » donnant au plus `n` intervalles, et maximum d'axe associé. */
export function echelle(maximum, n = 4) {
  const brut = Math.max(maximum, 1e-9) / n, p = 10 ** Math.floor(Math.log10(brut));
  const pas = [1, 2, 2.5, 5, 10].map(k => k * p).find(k => k >= brut);
  return {pas, max: Math.ceil(maximum / pas - 1e-9) * pas || pas};
}

export const chemin = points => points.map(([x, y], i) => `${i ? "L" : "M"}${x.toFixed(1)} ${y.toFixed(1)}`).join("");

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
   {titre, lignes: [{classe, valeur, nom}], pied}. */
export function poser(boite, g, {nom, n, x, lire}) {
  const bulle = h("div", {class: "bulle", "aria-hidden": "true"});
  const repere = s("line", {class: "repere", y1: g.haut, y2: g.sol, visibility: "hidden"});
  g.svg.append(repere);
  boite.replaceChildren(g.svg, bulle);
  bulle.hidden = true;
  let courant = Math.min(Number(boite.dataset.i || 0), n - 1);
  const attrs = {tabindex: 0, role: "slider", "aria-label": nom, "aria-valuemin": 1, "aria-valuemax": n, "aria-orientation": "horizontal"};
  for (const [k, v] of Object.entries(attrs)) boite.setAttribute(k, v);
  const decrire = () => {
    const l = lire(courant);
    boite.dataset.i = courant;
    boite.setAttribute("aria-valuenow", courant + 1);
    boite.setAttribute("aria-valuetext", `${l.titre} : ` + l.lignes.map(r => `${r.valeur} ${r.nom}`).join(", ") + (l.pied ? `. ${l.pied}` : ""));
    return l;
  };
  const montrer = i => {
    courant = Math.max(0, Math.min(n - 1, i));
    const l = decrire(), px = x(courant);
    repere.setAttribute("x1", px); repere.setAttribute("x2", px); repere.setAttribute("visibility", "visible");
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
    const px = ev.clientX - boite.getBoundingClientRect().left;
    let i = 0;
    for (let k = 1; k < n; k++) if (Math.abs(x(k) - px) < Math.abs(x(i) - px)) i = k;
    montrer(i);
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
