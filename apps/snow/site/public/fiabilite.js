// Page Fiabilité. Affichage seul : écarts, biais, compositions, paliers et états viennent
// du JSON (apps/snow/site/fiabilite.py). Seule l'horloge est évaluée ici.
import {$, h, s, nb, ecart, liste, boutons, tableau, instant, depasse, enSommeil, age, naviguer, charger} from "./commun.js";
import {STYLE, axeDates, bande, cadre, cleTrait, courbes, echelle, poser, surRedimension} from "./graphes.js";

const SCHEMA = 1;
const TOUS = "tous";
// Case du tableau des runs : [classe, signe, légende]. Le signe double toujours la teinte.
const CASES = {
  complet: ["ok", "✓", "complet"],
  hors_cycle: ["ok", "✓*", "complet, à un cycle normalement court"],
  partiel: ["ko", "◐", "partiel"],
  manquant: ["ko", "✕", "manquant"],
  attente: ["attente", "…", "pas encore reçu"],
  non_attendu: ["", "·", "non attendu à ce cycle : normal"],
  hors_controle: ["", "—", "trop ancien pour être contrôlé"],
};
const MESURES = {
  dispersion: ["Dispersion des scénarios", "écart-type au sein d’un même modèle"],
  desaccord: ["Désaccord entre modèles", "écart entre leurs moyennes"],
  revision: ["Révision d’un run au suivant", "changement moyen de la prévision"],
};
let d = null;
const etat = {variable: 0, modele: TOUS, nombre: 8};

const c = () => d.convergence;
const variable = () => c().variables[etat.variable];
const runs = () => c().runs[etat.modele] ?? [];
const avecUnite = (x, dec = variable().decimales) => x === null || x === undefined ? "—" : `${nb(x, dec)}\u00a0${variable().unite}`;
const revise = x => x === null || x === undefined ? "—" : `${ecart(x, 2)}\u00a0${variable().unite}`;
const tranches = () => c().tranches_j.map((b, i, t) => i ? `De ${t[i - 1]} à ${b} jours` : `Moins de ${b} jours`);
const pluriel = (n, mot) => `${n} ${mot}${n > 1 ? "s" : ""}`;

/* Séries retenues : les N derniers runs du choix. `premier` = rang du plus ancien. */
function selection() {
  const n = Math.min(etat.nombre, runs().length), premier = runs().length - n;
  const compose = etat.modele === TOUS ? variable().tous.find(x => x.n === n) : null;
  const jeu = variable().jeux[etat.modele === TOUS ? compose?.jeu : etat.modele];
  return {n, premier, compose, jeu, series: jeu?.series.filter(x => x.run >= premier) ?? [],
    revisions: jeu?.revisions.filter(x => x.avant >= premier).reverse() ?? []};
}

/* ---------- Synthèse ---------- */
function synthese() {
  const {lignes, repere, tenue_j: tenue, modeles} = d.synthese, bornes = c().tranches_j;
  const deg = nb(repere, 0);
  $("verdict").textContent = !d.synthese.complet ? "Les données reçues ne suffisent pas à répondre pour toutes les échéances."
    : tenue === bornes.at(-1) ? `Pour la température en altitude, les écarts restent sous ${deg} °C sur toute la période.`
    : tenue ? `Pour la température en altitude, la prévision est assez resserrée jusqu’à ${tenue} jours. Au-delà, l’incertitude atteint ${deg} °C ou plus : assez pour changer la pluie en neige.`
    : `Pour la température en altitude, l’incertitude atteint déjà ${deg} °C à moins de ${bornes[0]} jours : assez pour changer la pluie en neige.`;
  const texte = x => x === null ? "—" : `${x.large ? "▲ " : ""}${x.mini === x.maxi ? "" : `${nb(x.mini, 1)} à `}${nb(x.maxi, 1)}\u00a0°C`;
  $("synthese").replaceChildren(tableau(["Température vers 1 500 m", ...tranches()], lignes.map(l =>
    [[h("span", {}, MESURES[l.code][0]), h("small", {}, MESURES[l.code][1])], ...l.cases.map(x => x?.large ? h("b", {}, texte(x)) : texte(x))])));
  $("synthese-note").textContent = `Du modèle le plus faible au plus élevé. ▲ : ${deg} °C ou plus, l’écart entre le seuil de neige au village et celui du sommet. `
    + "Une faible révision lointaine ne rassure pas : la moyenne des scénarios lisse les différences et bouge peu, même quand ils divergent."
    + (modeles.length ? ` Désaccord mesuré entre ${liste(modeles)}, seuls présents aux derniers cycles communs.`.replace(modeles.length === c().modeles.length ? /, seuls.*/ : /$^/, ".") : "");
}

function tuiles() {
  const {flux, manquants, en_attente: attente, attendus, jours, delai_h: delai, peremption_h: seuil} = d.controle;
  const recents = flux.filter(f => f.date && !depasse(f.perime_le)).length, ajour = flux.filter(f => f.publication !== "en retard").length;
  const partiels = flux.filter(f => f.completude !== "complet").length;
  const tuile = (titre, gros, suite) => h("div", {class: "tuile"}, h("h3", {}, titre), h("p", {class: "gros"}, gros), h("p", {class: "discret"}, suite));
  $("tuiles").replaceChildren(
    tuile("Flux récents", `${recents} sur ${flux.length}`, `Dernier run parti il y a moins de ${seuil} h. ${ajour} sur ${flux.length} ${ajour > 1 ? "ont" : "a"} déjà le tout dernier cycle, compté ${delai} h après son départ ; la parution prend souvent plus longtemps.`),
    tuile("Derniers runs partiels", String(partiels), partiels ? "Au moins un flux ne couvre pas tout l’horizon : voir le tableau des flux." : "Les derniers runs reçus couvrent tout l’horizon."),
    tuile(`Cycles manquants en ${jours} jours`, `${manquants + attente} sur ${attendus}`, `${pluriel(manquants, "cycle")} jamais reçu${manquants > 1 ? "s" : ""}, ${attente} peut-être en cours de parution. La prévision utilise le run reçu le plus récent ; ce sont surtout les comparaisons entre runs qui y perdent.`));
}

/* ---------- Convergence ---------- */
function reglages() {
  $("variable").value = etat.variable;
  boutons("modeles", [[TOUS, "Tous modèles"], ...c().modeles.map(m => [m, m])], etat.modele, code => { etat.modele = code; rendre(); });
  const maxi = Math.max(2, Math.min(c().runs_max, runs().length));
  $("nombre").max = maxi;
  $("nombre").value = Math.min(etat.nombre, maxi);
  $("nombre-lu").textContent = $("nombre").value;
}

/* Pourquoi rien ne s'affiche, et le réglage voisin qui fonctionne. */
function vide({n, compose}) {
  const v = variable(), fournis = c().modeles.filter(m => v.jeux[m]);
  const bouton = (texte, agir) => { const b = h("button", {type: "button"}, texte); b.addEventListener("click", () => { agir(); rendre(); $("nombre").focus(); }); return b; };
  if (etat.modele !== TOUS && fournis.length) return [h("p", {}, `— ${etat.modele} ne fournit pas « ${v.nom} » dans ses moyennes de run. C’est normal, ce n’est pas une panne.`),
    bouton(`Voir ${fournis[0]}`, () => { etat.modele = fournis[0]; })];
  if (etat.modele === TOUS && fournis.length === 1) return [h("p", {}, `— Seul ${fournis[0]} fournit « ${v.nom} » : aucune comparaison entre modèles n’est possible. C’est normal, ce n’est pas une panne.`),
    bouton(`Voir ${fournis[0]}`, () => { etat.modele = fournis[0]; })];
  const possible = v.tous.findLast(x => x.jeu);
  if (etat.modele === TOUS && compose && possible) return [h("p", {}, `Sur ${n} runs, ${compose.modeles.length ? `seul ${compose.modeles[0]} est présent à chaque fois` : "aucun modèle n’est présent à chaque fois"} : il en faut deux pour une moyenne comparable.`),
    bouton(`Comparer ${possible.n} runs`, () => { etat.nombre = possible.n; })];
  return [h("p", {}, "Historique insuffisant pour comparer des runs.")];
}

function rendre() {
  reglages();
  const v = variable(), x = selection(), {n, premier, compose, jeu, series} = x, liste_runs = runs().slice(premier);
  const lisible = series.length > 1;
  $("convergence-corps").hidden = !lisible;
  $("convergence-vide").hidden = lisible;
  $("selection").textContent = liste_runs.length ? `${pluriel(n, "run")}, du ${liste_runs[0].cycle} au ${liste_runs.at(-1).cycle}. Le plus récent est parti ${age(liste_runs.at(-1).date)}.` : "";
  if (!lisible) return $("convergence-vide").replaceChildren(...vide(x));
  $("titre-runs").textContent = `${v.nom} (${v.unite}), ${etat.modele === TOUS ? `moyenne de ${liste(compose.modeles)}` : etat.modele}`;
  $("variable-note").textContent = v.note;
  const [classe] = style(), dernier = runs()[series.at(-1).run], courts = liste_runs.filter(r => r.hors_cycle);
  $("runs-cles").replaceChildren(cleTrait(classe, null, `Run ${dernier.cycle}`, ", le plus récent"), cleTrait(classe, "7 4", "Run précédent", ""),
    cleTrait(`${classe} pale`, null, "Runs plus anciens", ", de plus en plus pâles"),
    jeu.bande ? h("span", {class: `cle bande-run ${classe}`}, etat.modele === TOUS ? "Du modèle le plus bas au plus haut, run récent" : "± 1 écart-type entre scénarios, run récent") : "",
    h("span", {class: "cle present"}, "Maintenant"));
  const absents = compose ? c().modeles.filter(m => !compose.modeles.includes(m)) : [];
  $("reserves").replaceChildren(...[
    compose && `Chaque modèle compte autant. Seules les heures fournies par ${liste(compose.modeles)} à la fois sont gardées, pour que la courbe ne bouge pas quand un modèle manque.`,
    absents.length && `Sans ${liste(absents)} : au moins un des ${n} runs manque pour ${absents.length > 1 ? "ces modèles" : "ce modèle"}.`,
    series.length < n && `${series.length} runs sur ${n} contiennent cette variable.`,
    !jeu.bande && "La dispersion entre scénarios n’est pas fournie pour cette variable.",
    courts.length && `${pluriel(courts.length, "run")} sur ${n} : départ à 06Z ou 18Z, où ${etat.modele} s’arrête normalement vers 6 jours. Au-delà, la courbe peut reprendre la fin d’un cycle antérieur.`,
  ].filter(Boolean).map(t => h("li", {}, t)));
  $("carte-corps").hidden = !x.revisions.length;
  $("carte-vide").hidden = x.revisions.length > 0;
  legendeCarte();
  const nom = i => runs()[i].cycle;
  $("revisions").replaceChildren(tableau(["Du run au run", "Écart entre les départs", "Écart moyen absolu", "Biais moyen", "Heures comparées"],
    x.revisions.map(r => [`${nom(r.avant)} → ${nom(r.apres)}`, `${r.intervalle_h} h`, avecUnite(r.ecart, 2), revise(r.biais), r.echeances])));
  stabilite();
  dessiner();
  tableCarte();
}

const style = () => etat.modele === TOUS ? ["precip", null] : STYLE[etat.modele];

function stabilite() {
  const v = variable(), lignes = c().modeles.map(m => [m, v.jeux[m]]);
  $("stabilite-note").textContent = `Écart moyen entre deux runs successifs, selon l’avance de l’échéance sur le départ du run. Jusqu’à ${c().runs_max} derniers runs, quel que soit le nombre choisi plus haut. Un modèle dont les runs sont plus espacés change davantage de l’un à l’autre : à lire avec la dernière colonne.`;
  $("stabilite").replaceChildren(tableau(["Modèle", ...tranches(), "Runs", "Intervalle moyen"], lignes.map(([m, j]) =>
    j?.stabilite ? [m, ...j.stabilite.map(x => avecUnite(x, 2)), j.series.length, `${nb(j.intervalle_h, 1)} h`] : [m, ...c().tranches_j.map(() => "—"), "—", "—"])));
}

function dessinerRuns() {
  const {jeu, series} = selection(), boite = $("runs"), [classe] = style();
  const b = jeu.bande, tout = b ? [...series, b.bas, b.haut] : series;
  const debut = Math.min(...tout.map(x => x.debut)), fin = Math.max(...tout.map(x => x.debut + x.valeurs.length));
  const heures = c().heures.slice(debut, fin), n = heures.length;
  const aligner = x => { const t = Array(n).fill(null); x.valeurs.forEach((v, i) => { t[x.debut - debut + i] = v; }); return t; };
  const valeurs = series.map(aligner), bas = b && aligner(b.bas), haut = b && aligner(b.haut);
  const lues = [...valeurs, bas ?? [], haut ?? []].flat().filter(v => v !== null);
  const e = echelle(Math.max(...lues), 5, Math.min(...lues));
  const g = cadre(boite, {gauche: 50, ...e, texte: t => nb(t, Number.isInteger(e.pas) ? 0 : 1)});
  if (!g) return;
  const x = i => g.gauche + i * g.largeur / Math.max(1, n - 1), N = series.length;
  axeDates(g, heures, x);
  if (b) bande(g, bas, haut, x, `eventail b2 ${classe}`);
  const ecoule = (Date.now() - Date.parse(heures[0])) / 3600000;
  if (ecoule > 0 && ecoule < n - 1) g.svg.append(s("line", {class: "maintenant", x1: x(ecoule), x2: x(ecoule), y1: g.haut, y2: g.sol}));
  courbes(g, valeurs.map((v, i) => ({classe: i < N - 2 ? `${classe} ancien` : classe, tirets: i === N - 2 ? "7 4" : null, nom: "", valeurs: v,
    opacite: i >= N - 2 ? 1 : .25 + .45 * (i + 1) / N})), x);
  poser(boite, g, {nom: `${variable().nom}, ${N} derniers runs`, n, x, lire: i => ({titre: instant(heures[i]),
    lignes: series.map((r, k) => ({classe, valeur: avecUnite(valeurs[k][i]), nom: runs()[r.run].cycle})).filter(l => l.valeur !== "—").reverse(),
    pied: b && bas[i] !== null ? `${etat.modele === TOUS ? "Entre modèles" : "± 1 écart-type"}, run récent : ${nb(bas[i], variable().decimales)} à ${avecUnite(haut[i])}.` : null})});
}

/* Palier signé d'une révision, de −4 à 4 : bornes fournies par le JSON. */
const palier = v => Math.sign(v) * variable().paliers.filter(p => Math.abs(v) >= p).length;

function legendeCarte() {
  const {paliers, unite} = variable(), [a, , , z] = paliers;
  const cases = [-4, -3, -2, -1, 0, 1, 2, 3, 4].map(k => s("svg", {class: `r${k < 0 ? "m" : "p"}${Math.abs(k)}`, viewBox: "0 0 14 14", "aria-hidden": "true"}, s("rect", {width: 14, height: 14, rx: 2})));
  $("carte-cles").replaceChildren(h("span", {class: "echelle"}, "Baisse ", cases, " Hausse"),
    h("span", {}, `Teintes à ${paliers.map(p => nb(p, Number.isInteger(p) ? 0 : 1)).join(", ")} ${unite}. Pâle : moins de ${nb(a, Number.isInteger(a) ? 0 : 1)} ${unite}. La plus vive : ${nb(z, 0)} ${unite} ou plus.`),
    h("span", {}, "Les signes + et − marquent les révisions à partir du deuxième palier, si la place le permet."));
}

function dessinerCarte() {
  const {jeu, revisions} = selection(), boite = $("carte"), t = jeu.echeances, n = t.length, m = revisions.length, haut = 22;
  if (!m) return;
  boite.style.height = `${m * haut + 34}px`;
  const g = cadre(boite, {gauche: 66, droite: 2, haut: 4, bas: 30});
  if (!g) return;
  const large = g.largeur / n, x = i => g.gauche + (i + .5) * large, y = k => g.haut + (k + .5) * haut, jeuCase = large > 6 ? 1 : 0;
  revisions.forEach((r, k) => {
    g.svg.append(s("text", {class: "fort", x: g.gauche - 6, y: y(k) + 4, "text-anchor": "end"}, runs()[r.apres].cycle));
    r.carte.forEach((v, i) => {
      if (v === null) return;
      const p = palier(v), dessus = Math.abs(p) >= 2 && large >= 9;
      g.svg.append(s("rect", {class: `r${p < 0 ? "m" : "p"}${Math.abs(p)}`, x: x(i) - large / 2, y: y(k) - haut / 2, width: large - jeuCase, height: haut - 1}));
      if (dessus) g.svg.append(s("text", {class: `marque n${Math.abs(p)}`, x: x(i) - jeuCase / 2, y: y(k) + 4, "text-anchor": "middle"}, p < 0 ? "−" : "+"));
    });
  });
  axeDates(g, t, i => x(i) - large / 2, 4);
  poser(boite, g, {nom: `Révisions de ${variable().nom}, par échéance et par run`, n, x, rangs: {n: m, y, haut, large},
    lire: (i, k) => ({titre: `Échéance ${instant(t[i])}`, lignes: [{classe: "precip", valeur: revise(revisions[k].carte[i]), nom: `au run ${runs()[revisions[k].apres].cycle}`}],
      pied: revisions[k].carte[i] === null ? "Échéance absente de l’un des deux runs." : `Par rapport au run ${runs()[revisions[k].avant].cycle}. Moyenne de 6 h.`})});
}

function tableCarte() {
  const ouvert = $("carte-bloc").open, {jeu, revisions} = selection();
  $("carte-table").hidden = !ouvert;
  $("carte-table").replaceChildren(ouvert && jeu ? tableau([`Échéance (${variable().unite})`, ...revisions.map(r => `Run ${runs()[r.apres].cycle}`)],
    jeu.echeances.map((t, i) => [instant(t), ...revisions.map(r => ecart(r.carte[i], 2))])) : "");
}

function dessiner() {
  if (selection().series.length < 2) return;
  dessinerRuns();
  dessinerCarte();
}

/* ---------- Contrôle ---------- */
function controle() {
  const {flux, colonnes, lignes, anomalies, attendus, manquants, en_attente: attente, jours, delai_h: delai, trou_h: trou, peremption_h: seuil} = d.controle;
  const statut = f => !f.date ? "✕ Aucun run" : f.publication !== "en retard" ? "✓ À jour" : depasse(f.perime_le) ? "⌛ En retard" : `… ${f.attendu} attendu`;
  $("flux").replaceChildren(tableau(["Modèle et flux", "Dernier run", "Portée", "Complétude", "Contenu", "Dernier cycle attendu", "Publication"], flux.map(f =>
    [`${f.modele}, ${f.flux}`, f.date ? `${f.cycle}, ${age(f.date)}` : "—", f.date ? `${f.portee_h} h` : "—", f.completude === "complet" ? "✓ Complet" : `◐ ${f.completude === "absent" ? "Absent" : "Partiel"}`,
      f.fraicheur === "renouvelé" ? "Renouvelé" : f.fraicheur === "n/d" ? "—" : f.fraicheur.replace(/^./, x => x.toUpperCase()), f.attendu ?? "—", statut(f)])));
  $("flux-note").textContent = `Un cycle est compté comme attendu ${delai} h après son départ, un délai souvent trop court : « … » signale donc un cycle simplement en route. « ⌛ En retard » : dernier run parti depuis plus de ${seuil} h. `
    + "Contenu renouvelé : les valeurs diffèrent vraiment de celles du run précédent.";
  $("completude-note").textContent = `Chaque case donne la portée du run en jours, c’est-à-dire la dernière échéance atteinte sans trou de plus de ${trou} h.`;
  $("completude").replaceChildren(h("table", {class: "etats"},
    h("thead", {}, h("tr", {}, h("th", {scope: "col"}, "Cycle"), colonnes.map(x => h("th", {scope: "col"}, x.modele, h("small", {}, x.flux))))),
    h("tbody", {}, lignes.map(l => h("tr", {}, h("th", {scope: "row"}, l.cycle), l.cases.map(([code, portee]) =>
      h("td", {class: CASES[code][0]}, h("span", {"aria-hidden": "true"}, CASES[code][1]), h("span", {class: "lu"}, CASES[code][2]), portee ? ` ${portee} j` : "")))))));
  const presents = new Set(lignes.flatMap(l => l.cases.map(x => x[0])));
  $("completude-cles").replaceChildren(...Object.entries(CASES).filter(([k]) => presents.has(k)).map(([, [, signe, nom]]) => h("span", {}, h("b", {}, signe), ` ${nom}`)));
  $("completude-reserve").textContent = presents.has("hors_cycle") ? "* À 06Z et 18Z, ECMWF s’arrête normalement vers 6 jours. Un run affiché complet à ces cycles peut contenir, au-delà, la fin d’un cycle antérieur : la portée affichée est celle des valeurs reçues, pas une preuve de renouvellement." : "";
  const autres = anomalies.length - manquants - attente;
  $("anomalies-bilan").textContent = !anomalies.length ? "Aucun cycle attendu ne manque."
    : `${manquants + attente} cycles attendus manquent sur ${attendus} depuis ${jours} jours : ${manquants} jamais reçus, ${attente} peut-être en cours de parution.${autres ? ` ${pluriel(autres, "cycle")} hors horaires prévus.` : ""} Un cycle ECMWF absent à 06Z ou 18Z n’est pas compté : c’est normal.`;
  $("anomalies-bloc").hidden = !anomalies.length;
  $("anomalies").replaceChildren(tableau(["Cycle", "Modèle et flux", "Type", "Détail"], anomalies.map(a => [a.cycle, `${a.modele}, ${a.flux}`, a.type, a.detail])));
}

/* ---------- Pilotage ---------- */
const METHODE = [
  ["Moyenne de run", "Chaque run est résumé par la moyenne de ses scénarios, conservée plus longtemps que les scénarios eux-mêmes. Une moyenne est plus lisse que n’importe quel scénario."],
  ["Écart-type", "Environ deux scénarios sur trois tombent dans la bande de ± 1 écart-type, s’ils se répartissent régulièrement autour de la moyenne."],
  ["Tous modèles", "Moyenne à poids égal des modèles présents à tous les runs choisis. Plus on compare de runs, plus il est probable qu’un modèle manque à l’un d’eux et sorte de la moyenne."],
  ["Heures communes", "Deux runs ne sont comparés que sur les heures fournies par les deux. Sinon la fin d’un run plus court passerait pour un changement de prévision."],
  ["Runs successifs", "Deux runs qui se suivent dans la liste peuvent être séparés de 6 à plus de 24 h si un cycle manque. Une révision après un long intervalle est naturellement plus grande."],
  ["Cycles", "06Z désigne un départ à 6 h UTC, soit 7 h à Paris en hiver et 8 h en été. Un run paraît plusieurs heures après son départ."],
];

function etats() {
  const vieux = depasse(d.perime_le);
  $("age-export").textContent = `${age(d.genere_le)} (${instant(d.genere_le)})`;
  $("age-export").className = vieux ? "vieux" : "";
  const texte = enSommeil(d) ?? (vieux ? `Cette page n’a pas été mise à jour depuis plus de ${d.alerte_h} heures. Des runs plus récents existent sans doute.` : "");
  if ($("alerte").textContent !== texte) $("alerte").textContent = texte;
  $("alerte").hidden = !texte;
}

function afficher(donneesPage) {
  d = donneesPage;
  for (const id of ["contenu", "ages"]) $(id).hidden = false;
  Object.assign(etat, {modele: d.defaut.modele, nombre: d.defaut.runs});
  $("variable").replaceChildren(...c().variables.map((v, i) => h("option", {value: i}, v.nom)));
  $("methode").replaceChildren(...[...METHODE, ["Sources", `Moyennes et scénarios ECMWF, AIFS et GEFS par Open-Meteo, au point du village. ${d.origine === "git_gele" ? "⎇ Copie git gelée." : "Magasin de données."}`]]
    .map(([t, x]) => h("div", {}, h("dt", {}, t), h("dd", {}, x))));
  $("variable").addEventListener("change", () => { etat.variable = Number($("variable").value); rendre(); });
  $("nombre").addEventListener("input", () => { etat.nombre = Number($("nombre").value); rendre(); });
  $("carte-bloc").addEventListener("toggle", tableCarte);
  etats(); synthese(); tuiles(); rendre(); controle();
  surRedimension([$("contenu")], dessiner);
}
setInterval(() => { if (d) etats(); }, 60000);
naviguer("fiabilite");
charger("donnees/fiabilite.json", SCHEMA, x => x.convergence?.variables?.length ? null : "Aucun run n’est disponible pour le moment.", afficher);
