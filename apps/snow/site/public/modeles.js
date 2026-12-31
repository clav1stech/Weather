// Page Modèles. Affichage seul : statistiques, arrondis, écarts et motifs viennent
// des JSON (apps/snow/site/modeles.py). Seule l'horloge est évaluée ici.
import {$, h, s, tableau, instant, depasse, age, naviguer, charger} from "./commun.js";
import {axeDates, axeHeures, bande, cadre, colonne, courbes, echelle, poser, surRedimension} from "./graphes.js";

const SCHEMA = 1;
// Teinte et tirets par modèle : l'identité ne tient jamais à la couleur seule.
const STYLE = {ECMWF: ["st1", null], AIFS: ["st3", "7 4"], GEFS: ["st2", "2 4"]};
const ETATS = {neige: "neige", pluie: "pluie", mixte: "mixte", sec: "sec"};
const AIDES = {
  frais: "Le dernier run reçu de chaque modèle, même s’il ne couvre pas encore les 15 jours. À choisir pour l’information la plus récente.",
  plein: "Le dernier run de chaque modèle qui couvre tout l’horizon. C’est le choix de la page Prévision, à prendre pour comparer les échéances lointaines.",
  cycle: "Un seul cycle : tous les modèles sont partis de la même heure. À choisir pour les comparer entre eux ou relire une prévision passée.",
};
let d = null, run = null, demande = 0;
const etat = {fichier: null, lieu: "village", variable: {village: "t850", sommet: "neige"}, modele: null};

const nb = (v, dec) => v === null || v === undefined ? "—"
  : v.toLocaleString("fr-FR", {minimumFractionDigits: dec, maximumFractionDigits: dec}).replace("-", "−");
const signe = (v, dec) => v > 0 ? `+${nb(v, dec)}` : nb(v, dec);
const site = () => d.sites.find(x => x.code === etat.lieu);
const variable = () => site().variables.find(v => v.code === etat.variable[etat.lieu]);
const donnees = () => run.sites[etat.lieu][variable().code];
const avecUnite = (v, x) => x === null || x === undefined ? "—" : `${nb(x, v.decimales)}\u00a0${v.unite}`;
const liste = noms => noms.length < 2 ? noms.join("") : `${noms.slice(0, -1).join(", ")} et ${noms.at(-1)}`;
const cleTrait = (classe, tirets, nom, suite) => h("span", {class: `trait ${classe}`},
  s("svg", {viewBox: "0 0 26 8", "aria-hidden": "true"}, s("path", {class: "courbe", d: "M0 4H26", "stroke-dasharray": tirets})), h("b", {}, nom), suite);

/* ---------- Réglages ---------- */
function boutons(id, options, courant, choisir) {
  const boite = $(id);
  // Boutons conservés d'un choix à l'autre : le focus du clavier ne se perd pas.
  if (boite.childElementCount !== options.length) boite.replaceChildren(...options.map(([code, nom]) => {
    const b = h("button", {type: "button", "data-code": code}, nom);
    b.addEventListener("click", () => choisir(code));
    return b;
  }));
  for (const b of boite.children) b.setAttribute("aria-pressed", b.dataset.code === courant);
}

function reglages() {
  const lieux = d.sites.map(x => [x.code, x.nom]);
  const choisir = code => { etat.lieu = code; reglages(); rendreRun(); rendreFine(); };
  boutons("lieux", lieux, etat.lieu, choisir);
  boutons("lieux-fine", lieux, etat.lieu, choisir);
  $("variable").replaceChildren(...site().variables.map(v => h("option", {value: v.code}, v.nom)));
  $("variable").value = etat.variable[etat.lieu];
}

function choixDuRun() {
  const option = x => h("option", {value: x.fichier}, x.nom);
  $("run").replaceChildren(
    h("optgroup", {label: "Dernier run de chaque modèle"}, d.choix.map(option)),
    h("optgroup", {label: "Un cycle précis"}, d.cycles.map(c => h("option", {value: c.fichier}, `${c.nom} (${c.modeles.join(", ")})`))));
  $("run").value = etat.fichier = d.choix[0].fichier;
}

async function chargerRun() {
  const n = ++demande, choix = d.choix.find(c => c.fichier === etat.fichier);
  const [a, b] = d.choix.map(c => c.cycles.join());
  $("run-aide").textContent = AIDES[choix?.code ?? "cycle"] + (choix && a === b ? " En ce moment, « Le plus frais » et « Horizon plein » donnent les mêmes runs." : "");
  $("run-sources").textContent = "Chargement du run…";
  let x = null, texte = "Ce run n’a pas pu être chargé. Vérifiez la connexion, puis réessayez.";
  try {
    const rep = await fetch(`donnees/${etat.fichier}`, {cache: "no-cache"});
    if (rep.status === 404) texte = "Ce run n’est plus conservé. Rechargez la page pour obtenir la liste à jour.";
    if (rep.ok) x = await rep.json();
  } catch { /* le message par défaut convient */ }
  // Une réponse tardive ne remplace jamais un choix plus récent.
  if (n !== demande) return;
  if (x && x.schema !== SCHEMA) { x = null; texte = "Le format des données a changé. Rechargez la page."; }
  run = x;
  $("run-corps").hidden = run === null;
  $("run-vide").hidden = run !== null;
  if (run === null) {
    const b = h("button", {type: "button"}, "Réessayer");
    b.addEventListener("click", chargerRun);
    $("run-sources").textContent = "";
    $("run-vide").replaceChildren(h("p", {}, texte), b);
    return;
  }
  sourcesDuRun();
  rendreRun();
}

function sourcesDuRun() {
  $("run-sources").replaceChildren(h("b", {}, "Runs affichés : "),
    run.sources.map(x => `${x.modele} ${x.cycle}, ${age(x.date)}${x.reserve ? ` (${x.reserve}, aucun run à horizon plein)` : ""}`).join(" ; ") + ".",
    run.absents.length ? ` Sans ${run.absents.map(x => `${x.modele} : ${x.motif}`).join(" ; ")}.` : "");
}

/* ---------- Un run ---------- */
const titreHeure = i => instant(run.heures[i]) + (i < run.depart ? ", avant le départ du run" : "");

/* Repères communs aux deux graphiques : départ du run, instant présent, seuils. */
function reperes(g, x, v) {
  if (run.depart > 0 && run.depart < run.heures.length)
    g.svg.append(s("rect", {class: "passe", x: g.gauche, y: g.haut, width: x(run.depart) - g.gauche, height: g.sol - g.haut}));
  const ecoule = (Date.now() - Date.parse(run.heures[0])) / 3600000;
  if (ecoule > 0 && ecoule < run.heures.length - 1) g.svg.append(s("line", {class: "maintenant", x1: x(ecoule), x2: x(ecoule), y1: g.haut, y2: g.sol}));
  for (const r of v.reperes) g.svg.append(s("line", {class: "seuil", x1: g.gauche, x2: g.W - g.droite, y1: g.y(r.valeur), y2: g.y(r.valeur)}));
}
const nomsReperes = (g, v) => v.reperes.forEach((r, k) => g.svg.append(
  s("text", {class: "fort contour", x: g.gauche + 6, y: g.y(r.valeur) + (k ? 14 : -5)}, `${r.nom} : ${avecUnite(v, r.valeur)}`)));

function base(id, v, bornes, droite) {
  const lues = [...bornes, ...v.reperes.map(r => [r.valeur])].flat().filter(x => x !== null);
  const haut = Math.max(...lues), bas = Math.min(...lues);
  const e = echelle(haut, 5, ["neige", "hneige", "raf"].includes(v.code) ? 0 : bas);
  const g = cadre($(id), {gauche: 50, droite, ...e, texte: t => nb(t, Number.isInteger(e.pas) ? 0 : Number.isInteger(e.pas * 10) ? 1 : 2)});
  if (!g) return null;
  const n = run.heures.length;
  return {g, x: i => g.gauche + (n < 2 ? 0 : i * g.largeur / (n - 1))};
}

function dessinerEventail(v, q) {
  const b = base("eventail", v, [q.min, q.max], 12);
  if (!b) return;
  const {g, x} = b;
  axeDates(g, run.heures, x);
  for (const [bas, haut, classe] of [["min", "max", "b1"], ["p10", "p90", "b2"], ["p25", "p75", "b3"]]) bande(g, q[bas], q[haut], x, `eventail ${classe}`);
  reperes(g, x, v);
  courbes(g, [{classe: "neige", valeurs: q.mediane, nom: ""}], x);
  for (const r of q.ruptures) g.svg.append(s("line", {class: "rupture", x1: x(r.i), x2: x(r.i), y1: g.haut, y2: g.sol}));
  nomsReperes(g, v);
  const de = (a, z) => a === null ? "—" : `${nb(a, v.decimales)} à ${avecUnite(v, z)}`;
  poser($("eventail"), g, {nom: `${v.nom}, tous les scénarios`, n: run.heures.length, x, lire: i => ({titre: titreHeure(i), lignes: [
    {classe: "neige", valeur: avecUnite(v, q.mediane[i]), nom: "médiane"},
    {classe: "b3", valeur: de(q.p25[i], q.p75[i]), nom: "1 scénario sur 2"},
    {classe: "b2", valeur: de(q.p10[i], q.p90[i]), nom: "8 sur 10"},
    {classe: "b1", valeur: de(q.min[i], q.max[i]), nom: "tous"}],
    pied: `${q.membres[i] ?? 0} scénarios, ${q.nb_modeles[i] ?? 0} modèle${q.nb_modeles[i] > 1 ? "s" : ""}.`})});
}

function dessinerMedianes(v, q) {
  const modeles = Object.entries(q.modeles);
  const b = base("medianes", v, modeles.flatMap(([, m]) => [m.p10, m.p90]), $("medianes").clientWidth >= 700 ? 62 : 12);
  if (!b) return;
  const {g, x} = b;
  axeDates(g, run.heures, x);
  for (const [nom, m] of modeles) bande(g, m.p10, m.p90, x, `eventail ${STYLE[nom][0]}`);
  reperes(g, x, v);
  courbes(g, modeles.map(([nom, m]) => ({classe: STYLE[nom][0], tirets: STYLE[nom][1], nom, valeurs: m.mediane})), x);
  nomsReperes(g, v);
  poser($("medianes"), g, {nom: `${v.nom}, médiane de chaque modèle`, n: run.heures.length, x, lire: i => ({titre: titreHeure(i),
    lignes: modeles.map(([nom, m]) => ({classe: STYLE[nom][0], valeur: avecUnite(v, m.mediane[i]),
      nom: nom + (m.p10[i] === null ? "" : ` (${nb(m.p10[i], v.decimales)} à ${nb(m.p90[i], v.decimales)})`)}))})});
}

function dessinerRun() {
  if (!run || !donnees()) return;
  dessinerEventail(variable(), donnees());
  dessinerMedianes(variable(), donnees());
}

/* Colonnes du tableau et du CSV : une seule définition pour les deux. */
function colonnes(v, q) {
  const n = v.decimales;
  return [["Médiane", q.mediane, n], ["P10", q.p10, n], ["P90", q.p90, n], ["Dispersion P90−P10", q.dispersion, n],
    ["Membres", q.membres, 0], ["Modèles", q.nb_modeles, 0],
    ...Object.entries(q.modeles).flatMap(([nom, m]) => [[`${nom} médiane`, m.mediane, n], [`${nom} contrôle`, m.controle, n],
      [`${nom} membres hors contrôle`, m.membres, 0], [`${nom} écart au run précédent`, m.ecart, n, true]]),
    ["Minimum", q.min, n], ["P25", q.p25, n], ["P75", q.p75, n], ["Maximum", q.max, n],
    ...Object.entries(q.modeles).flatMap(([nom, m]) => [[`${nom} P10`, m.p10, n], [`${nom} P90`, m.p90, n]])];
}

function rendreTable() {
  $("table").hidden = !$("table-bloc").open;
  // Des milliers de cases : construites seulement si le tableau est ouvert.
  if (!$("table-bloc").open || !run || !donnees()) return $("table").replaceChildren();
  const c = colonnes(variable(), donnees());
  $("table").replaceChildren(tableau(["Échéance", ...c.map(x => x[0])],
    run.heures.map((t, i) => [instant(t), ...c.map(([, v, dec, ecart]) => (ecart ? signe : nb)(v?.[i] ?? null, dec))])));
}

function exporter() {
  const v = variable(), q = donnees(), c = colonnes(v, q);
  // Séparateur et décimales attendus par Excel en français ; l'UTC lève le doute au changement d'heure.
  const lignes = [["Échéance (Paris)", "Échéance (UTC)", "Runs", ...c.map(x => `${x[0]}${x[2] || !/embres|Modèles/.test(x[0]) ? ` (${v.unite})` : ""}`)],
    ...run.heures.map((t, i) => [t.slice(0, 16).replace("T", " "), new Date(t).toISOString().slice(0, 16).replace("T", " "),
      run.sources.map(x => `${x.modele} ${x.cycle}`).join(", "), ...c.map(([, val]) => String(val?.[i] ?? "").replace(".", ","))])];
  const url = URL.createObjectURL(new Blob(["\ufeff" + lignes.map(l => l.join(";")).join("\r\n")], {type: "text/csv;charset=utf-8"}));
  const a = h("a", {href: url, download: `megeve_${etat.lieu}_${v.code}_${etat.fichier.slice(5, -5)}.csv`});
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 10000);
}

function rendreRun() {
  if (!run) return;
  const v = variable(), q = donnees();
  $("titre-eventail").textContent = `${v.nom} (${v.unite}), ${site().nom}`;
  $("variable-note").textContent = v.note;
  $("variable-corps").hidden = !q;
  $("variable-vide").hidden = Boolean(q);
  $("variable-vide").textContent = `— Aucun modèle de ce run ne fournit cette variable. ${run.sources.length < d.modeles.length ? "Un autre run peut la contenir." : ""}`;
  if (!q) return;
  const fournis = Object.keys(q.modeles), muets = run.sources.map(x => x.modele).filter(m => !fournis.includes(m));
  $("eventail-cles").replaceChildren(cleTrait("neige", null, "Médiane", ""),
    ...[["b3", "1 scénario sur 2 (P25 à P75)"], ["b2", "8 sur 10 (P10 à P90)"], ["b1", "Tous (minimum à maximum)"]].map(([c, t]) => h("span", {class: `cle ${c}`}, t)),
    run.depart > 0 ? h("span", {class: "cle avant"}, "Avant le départ du run") : "");
  $("medianes-cles").replaceChildren(...fournis.map(m => cleTrait(...STYLE[m], m, "")),
    h("span", {}, "Trait : médiane du modèle. Zone teintée : 8 de ses scénarios sur 10."));
  $("reserves").replaceChildren(...[
    muets.length && `${liste(muets)} : variable non fournie (« — »). C’est normal, ce n’est pas une panne.`,
    fournis.length === 1 && `Ces scénarios viennent tous de ${fournis[0]} : l’éventail ne dit rien d’un désaccord entre modèles.`,
    ...q.ruptures.map(r => `À partir du ${instant(run.heures[r.i])}, modèles présents : ${liste(r.modeles)}. L’éventail change alors de forme sans que la météo change (trait vertical fin).`),
    run.depart > 0 && "Les heures grisées précèdent le départ du run le plus récent : elles servent de raccord, pas de prévision.",
  ].filter(Boolean).map(t => h("li", {}, t)));
  dessinerRun();
  rendreTable();
}

/* ---------- Maille fine ---------- */
const deterministe = () => d.maille_fine.deterministes.find(m => m.modele === etat.modele);
const gele = x => x.origine === "git_gele" ? " ⎇ Copie git gelée." : "";

function dessinerMeteo() {
  const p = deterministe().sites[etat.lieu];
  if (!p) return;
  const n = p.heures.length, eau = p.heures.map((_, i) => (p.pluie[i] ?? 0) + (p.neige[i] ?? 0));
  const cote = {gauche: 50, droite: 12};
  const lire = i => ({titre: instant(p.heures[i]), lignes: [
    {classe: "neige", valeur: p.neige[i] === null ? "—" : `${nb(p.neige[i], 1)}\u00a0mm`, nom: "de neige (équivalent en eau)"},
    {classe: "pluie", valeur: p.pluie[i] === null ? "—" : `${nb(p.pluie[i], 1)}\u00a0mm`, nom: "de pluie ou autre"},
    {classe: "haut", valeur: p.t2m[i] === null ? "—" : `${signe(p.t2m[i], 1)}\u00a0°C`, nom: "à 2 m"}]});
  // Plancher d'échelle : une trace de pluie ne doit pas remplir le graphique.
  const e = echelle(Math.max(1, ...eau), 4), g = cadre($("meteo-eau"), {...cote, ...e, texte: v => nb(v, Number.isInteger(e.pas) ? 0 : 1)});
  if (g) {
    const pas = g.largeur / n, x = i => g.gauche + (i + .5) * pas, large = Math.min(24, pas - (pas > 5 ? 2 : 1));
    axeHeures(g, p.heures, i => x(i) + pas / 2);
    p.heures.forEach((_, i) => {
      const hNeige = g.sol - g.y(p.neige[i] ?? 0), hPluie = g.sol - g.y(p.pluie[i] ?? 0);
      if (hPluie > 0) g.svg.append(colonne(x(i) - large / 2, g.sol - hPluie, large, hPluie, {class: "plein pluie"}));
      if (hNeige > 0) g.svg.append(colonne(x(i) - large / 2, g.sol - hPluie - hNeige, large, Math.max(.5, hNeige - (hPluie && hNeige > 4 ? 2 : 0)), {class: "plein neige"}));
    });
    poser($("meteo-eau"), g, {nom: `Pluie et neige heure par heure, ${etat.modele}`, n, x, lire});
  }
  const t = p.t2m.filter(v => v !== null), et = echelle(Math.max(0, ...t), 3, Math.min(0, ...t));
  const gt = t.length ? cadre($("meteo-t"), {...cote, ...et, texte: v => nb(v, Number.isInteger(et.pas) ? 0 : 1)}) : null;
  if (gt) {
    // Même abscisse que l'échéance du graphique du dessus : le bord droit de sa colonne.
    const pas = gt.largeur / n, x = i => gt.gauche + (i + 1) * pas;
    axeHeures(gt, p.heures, x);
    gt.svg.append(s("line", {class: "seuil", x1: gt.gauche, x2: gt.W - gt.droite, y1: gt.y(0), y2: gt.y(0)}));
    courbes(gt, [{classe: "precip", valeurs: p.t2m, nom: ""}], x);
    poser($("meteo-t"), gt, {nom: `Température heure par heure, ${etat.modele}`, n, x, lire});
  }
}

const boites = () => d.maille_fine.ensembles.map(e => [e, $(`pe-${e.modele}`)]).filter(([e, b]) => b && e.sites[etat.lieu]);

/* Une boîte par fenêtre de 24 h : P25–P75, moustaches P10–P90, un point par membre. */
function dessinerEnsembles() {
  const paliers = d.maille_fine.paliers.map(Number);
  for (const [e, boite] of boites()) {
    const f = e.sites[etat.lieu], maxi = Math.max(paliers[1], ...f.flatMap(x => x.valeurs)), ech = echelle(maxi, 4);
    const g = cadre(boite, {gauche: 40, bas: 40, ...ech, texte: v => nb(v, Number.isInteger(ech.pas) ? 0 : 1)});
    if (!g) continue;
    const pas = g.largeur / f.length, x = i => g.gauche + (i + .5) * pas, l = Math.min(70, pas * .5);
    for (const p of paliers.filter(p => p <= ech.max)) g.svg.append(s("line", {class: "seuil", x1: g.gauche, x2: g.W - g.droite, y1: g.y(p), y2: g.y(p)}),
      s("text", {class: "contour", x: g.W - g.droite, y: g.y(p) - 4, "text-anchor": "end"}, `${p} cm`));
    f.forEach((w, i) => {
      const [p10, p25, med, p75, p90] = w.quantiles.map(g.y), c = x(i);
      g.svg.append(s("rect", {class: "boite", x: c - l / 2, y: p75, width: l, height: Math.max(1, p25 - p75), rx: 3}),
        s("path", {class: "moustache", d: `M${c} ${p25}V${p10}M${c} ${p75}V${p90}M${c - l / 4} ${p10}h${l / 2}M${c - l / 4} ${p90}h${l / 2}`}),
        // Décalage horizontal régulier, sans signification : il sépare les points voisins.
        ...w.valeurs.map((v, k) => s("circle", {class: "membre", cx: c + ((k * 7) % 11 - 5) * l / 14, cy: g.y(v), r: 2.5})),
        s("line", {class: "mediane", x1: c - l / 2, x2: c + l / 2, y1: med, y2: med}),
        s("text", {class: "fort", x: c, y: g.sol + 16, "text-anchor": "middle"}, w.nom),
        s("text", {x: c, y: g.sol + 31, "text-anchor": "middle"}, pas < 130 ? `→ ${instant(w.fin).slice(0, 5)}` : `jusqu’au ${instant(w.fin)}`));
    });
    const cm = v => `${nb(v, 1)}\u00a0cm`;
    poser(boite, g, {nom: `Neige par fenêtre de 24 heures, ${e.modele}`, n: f.length, x, lire: i => ({titre: `Du ${instant(f[i].debut)} au ${instant(f[i].fin)}`,
      lignes: [{classe: "neige", valeur: cm(f[i].quantiles[2]), nom: "médiane"},
        {classe: "b3", valeur: `${nb(f[i].quantiles[1], 1)} à ${cm(f[i].quantiles[3])}`, nom: "1 scénario sur 2"},
        {classe: "haut", valeur: `${nb(f[i].quantiles[0], 1)} à ${cm(f[i].quantiles[4])}`, nom: "8 sur 10"}],
      pied: `${f[i].membres} scénarios, de ${nb(f[i].valeurs[0], 1)} à ${cm(f[i].valeurs.at(-1))}.`})});
  }
}

function ensembles() {
  const {ensembles: tous, paliers, ratio} = d.maille_fine;
  $("ensembles").replaceChildren(...tous.map(e => {
    const f = e.sites[etat.lieu], ailleurs = d.sites.filter(x => e.sites[x.code]).map(x => x.nom);
    return h("section", {class: "panneau"}, h("h3", {}, `Neige en 24 heures, ${e.modele}`),
      h("p", {class: "discret"}, e.cycle ? `Run ${e.cycle}, ${age(e.date)}.${depasse(e.perime_le) ? " ⌛ Run ancien." : ""} ${e.membres} scénarios.${gele(e)}` : `${e.membres} scénarios.`),
      f ? [h("div", {class: "trace haute", id: `pe-${e.modele}`}),
        h("p", {class: "discret petit"}, "Boîte : 1 scénario sur 2. Traits : 8 sur 10. Points : chaque scénario. En cm."),
        h("div", {class: "defile", tabindex: 0, role: "region", "aria-label": `Probabilités par fenêtre, ${e.modele}`}, tableau(["Fenêtre", ...paliers.map(p => `≥ ${p} cm`), "Scénarios"],
          f.map(w => [`${instant(w.debut)} → ${instant(w.fin)}${depasse(w.fin) ? " (terminée)" : ""}`, ...w.probas, w.membres])))]
        : h("p", {class: "vide"}, e.motif ?? `— Cet ensemble n’est collecté que pour ${liste(ailleurs)}.`));
  }));
  $("ensembles-note").textContent = `Chaque fenêtre couvre 24 heures depuis le départ du run : elle est à cheval sur deux dates et ne se compare pas à un cumul par jour. Neige comptée à ${ratio} cm pour 1 mm d’eau : c’est un ordre de grandeur.`;
}

function rendreFine() {
  const {deterministes, types} = d.maille_fine, m = deterministe(), p = m.sites[etat.lieu];
  boutons("meteo-modeles", deterministes.map(x => [x.modele, x.modele]), etat.modele, code => { etat.modele = code; delete $("meteo-eau").dataset.i; delete $("meteo-t").dataset.i; rendreFine(); });
  $("meteo-legende").textContent = (m.cycle ? `${m.modele}, run ${m.cycle}, ${age(m.date)}. Un seul scénario, heures à venir.` : "") + gele(m);
  $("meteo-corps").hidden = !p;
  $("meteo-vide").hidden = Boolean(p);
  $("meteo-vide").textContent = m.motif ?? "Aucune échéance à venir pour ce lieu.";
  $("meteo-bilan").textContent = p ? `${p.bilan}.` : "";
  $("meteo-cles").replaceChildren(...["neige", "pluie"].map(c => h("span", {class: `cle ${c}`}, c === "neige" ? "Neige" : "Pluie, ou autre que neige")),
    h("span", {}, "« Pluie » est le total moins la neige : sous 0 °C, il s’agit sans doute de grésil ou d’un mélange."));
  const n = types.heures.length;
  $("types-legende").textContent = types.cycle ? `Run ${types.cycle}.` : "";
  $("types").hidden = $("types-note").hidden = !n;
  $("types-vide").hidden = n > 0;
  $("types-vide").textContent = "Aucune échéance à venir dans le dernier run AROME-PI, qui ne couvre que 6 heures.";
  if (n) $("types").replaceChildren(h("table", {class: "coupe frise"},
    h("thead", {}, h("tr", {}, h("th", {scope: "col"}, "Lieu"), types.heures.map(t => h("th", {scope: "col"}, `${Number(t.slice(11, 13))} h`)))),
    h("tbody", {}, d.sites.filter(x => types.lignes[x.code]).map(x => h("tr", {}, h("th", {scope: "row"}, x.nom),
      types.lignes[x.code].map(c => c ? h("td", {class: ETATS[c.categorie]}, c.libelle, h("small", {}, c.categorie === "autre" ? "non identifié" : `code ${c.code}`)) : h("td", {}, "—")))))));
  ensembles();
  dessinerFine();
}
function dessinerFine() { dessinerMeteo(); dessinerEnsembles(); }

/* ---------- Pilotage ---------- */
const METHODE = [
  ["Médiane et éventail", "La médiane partage les scénarios en deux moitiés. Un éventail étroit indique des scénarios d’accord entre eux, pas une prévision forcément juste."],
  ["Tous les scénarios réunis", "Chaque scénario compte autant : ECMWF et AIFS en ont 51, GEFS 31, donc GEFS y pèse moins. La page Prévision pondère autrement ses probabilités : les chiffres peuvent différer."],
  ["Contrôle", "Le lancement de référence du modèle, sans perturbation de départ. Il compte dans la médiane, mais pas dans la colonne « membres hors contrôle »."],
  ["Écart au run précédent", "Médiane du run affiché moins celle du run précédent du même modèle, à la même heure. Un tiret signale un run précédent absent ou plus court."],
  ["Pas horaire", "Les ensembles mondiaux sont calculés toutes les 3 ou 6 heures, puis ramenés à l’heure par le fournisseur. Le détail d’une heure à l’autre est donc lissé."],
  ["Cycles", "06Z désigne un départ à 6 h UTC, soit 7 h à Paris en hiver et 8 h en été. Un run paraît plusieurs heures après son départ."],
];

function etats() {
  const vieux = depasse(d.perime_le);
  $("age-export").textContent = `${age(d.genere_le)} (${instant(d.genere_le)})`;
  $("age-export").className = vieux ? "vieux" : "";
  const texte = vieux ? `Cette page n’a pas été mise à jour depuis plus de ${d.alerte_h} heures. Des runs plus récents existent sans doute.` : "";
  if ($("alerte").textContent !== texte) $("alerte").textContent = texte;
  $("alerte").hidden = !texte;
}

function afficher(donneesPage) {
  d = donneesPage;
  for (const id of ["contenu", "ages"]) $(id).hidden = false;
  etat.modele = (d.maille_fine.deterministes.find(m => !m.motif) ?? d.maille_fine.deterministes[0]).modele;
  $("methode").replaceChildren(...[...METHODE, ["Sources", `Ensembles ECMWF, AIFS et GEFS par Open-Meteo, runs des ${d.fenetre_jours} derniers jours. Maille fine : Météo-France. ${d.origine === "git_gele" ? "⎇ Copie git gelée." : "Magasin de données."}`]]
    .map(([t, x]) => h("div", {}, h("dt", {}, t), h("dd", {}, x))));
  $("run").addEventListener("change", () => { etat.fichier = $("run").value; chargerRun(); });
  $("variable").addEventListener("change", () => { etat.variable[etat.lieu] = $("variable").value; rendreRun(); });
  $("table-bloc").addEventListener("toggle", rendreTable);
  $("csv").addEventListener("click", exporter);
  etats(); choixDuRun(); reglages(); chargerRun(); rendreFine();
  surRedimension([$("contenu")], () => { dessinerRun(); dessinerFine(); });
}
setInterval(() => { if (d) etats(); }, 60000);
naviguer("modeles");
charger("donnees/modeles.json", SCHEMA, x => x.cycles?.length ? null : "Aucun run n’est disponible pour le moment.", afficher);
