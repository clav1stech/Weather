// Affichage seul : probabilités, paliers, catégories et états viennent du JSON
// (apps/snow/site/export_json.py). Seule l'horloge est évaluée ici.
"use strict";
const SCHEMA = 1;
const TIRETS = {neige: "", neigeux: "", pluvieux: "2 4", mixte: "10 4", sec: "6 4", precip: "1 3"};
const $ = id => document.getElementById(id);
const NS = "http://www.w3.org/2000/svg";
const etat = {site: null, date: null, horizon: 7, edition: null, masques: new Set()};
let bulletin = null;

function noeud(el, attrs, enfants) {
  for (const [k, v] of Object.entries(attrs || {})) if (v !== null && v !== undefined) el.setAttribute(k, v);
  el.append(...enfants.flat(Infinity).filter(x => x !== null && x !== undefined));
  return el;
}
const h = (nom, attrs, ...enfants) => noeud(document.createElement(nom), attrs, enfants);
const s = (nom, attrs, ...enfants) => noeud(document.createElementNS(NS, nom), attrs, enfants);

const pct = n => n === null || n === undefined ? "—" : `${n}\u00a0%`;
const signe = n => n > 0 ? `+${n}` : n < 0 ? `−${-n}` : "0";
const majuscule = t => t.charAt(0).toUpperCase() + t.slice(1);
const format = opts => { const f = new Intl.DateTimeFormat("fr-FR", {timeZone: "Europe/Paris", ...opts}); return iso => f.format(new Date(iso)); };
const instant = format({day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit"});
const jourMois = format({day: "2-digit", month: "2-digit"});
const depasse = iso => iso !== null && Date.now() > Date.parse(iso);

function age(iso) {
  const min = Math.max(0, Math.floor((Date.now() - Date.parse(iso)) / 60000));
  if (min < 1) return "à l’instant";
  if (min < 60) return `il y a ${min} min`;
  if (min < 48 * 60) return `il y a ${Math.floor(min / 60)} h`;
  return `il y a ${Math.floor(min / 1440)} jours`;
}

const site = () => bulletin.sites.find(x => x.code === etat.site);
const jours = () => site().jours.slice(0, etat.horizon);
const jour = () => site().jours.find(j => j.date === etat.date);
const bloc = code => bulletin.blocs.find(b => b.code === code);

function etats(ligne, code) {
  const out = [];
  if (ligne.disponibilite !== "ok") out.push(["◐", `${ligne.disponibilite} : ${ligne.motif}`, ligne.disponibilite === "partiel"]);
  if (ligne.fraicheur !== null && (ligne.fraicheur === "périmée" || depasse(bloc(code).perime_le))) out.push(["⌛", "périmée", true]);
  if (ligne.origine === "git_gele") out.push(["⎇", "git gelé", true]);
  return {texte: out.map(e => e[1]).join(", "), glyphes: out.filter(e => e[2]).map(e => e[0]).join(" ")};
}

/* ---------- Fraîcheur ---------- */
function rendreAges() {
  const ens = bloc("ensemble");
  const vieux = depasse(bulletin.perime_le), sourcesVieilles = depasse(ens.perime_le);
  $("age-export").textContent = `${age(bulletin.genere_le)} (${instant(bulletin.genere_le)})`;
  $("age-export").className = vieux ? "vieux" : "";
  $("age-sources").textContent = `run ${age(ens.plus_ancienne)} (${instant(ens.plus_ancienne)})`;
  $("age-sources").className = sourcesVieilles ? "vieux" : "";
  const textes = [];
  if (vieux) textes.push(`Ce bulletin n’a pas été mis à jour depuis plus de ${bulletin.alerte_h} heures. Il peut ne plus refléter les dernières prévisions.`);
  if (sourcesVieilles) textes.push(`Les prévisions sources sont périmées : leur run le plus ancien dépasse ${ens.seuil_h} heures.`);
  const texte = textes.join(" ");
  // Réécrire un texte identique ferait répéter l'alerte par les lecteurs d'écran.
  if ($("alerte").textContent !== texte) $("alerte").textContent = texte;
  $("alerte").hidden = !texte;
}

/* ---------- Jour choisi ---------- */
function rendreUne() {
  const j = jour(), ens = bloc("ensemble");
  $("une-date").textContent = `${majuscule(j.long)}, ${site().nom}`;
  $("une-titre").textContent = majuscule(j.scenario);
  const reserves = site().evenements.map(e => etats(j.valeurs[e.code], "ensemble").texte);
  const commune = reserves.every(t => t === reserves[0]) ? reserves[0] : "";
  $("une-etat").textContent = `Runs : ${ens.sources.map(x => `${x.modele} ${instant(x.date)}`).join(", ")}. `
    + (ens.origine === "git_gele" ? "⎇ Copie git gelée." : "Magasin de données.")
    + (commune ? ` ${majuscule(commune)}.` : "");
  $("chiffres").replaceChildren(...site().evenements.map((e, i) => {
    const v = j.valeurs[e.code], t = commune ? "" : reserves[i];
    return h("div", {class: e.code, title: v.detail}, h("dt", {}, e.libelle),
      h("dd", {class: "valeur"}, pct(v.pct)), h("dd", {class: "discret"}, e.definition),
      t ? h("dd", {}, t) : null);
  }));
  const ligne = (l, code, nom, valeur) => {
    const t = etats(l, code).texte;
    return h("li", {}, h("span", {}, `${nom}, ${l.court} ${l.seuil}`), h("b", {}, valeur),
      h("span", {class: "discret"}, [l.fenetre, l.detail, t].filter(Boolean).join(", ")));
  };
  const fine = j.maille_fine.map(l => ligne(l, "maille_fine", "Maille fine",
    l.pct === null ? "—" : `${l.membres_oui}/${l.membres_classables} modèles`));
  const reg = j.regional.map(l => ligne(l, "regional", "Météo-France", pct(l.pct)));
  const rien = t => h("li", {class: "discret"}, t);
  $("autres").replaceChildren(h("ul", {class: "autres"},
    fine.length ? fine : rien("Maille fine : hors couverture pour ce jour."),
    reg.length ? reg : rien("Ensembles Météo-France : aucun cumul de 24 heures ne se termine ce jour-là.")));
  $("lecture").replaceChildren(...site().evenements.map(e =>
    h("li", {}, `${e.libelle} (${e.definition}) : ${pct(j.valeurs[e.code].pct)}, ${j.valeurs[e.code].fenetre}. `
      + (j.valeurs[e.code].detail ? `Membres « oui » sur classables : ${j.valeurs[e.code].detail}.` : "Aucun membre classable."))));
}

/* ---------- Calendrier ---------- */
function rendreJours() {
  const [principal, ...autres] = site().evenements;
  $("jours-legende").textContent = `${principal.libelle}, ${principal.definition}. Le remplissage de la case suit la probabilité, pas la hauteur de neige.`;
  $("jours").style.setProperty("--n", etat.horizon);
  $("jours").replaceChildren(...jours().map(j => {
    const v = j.valeurs[principal.code], e = etats(v, "ensemble");
    const nom = `${j.long}, ` + site().evenements.map(x => `${x.court} ${j.valeurs[x.code].pct === null ? "sans donnée" : pct(j.valeurs[x.code].pct)}`).join(", ") + (e.texte ? `, ${e.texte}` : "");
    const b = h("button", {type: "button", class: "jour", "data-date": j.date, "data-niveau": v.niveau,
      "aria-pressed": j.date === etat.date, "aria-label": nom, title: e.texte || null},
      h("span", {class: "date"}, j.abrege, " ", h("b", {}, j.quantieme)),
      h("span", {class: "principal"}, pct(v.pct)),
      // Les précipitations (proches du complément de « sec ») se lisent dans le tableau.
      autres.filter(x => x.trace).map(x => h("span", {class: `jour-autres ${x.code}`}, `${x.court} `, h("b", {}, pct(j.valeurs[x.code].pct)))),
      e.glyphes ? h("span", {class: "drapeau"}, e.glyphes) : null);
    b.style.setProperty("--p", v.pct ?? 0);
    return b;
  }));
  const actif = j => j.date === etat.date ? "actif" : null;
  $("tableau").replaceChildren(h("table", {},
    h("thead", {}, h("tr", {}, h("th", {scope: "col"}, "Événement"), jours().map(j => h("th", {scope: "col", class: actif(j)}, `${j.abrege} ${j.quantieme}`)))),
    h("tbody", {}, site().evenements.map(e => h("tr", {}, h("th", {scope: "row", class: e.code}, e.libelle),
      jours().map(j => h("td", {class: actif(j)}, pct(j.valeurs[e.code].pct))))))));
}

/* ---------- Évolution par édition ---------- */
function editions() {
  const dates = new Set(Object.values(jour().revisions.series).flat().map(p => p.e));
  return [...dates].sort((a, b) => Date.parse(a) - Date.parse(b));
}
// Une seule valeur ne fait pas une évolution : même règle que la page Streamlit.
const tracables = () => site().evenements.filter(e => (jour().revisions.series[e.code] || []).filter(p => p.pct !== null).length >= 2);

function rendreRevisions() {
  const r = jour().revisions, liste = editions();
  $("rev").hidden = r.motif !== null;
  $("rev-vide").hidden = r.motif === null;
  $("rev-vide").textContent = r.motif || "";
  $("rev-legende").textContent = r.motif ? majuscule(jour().long) : `${majuscule(jour().long)}, ${liste.length} éditions pour cette même journée`;
  const court = site().evenements[0].court;
  $("ecart").textContent = r.delta === null ? "" : `${majuscule(court)} ${signe(r.delta)} pts`;
  $("ecart").title = "Dernière édition comparée à la précédente";
  if (r.motif) return;
  if (!liste.includes(etat.edition)) etat.edition = liste.at(-1);
  $("legende").replaceChildren(...tracables().map(e => h("button", {type: "button", class: e.code, "data-courbe": e.code, "aria-pressed": !etat.masques.has(e.code)},
    s("svg", {viewBox: "0 0 22 8", "aria-hidden": "true"}, s("path", {class: "courbe", d: "M0 4H22", "stroke-dasharray": TIRETS[e.code]})), e.libelle)));
  $("edition").max = liste.length - 1;
  tracer();
}

function tracer() {
  if (!bulletin || jour().revisions.motif) return;
  const boite = $("graphe").getBoundingClientRect(), W = boite.width, H = boite.height;
  if (!W) return;
  const liste = editions(), G = 40, D = 12, haut = 8, bas = H - 22;
  const x = i => liste.length < 2 ? G : G + i * (W - G - D) / (liste.length - 1), y = v => bas - v * (bas - haut);
  const svg = s("svg", {role: "img", "aria-label": "Probabilités au fil des éditions, détaillées sous le curseur"});
  for (const v of [0, .25, .5, .75, 1])
    svg.append(s("line", {class: "grille", x1: G, x2: W - D, y1: y(v), y2: y(v)}), s("text", {x: G - 7, y: y(v) + 4, "text-anchor": "end"}, pct(v * 100)));
  let dernier = -Infinity;
  liste.forEach((e, i) => {
    if ((i && jourMois(e) === jourMois(liste[i - 1])) || x(i) - dernier < 44 || x(i) > W - 28) return;
    dernier = x(i);
    svg.append(s("text", {x: x(i), y: H - 5, "text-anchor": "middle"}, jourMois(e)));
  });
  const choisi = liste.indexOf(etat.edition);
  svg.append(s("line", {class: "repere", x1: x(choisi), x2: x(choisi), y1: haut, y2: bas}));
  for (const e of tracables().filter(e => !etat.masques.has(e.code))) {
    let d = "", leve = true;
    const points = [];
    for (const p of jour().revisions.series[e.code]) {
      if (p.proba === null) { leve = true; continue; }
      const i = liste.indexOf(p.e), px = x(i), py = y(p.proba), r = i === choisi ? 5 : 2.6;
      d += `${leve ? "M" : "L"}${px.toFixed(1)} ${py.toFixed(1)}`;
      leve = false;
      const classe = `point${p.disponibilite === "partiel" ? " partiel" : ""}`;
      points.push(p.modeles_changes
        ? s("path", {class: classe, d: `M${px} ${py - r - 1.5}l${r + 1.5} ${r + 1.5}l${-r - 1.5} ${r + 1.5}l${-r - 1.5} ${-r - 1.5}z`})
        : s("circle", {class: classe, cx: px, cy: py, r}));
    }
    svg.append(s("g", {class: e.code}, s("path", {class: "courbe", d, "stroke-dasharray": TIRETS[e.code]}), points));
  }
  svg.addEventListener("click", ev => {
    const i = Math.round((ev.clientX - svg.getBoundingClientRect().left - G) / ((W - G - D) / Math.max(1, liste.length - 1)));
    choisirEdition(Math.max(0, Math.min(liste.length - 1, i)));
  });
  $("graphe").replaceChildren(svg);

  // Le curseur (poignée de 16 px) reste aligné sur les points du graphique.
  Object.assign($("edition").style, {marginLeft: `${G - 8}px`, width: `${W - G - D + 16}px`});
  $("edition").value = choisi;
  const lus = site().evenements.map(e => [e, (jour().revisions.series[e.code] || []).find(p => p.e === etat.edition)]);
  $("edition").setAttribute("aria-valuetext", `${instant(etat.edition)}, ` + lus.map(([e, p]) => `${e.court} ${pct(p?.pct)}`).join(", "));
  const reserves = [...new Set(lus.map(([, p]) => p && p.disponibilite !== "ok" ? `${p.disponibilite} : ${p.motif}` : null).filter(Boolean))];
  if (lus.some(([, p]) => p?.modeles_changes)) reserves.push("modèles changés depuis l’édition précédente");
  $("edition-detail").replaceChildren(
    h("b", {}, `Édition du ${instant(etat.edition)}`),
    h("ul", {}, lus.map(([e, p]) => h("li", {class: e.code, title: p?.detail}, `${e.court} `, h("b", {}, pct(p?.pct)),
      p && p.delta !== null ? ` (${signe(p.delta)} pts)` : ""))),
    h("p", {class: "discret petit"}, `Runs : ${site().editions[etat.edition]}${reserves.length ? `. ${majuscule(reserves.join(", "))}` : ""}`));
}
function choisirEdition(i) { etat.edition = editions()[i]; tracer(); }

/* ---------- Altitude et sources ---------- */
function rendreCoupe() {
  const c = bulletin.coupe.jours[etat.date];
  $("coupe-legende").textContent = `${majuscule(jour().long)}, scénario à maille fine`;
  if (!c) { $("coupe").replaceChildren(h("p", {class: "vide"}, bulletin.coupe.motif)); return; }
  $("coupe").replaceChildren(
    h("table", {class: "coupe"},
      h("thead", {}, h("tr", {}, h("th", {scope: "col"}, "Altitude"), c.colonnes.map(t => h("th", {scope: "col"}, t)))),
      h("tbody", {}, c.lignes.map(l => h("tr", {}, h("th", {scope: "row"}, l.altitude),
        l.cellules.map(x => h("td", {class: x.phase?.toLowerCase(), title: x.aide}, x.phase ?? "—")))))),
    h("details", {}, h("summary", {}, "Quantités par créneau"), c.lignes.map(l => [h("p", {}, h("b", {}, l.altitude)),
      h("ul", {}, l.cellules.map(x => h("li", {}, x.aide)))])),
    h("p", {class: "discret petit"}, "Créneaux de 6 heures. Mixte : neige et pluie dans le même créneau. Tiret : hors de la fenêtre glissante de 48 heures."));
}
function rendreSources() {
  const lignes = bulletin.blocs.flatMap(b => b.sources.length
    ? b.sources.map(x => [b.nom, x.modele, b.nature, x.date, `${x.origine === "git_gele" ? "⎇ git gelé" : "magasin"}${depasse(b.perime_le) ? ", ⌛ périmée" : ""}`])
    : [[b.nom, "—", "—", null, "aucune donnée"]]);
  lignes.push(...bulletin.coupe.sources.map(x => ["Coupe par altitude", x.modele, "run", x.date, "—"]));
  $("sources-table").replaceChildren(h("table", {},
    h("thead", {}, h("tr", {}, ["Famille", "Modèle", "Date de", "Heure de Paris", "Âge", "État"].map(t => h("th", {scope: "col"}, t)))),
    h("tbody", {}, lignes.map(([f, m, n, d, e]) => h("tr", {}, h("th", {scope: "row"}, f), [m, n, d ? instant(d) : "—", d ? age(d) : "—", e].map(t => h("td", {}, t)))))));
}

/* ---------- Pilotage ---------- */
function rendre() {
  if (!jours().some(j => j.date === etat.date)) etat.date = jours()[0].date;
  $("sites").replaceChildren(...bulletin.sites.map(x => h("button", {type: "button", "data-site": x.code, "aria-pressed": x.code === etat.site}, x.libelle)));
  document.querySelectorAll("[data-horizon]").forEach(b => b.setAttribute("aria-pressed", Number(b.dataset.horizon) === etat.horizon));
  rendreAges(); rendreUne(); rendreJours(); rendreRevisions(); rendreCoupe(); rendreSources();
}
document.addEventListener("click", ev => {
  const b = ev.target.closest("button");
  if (!b) return;
  const {site: code, horizon, date, courbe} = b.dataset;
  let cible = null;
  if (code) { etat.site = code; etat.edition = null; cible = `[data-site="${code}"]`; }
  else if (horizon) etat.horizon = Number(horizon);
  else if (date) { etat.date = date; etat.edition = null; cible = `[data-date="${date}"]`; }
  else if (courbe) { if (!etat.masques.delete(courbe)) etat.masques.add(courbe); cible = `[data-courbe="${courbe}"]`; }
  else return;
  const defilement = $("jours").scrollLeft;
  rendre();
  $("jours").scrollLeft = defilement;
  if (cible) document.querySelector(cible).focus({preventScroll: true});
});
$("edition").addEventListener("input", ev => choisirEdition(Number(ev.target.value)));
new ResizeObserver(tracer).observe($("graphe"));
setInterval(() => { if (bulletin) { rendreAges(); rendreSources(); } }, 60000);

function erreur(texte) {
  const b = h("button", {type: "button"}, "Réessayer");
  b.addEventListener("click", charger);
  $("message").replaceChildren(h("p", {}, texte), b);
}
async function charger() {
  $("message").textContent = "Chargement du bulletin…";
  let d;
  try {
    const rep = await fetch("donnees/bulletin.json", {cache: "no-cache"});
    if (!rep.ok) throw new Error(`HTTP ${rep.status}`);
    d = await rep.json();
  } catch {
    return erreur("Le bulletin n’a pas pu être chargé. Vérifiez la connexion, puis réessayez.");
  }
  if (d.schema !== SCHEMA) return erreur("Le format du bulletin a changé. Rechargez la page pour obtenir la dernière version.");
  if (!d.sites?.some(x => x.jours.length)) return erreur("Aucune donnée de prévision n’est disponible pour le moment.");
  bulletin = d;
  etat.site = d.sites[0].code;
  for (const x of d.sites) for (const e of x.evenements) if (!e.trace) etat.masques.add(e.code);
  $("message").hidden = true;
  for (const id of ["contenu", "ages", "sites"]) $(id).hidden = false;
  rendre();
}
charger();
