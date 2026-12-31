// Vue d'ensemble de la page Prévision : tuiles, 48 heures, tendance à 15 jours.
// Affichage seul : catégories, arrondis, seuils et textes viennent du JSON.
import {$, h, s, pct, tableau, majuscule, liste, queue, depasse} from "./commun.js";
import {bandesJours, cadre, chemin, colonne, echelle, poser, surRedimension} from "./graphes.js";

const PHASES = {neige: "Neige", mixte: "Mixte", pluie: "Pluie", sec: "Sec", inconnu: "Type inconnu"};
const cm = t => t === "—" ? t : `${t}\u00a0cm`;
const cle = (classe, texte) => h("span", {class: `cle ${classe}`}, texte);
let a = null;

/* ---------- L'essentiel ---------- */
const manque = ({modeles, perime_le: fin}) => depasse(fin) ? `il manque ${liste(modeles)}`
  : `${liste(modeles)} ${modeles.length > 1 ? "ne sont pas encore reçus" : "n’est pas encore reçu"}`;
function tuiles() {
  const {neige, lpn, temps} = a.tuiles;
  const tuile = (titre, t, note, niveau) => h("div", {class: "tuile", "data-niveau": niveau},
    h("h3", {}, titre), h("p", {class: "gros"}, majuscule(t.valeur)), h("p", {}, majuscule(t.detail)), note ? h("p", {class: "discret"}, note) : null);
  $("tuiles").replaceChildren(
    tuile("Prochaine neige au sommet", neige, neige.suite, neige.niveau),
    tuile("Limite pluie-neige sur 48 h", lpn, "Altitude au-dessus de laquelle il neige."),
    tuile("Changement de temps", temps, "Tendance des cinq prochains jours au village."));
  $("runs").textContent = "Dernier run à horizon plein : " + a.runs.map(r => `${r.modele} ${r.cycle}${r.reserve ? ` (${r.reserve}, aucun run à horizon plein)` : ""}${queue(r)}`).join(", ") + "."
    + (a.manquants ? ` Au dernier cycle, ${a.manquants.cycle}, ${manque(a.manquants)}.` : "");
}

/* ---------- 48 heures ---------- */
function dessinerH48() {
  const {heures, altitudes, echelle: max} = a.h48, boite = $("h48"), n = heures.length;
  const g = cadre(boite, {gauche: 58, bas: 46, haut: 4});
  if (!g) return;
  const pas = g.largeur / n, voie = (g.sol - g.haut) / altitudes.length, x = i => g.gauche + (i + .5) * pas;
  const base = k => g.sol - k * voie - 1;
  altitudes.forEach((alt, k) => {
    g.svg.append(s("text", {class: "fort", x: g.gauche - 8, y: base(k) - 4, "text-anchor": "end"}, alt),
      s("line", {class: "grille", x1: g.gauche, x2: g.W - g.droite, y1: base(k), y2: base(k)}));
    heures.forEach((heure, i) => {
      const c = heure.cases[k];
      if (!c || c.phase === "sec") return;
      const haut = Math.max(2, c.eau / max * (voie - 8)), large = Math.min(24, pas - (pas > 5 ? 2 : 1));
      g.svg.append(colonne(x(i) - large / 2, base(k) - haut, large, haut, {class: `plein ${c.phase}`}));
    });
  });
  // La valeur de t couvre l'heure qui précède : la graduation tombe au bord droit.
  heures.forEach((heure, i) => {
    const hh = Number(heure.t.slice(11, 13)), bord = g.gauche + (i + 1) * pas;
    if (hh % 6 || (g.largeur < 420 && hh % 12) || i === n - 1) return;
    g.svg.append(s("line", {class: hh ? "tic" : "minuit", x1: bord, x2: bord, y1: hh ? g.sol : g.haut, y2: g.sol + 4}),
      s("text", {class: hh ? null : "fort", x: bord, y: g.sol + 16, "text-anchor": "middle"}, hh ? `${hh} h` : `${heure.t.slice(8, 10)}/${heure.t.slice(5, 7)}`));
  });
  for (let i = 0, j; i < n; i = j) {
    for (j = i + 1; j < n && heures[j].source === heures[i].source;) j++;
    const x1 = g.gauche + i * pas, l = (j - i) * pas;
    g.svg.append(s("line", {class: "source", x1: x1 + 1, x2: x1 + l - 2, y1: g.sol + 26, y2: g.sol + 26}));
    if (l > heures[i].source.length * 6.2) g.svg.append(s("text", {x: x1 + 2, y: g.sol + 40}, heures[i].source));
  }
  const ecoule = (Date.now() - Date.parse(heures[0].t)) / 3600000 + 1;
  if (ecoule > 0 && ecoule < n) g.svg.append(s("line", {class: "maintenant", x1: g.gauche + ecoule * pas, x2: g.gauche + ecoule * pas, y1: g.haut, y2: g.sol}));
  poser(boite, g, {nom: "Pluie et neige heure par heure, par altitude", n, x, lire: i => ({
    titre: heures[i].nom, pied: `Source : ${heures[i].source}`,
    lignes: altitudes.map((alt, k) => [alt, heures[i].cases[k]]).reverse().map(([alt, c]) => c
      ? {classe: c.phase, valeur: majuscule(c.texte), nom: `à ${alt}${c.t2m ? `, ${c.t2m} °C` : ""}`}
      : {classe: "sec", valeur: "—", nom: `à ${alt}`})})});
}

function h48() {
  const d = a.h48;
  $("h48-corps").hidden = d.motif !== null;
  $("h48-vide").hidden = d.motif === null;
  $("h48-vide").textContent = d.motif || "";
  if (d.motif) return;
  $("h48-cles").replaceChildren(...["neige", "mixte", "pluie", "inconnu"].filter(p => p !== "inconnu" || d.heures.some(x => x.cases.some(c => c?.phase === p))).map(p => cle(p, PHASES[p])),
    h("span", {}, `Ligne nue : temps sec. Pleine hauteur : ${d.echelle.toLocaleString("fr-FR", {maximumFractionDigits: 1})} mm d’eau par heure.`));
  $("h48-reserves").replaceChildren(...d.reserves.map(t => h("li", {}, t)));
  $("bilan").replaceChildren(tableau(["Altitude", ...d.bilan.jours], d.bilan.lignes.map(l => [l.altitude, ...l.cases.map(majuscule)])));
  const p = d.appui;
  $("h48-appui").replaceChildren(...[
    p.cumul && h("p", {}, h("b", {}, `${p.cumul} cm au Mont d’Arbois en 48 h`), ` selon ${p.source}, qui calcule lui-même la hauteur de neige.`),
    p.iso0 !== null && h("p", {}, h("b", {}, `Iso 0° au plus bas à ${p.iso0} m`), " sur la période."),
    h("p", {class: "discret"}, "Le bilan par altitude compte 1 cm de neige par mm d’eau : c’est un ordre de grandeur, souvent supérieur au calcul du modèle. Le premier et le dernier jour sont partiels.")].filter(Boolean));
  $("provenance").replaceChildren(...d.provenance.map(t => h("li", {}, t)));
  $("heures").replaceChildren(tableau(["Heure", ...d.altitudes, "Source"],
    d.heures.map(x => [x.nom, ...x.cases.map(c => c ? `${c.texte}${c.t2m ? ` (${c.t2m} °C)` : ""}` : "—"), x.source])));
}

/* ---------- Tendance à 15 jours ---------- */
const MARGE = 44;
const titreJour = j => `${majuscule(j.long)} (J+${j.avance})`;
const partiel = j => j.complet ? "" : `Journée partielle : ${j.heures} h de prévision. `;

function dessinerTypes() {
  const {jours, categories} = a.tendance, boite = $("types");
  const g = cadre(boite, {gauche: MARGE, bas: 34, haut: 40, max: 100, pas: 50, texte: pct});
  if (!g) return;
  const {bande, x, large} = bandesJours(g, jours);
  jours.forEach((j, i) => {
    if (!j.type) { g.svg.append(s("text", {x: x(i), y: g.sol - 6, "text-anchor": "middle"}, "—")); return; }
    const court = bande < 46, total = Object.values(j.type.parts).reduce((t, v) => t + v, 0) || 1;
    g.svg.append(s("text", {class: "fort", x: x(i), y: 14, "text-anchor": "middle"}, court ? j.type.libelle[0] : j.type.libelle),
      s("text", {x: x(i), y: 29, "text-anchor": "middle"}, court ? j.type.pct[j.type.dominant] : pct(j.type.pct[j.type.dominant])));
    let bas = 0;
    for (const c of categories) {
      const v = j.type.parts[c.code] / total * 100;
      if (!v) continue;
      const y1 = g.y(bas + v), haut = g.y(bas) - y1;
      g.svg.append(s("rect", {class: `plein ${c.code}`, x: x(i) - large / 2, y: y1, width: large, height: Math.max(.5, haut - (haut > 4 ? 2 : 0))}));
      bas += v;
    }
  });
  poser(boite, g, {nom: "Répartition des scénarios par jour au village", n: jours.length, x, lire: i => {
    const j = jours[i], t = j.type;
    return {titre: titreJour(j),
      lignes: t ? categories.map(c => ({classe: c.code, valeur: pct(t.pct[c.code]), nom: c.libelle.toLowerCase()})) : [{classe: "sec", valeur: "—", nom: "aucune donnée classable"}],
      pied: partiel(j) + (t ? `${t.classes} scénarios classés${t.non_classes ? `, ${t.non_classes} non classés` : ""}.` : "")
        + (j.maille_fine ? ` Maille fine : ${j.maille_fine.texte}.` : "")};
  }});
}

function dessinerCumuls() {
  const {jours} = a.tendance, boite = $("cumuls"), traces = jours.filter(j => j.neige?.affiche);
  if (a.tendance.motif_neige) return;
  const e = echelle(Math.max(...traces.map(j => j.neige.p90), ...traces.map(j => j.neige.attendu)), 3);
  const g = cadre(boite, {gauche: MARGE, bas: 50, haut: 18, ...e, texte: v => v.toLocaleString("fr-FR")});
  if (!g) return;
  const {bande, x, large} = bandesJours(g, jours);
  jours.forEach((j, i) => {
    const c = j.neige;
    g.svg.append(s("text", {class: `${c?.a_neige ? "fort" : ""}${bande < 24 ? " mini" : ""}`, x: x(i), y: g.sol + 43, "text-anchor": "middle"}, c ? (bande < 38 ? String(c.pct ?? "—") : pct(c.pct)) : "—"));
    if (!c?.affiche) { g.svg.append(s("text", {x: x(i), y: g.sol - 5, "text-anchor": "middle"}, c ? "·" : "—")); return; }
    const y = g.y(c.attendu), h90 = g.y(c.p90);
    g.svg.append(colonne(x(i) - large / 2, y, large, g.sol - y, {class: "plein neige"}),
      s("path", {class: "moustache", d: `M${x(i)} ${y}V${h90}M${x(i) - large / 3} ${h90}H${x(i) + large / 3}`}));
  });
  g.svg.append(s("text", {x: g.gauche - 7, y: g.sol + 43, "text-anchor": "end"}, "≥ 1 cm"), s("text", {x: g.gauche - 7, y: 10, "text-anchor": "end"}, "cm"));
  poser(boite, g, {nom: "Cumul de neige par jour au Mont d’Arbois", n: jours.length, x, lire: i => {
    const j = jours[i], c = j.neige;
    return {titre: titreJour(j), pied: partiel(j) + (c && !c.affiche ? "Sous les seuils d’affichage." : ""),
      lignes: c ? [{classe: "neige", valeur: cm(c.textes.attendu), nom: `en moyenne, ${c.palier === "—" ? "moins de 1 cm" : c.palier}`},
        {classe: "haut", valeur: cm(c.textes.p90), nom: "dans le scénario haut (P90)"},
        {classe: "haut", valeur: pct(c.pct), nom: "de chances d’au moins 1 cm"}] : [{classe: "sec", valeur: "—", nom: "aucune donnée"}]};
  }});
}

function dessinerLpn() {
  const {lpn, jours, sites} = a.tendance, boite = $("lpn");
  if (!lpn) return;
  const e = echelle(Math.max(...lpn.p90, ...sites.map(p => p.alt)));
  const g = cadre(boite, {gauche: MARGE, bas: 34, haut: 10, ...e, texte: v => v.toLocaleString("fr-FR")});
  if (!g) return;
  const {bande} = bandesJours(g, jours), jour0 = Date.parse(jours[0].date);
  // Date et heure lues dans le texte ISO : l'axe suit l'heure de Paris, jamais celle du navigateur.
  const xs = lpn.t.map(t => g.gauche + ((Date.parse(t.slice(0, 10)) - jour0) / 86400000 + Number(t.slice(11, 13)) / 24) * bande);
  const ligne = v => v.map((m, i) => [xs[i], g.y(m)]);
  g.svg.append(s("path", {class: "bande", d: chemin(ligne(lpn.p90)) + chemin(ligne(lpn.p10).reverse()).replace("M", "L") + "z"}));
  for (const p of sites) g.svg.append(s("line", {class: "seuil", x1: g.gauche, x2: g.W - g.droite, y1: g.y(p.alt), y2: g.y(p.alt)}));
  g.svg.append(s("path", {class: "courbe neige", d: chemin(ligne(lpn.mediane))}));
  for (const p of sites) g.svg.append(s("text", {class: "fort contour", x: g.W - g.droite, y: g.y(p.alt) - 5, "text-anchor": "end"}, p.nom));
  poser(boite, g, {nom: "Limite pluie-neige sur 15 jours", n: xs.length, x: i => xs[i], lire: i => {
    const j = jours.find(k => k.date === lpn.t[i].slice(0, 10));
    const m = v => `${v.toLocaleString("fr-FR")} m`;
    return {titre: `${j ? majuscule(j.long) : lpn.t[i].slice(8, 10)}, ${lpn.t[i].slice(11, 13)} h`,
      lignes: [{classe: "neige", valeur: m(lpn.mediane[i]), nom: "limite médiane"},
        {classe: "haut", valeur: `${m(lpn.p10[i])} à ${m(lpn.p90[i])}`, nom: "8 scénarios sur 10"}], pied: `${lpn.membres[i]} scénarios.`};
  }});
}

function tendance() {
  const t = a.tendance, neige = t.jours.filter(j => j.neige?.a_neige);
  $("types").hidden = t.motif_types !== null;
  $("types-vide").hidden = t.motif_types === null;
  $("types-vide").textContent = t.motif_types || "";
  $("types-cles").replaceChildren(...t.categories.map(c => h("span", {class: `cle ${c.code}`}, h("b", {}, c.libelle), ` ${c.definition}`)));
  const fine = t.jours.filter(j => j.maille_fine), reg = t.jours.filter(j => j.avec_regional);
  $("types-appui").replaceChildren(
    fine.length ? h("li", {}, h("b", {}, "Maille fine au village : "), fine.map((j, i) => [i ? " ; " : "", `${j.abrege} ${j.quantieme} ${j.maille_fine.libelle.toLowerCase()} (${j.maille_fine.texte}${j.maille_fine.partiel ? `, ${j.maille_fine.heures} h seulement` : ""})`]), ".") : "",
    ...reg.map(j => h("li", {}, h("b", {}, `Avec ${j.avec_regional.modele}, ${j.abrege} ${j.quantieme} : `),
      t.categories.map(c => `${j.avec_regional.pct[c.code]} % ${c.libelle.replace(/^\S+ /, "")}`).join(", "),
      `. Son cumul couvre 24 h, ${j.avec_regional.fenetre}.`)));

  $("cumuls-bloc").hidden = t.motif_neige !== null;
  $("cumuls-vide").hidden = t.motif_neige === null;
  $("cumuls-vide").textContent = t.motif_neige || "";
  $("cumuls-cles").replaceChildren(cle("neige", "Cumul moyen"), cle("haut", "Scénario haut (P90 : dépassé 1 fois sur 10)"),
    h("span", {}, "Dernière ligne : chances d’au moins 1 cm. Point : signal trop faible pour être tracé. * Journée partielle."));
  $("jours-neige").replaceChildren(h("b", {}, neige.length ? "Jours à neige : " : "Aucun jour à neige"), neige.length
    ? neige.map(j => `${j.abrege} ${j.quantieme} ${j.neige.palier} (${cm(String(Math.round(j.neige.attendu)))}, ${pct(j.neige.pct)})`).join(" ; ") + "."
    : " au-dessus des seuils.");

  $("lpn-bloc").hidden = !t.lpn;
  $("lpn-vide").hidden = Boolean(t.lpn);
  $("lpn-cles").replaceChildren(cle("ligne neige", "Médiane des scénarios"), cle("etendue", "8 scénarios sur 10"),
    h("span", {}, "Neige au-dessus de la limite, pluie en dessous. À 0 m, il neige jusqu’en plaine."));
  $("contexte").textContent = t.contexte ? `${t.contexte}.` : "Contexte synoptique absent des runs disponibles.";
  $("methode").replaceChildren(...t.methode.map(m => h("div", {}, h("dt", {}, m.titre), h("dd", {}, m.texte))));

  $("tendance-table").replaceChildren(tableau(
    ["Jour", "Dominant", ...t.categories.map(c => c.libelle.replace("Scénario ", "").replace("Temps ", "")).map(majuscule), "Classés", "Non classés", "Maille fine", "Avec Météo-France", "Cumul moyen", "P90", "≥ 1 cm", "Intensité"],
    t.jours.map(j => [`${j.abrege} ${j.quantieme}${j.complet ? "" : "*"}`, j.type?.libelle ?? "—", ...t.categories.map(c => pct(j.type?.pct[c.code])),
      j.type?.classes ?? "—", j.type?.non_classes ?? "—", j.maille_fine ? `${j.maille_fine.libelle}${j.maille_fine.partiel ? "*" : ""}` : "—",
      j.avec_regional ? `${j.avec_regional.libelle} ${pct(j.avec_regional.pct[j.avec_regional.dominant])}` : "—",
      ...(j.neige ? [cm(j.neige.textes.attendu), cm(j.neige.textes.p90), pct(j.neige.pct), j.neige.affiche ? j.neige.palier : "sous les seuils"] : ["—", "—", "—", "—"])])));
}

/* ---------- Pilotage ---------- */
function dessiner() {
  if (!a || a.motif) return;
  if (!a.h48.motif) dessinerH48();
  if (!a.tendance.motif_types) dessinerTypes();
  dessinerCumuls();
  dessinerLpn();
}

/* À rappeler chaque minute : péremption et repère de l'heure courante. */
export function actualiser(perimeLe) {
  if (!a || a.motif || a.h48.motif) return;
  $("h48-etat").textContent = depasse(perimeLe) ? "⌛ Maille fine périmée." : "";
}

export function rendreApercu(apercu, perimeLe) {
  a = apercu;
  $("apercu-vide").hidden = a.motif === null;
  $("apercu-vide").textContent = a.motif || "";
  for (const id of ["essentiel", "bloc-h48", "bloc-tendance"]) $(id).hidden = a.motif !== null;
  if (a.motif) return;
  tuiles(); h48(); tendance(); dessiner(); actualiser(perimeLe);
  surRedimension(["h48", "types", "cumuls", "lpn"].map($), dessiner);
}
