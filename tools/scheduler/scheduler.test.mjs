// Lancement : node --test tools/scheduler/scheduler.test.mjs (aucun réseau).
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { afterEach, test } from "node:test";

import { declencher } from "./declencheur.mjs";
import { AGE_MAX_H, retards, surveiller } from "./fraicheur.mjs";
import { PLANNING, ciblesPour, estControle } from "./planning.mjs";
import worker from "./worker.mjs";

const JETON = "jeton-ultra-secret";
const MINUTE = 60_000;
const JOUR = Date.UTC(2026, 11, 27);
const WORKFLOW = readFileSync(
  new URL("../../.github/workflows/run_forecast.yml", import.meta.url), "utf8");

const fetchOrigine = globalThis.fetch;
afterEach(() => { globalThis.fetch = fetchOrigine; });

function passages24h() {
  return Array.from({ length: 288 }, (_, i) => ciblesPour(JOUR + i * 5 * MINUTE));
}

function reponses(...codes) {
  const appels = [];
  const appel = async (url, options) => {
    appels.push({ url, options });
    const code = codes[Math.min(appels.length, codes.length) - 1];
    if (code === "reseau") throw new TypeError(`coupure ${JETON}`);
    return { ok: code >= 200 && code < 300, status: code };
  };
  return { appels, appel };
}
const sansAttente = async () => {};

test("24 h : le nombre exact de lancements par cible", () => {
  const compte = {};
  for (const cible of passages24h().flat()) compte[cible] = (compte[cible] ?? 0) + 1;
  assert.deepEqual(compte, {
    api: 12, t2m: 12, snow: 12, obs: 24, "snow-obs": 24, vintages: 24, obs6m: 96,
    sauvegarde: 4,
  });
});

test("jamais legacy, both ni all, et une cible au plus par passage", () => {
  for (const cibles of passages24h()) {
    assert.ok(cibles.length <= 1);
    for (const interdite of ["legacy", "both", "all", "rollover-canicule"]) {
      assert.ok(!cibles.includes(interdite));
    }
  }
});

test("les heures sont en UTC et les heures impaires exclues", () => {
  assert.deepEqual(ciblesPour(Date.UTC(2026, 6, 1, 0, 15)), ["api"]);
  assert.deepEqual(ciblesPour(Date.UTC(2026, 6, 1, 1, 15)), []);
  assert.deepEqual(ciblesPour(Date.UTC(2026, 6, 1, 22, 35, 12)), ["snow"]);
});

test("la table reprend les crons de secours et les cibles du workflow", () => {
  const options = WORKFLOW.match(/options: \[(both,[^\]]+)\]/)[1].split(", ");
  for (const { cible, minutes, pasHeures } of PLANNING) {
    assert.ok(options.includes(cible), cible);
    const cron = `${minutes.join(",")} ${pasHeures === 1 ? "*" : `*/${pasHeures}`} * * *`;
    assert.ok(WORKFLOW.includes(`- cron: '${cron}'`), `${cible} : ${cron}`);
  }
});

test("la requête porte ref main, une cible explicite et un User-Agent", async () => {
  const { appels, appel } = reponses(204);
  await declencher("obs6m", JETON, { appel, pause: sansAttente });
  const { url, options } = appels[0];
  assert.equal(url,
    "https://api.github.com/repos/clav1stech/weather/actions/workflows/run_forecast.yml/dispatches");
  assert.equal(options.method, "POST");
  assert.deepEqual(JSON.parse(options.body), { ref: "main", inputs: { target: "obs6m" } });
  assert.ok(options.headers["User-Agent"]);
});

test("200 et 204 sont des succès", async () => {
  for (const code of [200, 204]) {
    const { appels, appel } = reponses(code);
    await declencher("api", JETON, { appel, pause: sansAttente });
    assert.equal(appels.length, 1);
  }
});

test("réseau et 5xx relancés, puis échec après trois essais", async () => {
  const reprise = reponses("reseau", 502, 204);
  await declencher("api", JETON, { appel: reprise.appel, pause: sansAttente });
  assert.equal(reprise.appels.length, 3);

  const panne = reponses(503);
  await assert.rejects(declencher("api", JETON, { appel: panne.appel, pause: sansAttente }), /503/);
  assert.equal(panne.appels.length, 3);
});

test("un refus définitif n'est pas relancé", async () => {
  for (const code of [307, 401, 403, 404, 422]) {
    const { appels, appel } = reponses(code);
    await assert.rejects(declencher("api", JETON, { appel, pause: sansAttente }));
    assert.equal(appels.length, 1);
  }
});

test("le jeton n'apparaît ni dans l'erreur ni dans les journaux", async (t) => {
  const lignes = [];
  for (const niveau of ["log", "warn", "error"]) {
    t.mock.method(console, niveau, (...m) => lignes.push(m.join(" ")));
  }
  const { appel } = reponses("reseau");
  await assert.rejects(declencher("api", JETON, { appel, pause: sansAttente }), (e) => {
    lignes.push(e.message);
    return true;
  });
  assert.ok(lignes.length > 0 && !lignes.join("\n").includes(JETON));
});

test("le worker suit scheduledTime, pas l'horloge", async (t) => {
  t.mock.method(console, "log", () => {});
  const { appels, appel } = reponses(204);
  globalThis.fetch = appel;
  await worker.scheduled({ scheduledTime: JOUR + 20 * MINUTE }, { GITHUB_TOKEN: JETON });
  assert.equal(JSON.parse(appels[0].options.body).inputs.target, "obs");
  await worker.scheduled({ scheduledTime: JOUR + 65 * MINUTE }, {});
  assert.equal(appels.length, 1);
});

test("un échec fait échouer le passage, jeton absent compris", async (t) => {
  t.mock.method(console, "error", () => {});
  globalThis.fetch = reponses(401).appel;
  const passage = { scheduledTime: JOUR + 20 * MINUTE };
  await assert.rejects(worker.scheduled(passage, { GITHUB_TOKEN: JETON }), /401/);
  await assert.rejects(worker.scheduled(passage, {}), /GITHUB_TOKEN absent/);
});

test("aucune entrée HTTP", () => {
  assert.deepEqual(Object.keys(worker), ["scheduled"]);
  const config = readFileSync(new URL("./wrangler.toml", import.meta.url), "utf8");
  assert.match(config, /^workers_dev = false$/m);
  assert.match(config, /^preview_urls = false$/m);
  assert.doesNotMatch(config, /^routes?\b/m);
});

const URL_ALERTE = "https://hc.invalid/identifiant-secret";
const HEURE = 60 * MINUTE;

function magasin(ageH, sauf = {}) {
  return Object.keys(AGE_MAX_H).map((flux) => ({
    name: `${flux}_2026-12.parquet`, state: "uploaded",
    updated_at: new Date(JOUR - (sauf[flux] ?? ageH) * HEURE).toISOString(),
  }));
}

function reseau(assets, { lecture = 200, envoi = 200 } = {}) {
  const appels = [];
  const appel = async (url, options) => {
    appels.push({ url, options });
    const code = url.startsWith("https://api.github.com/") ? lecture : envoi;
    if (code === "reseau") throw new TypeError(`coupure ${url} ${JETON}`);
    return { ok: code === 200, status: code, json: async () => ({ assets }) };
  };
  return { appels, appel };
}

test("contrôle toutes les heures, jamais sur une minute de collecte", () => {
  const instants = Array.from({ length: 288 }, (_, i) => JOUR + i * 5 * MINUTE).filter(estControle);
  assert.equal(instants.length, 24);
  assert.ok(instants.every((t) => ciblesPour(t).length === 0));
});

test("retards : seuil par flux, flux absent, noms voisins et remplacement en cours", () => {
  assert.deepEqual(retards(magasin(5), JOUR), []);
  assert.deepEqual(retards(magasin(1, { db_megeve: 25 }), JOUR),
    ["db_megeve : 25 h sans écriture (max 24 h)"]);
  // db_megeve_hd, à jour, ne doit pas masquer l'absence de db_megeve.
  const sansEnsemble = magasin(1).filter((a) => !a.name.startsWith("db_megeve_2026"));
  assert.deepEqual(retards(sansEnsemble, JOUR), ["db_megeve : aucune partition"]);
  const remplacement = magasin(1).map((a) => ({ ...a, name: `${a.name}.ancien` }));
  assert.deepEqual(retards(remplacement, JOUR), []);
  const coupes = magasin(1).map((a) => ({ ...a, state: "starter" }));
  assert.equal(retards(coupes, JOUR).length, Object.keys(AGE_MAX_H).length);
});

test("à jour : signal simple ; en retard : /fail avec le détail", async () => {
  const sain = reseau(magasin(1));
  await surveiller(JETON, URL_ALERTE, JOUR, sain);
  assert.equal(sain.appels[1].url, URL_ALERTE);
  assert.ok(!JSON.stringify(sain.appels[1]).includes(JETON));

  const retard = reseau(magasin(1, { db_obs_alpes: 9 }));
  await surveiller(JETON, URL_ALERTE, JOUR, retard);
  assert.equal(retard.appels[1].url, `${URL_ALERTE}/fail`);
  assert.match(retard.appels[1].options.body, /db_obs_alpes : 9 h/);
});

test("magasin illisible : aucun signal envoyé, aucun secret dans l'erreur", async () => {
  for (const lecture of [401, 503, "reseau"]) {
    const { appels, appel } = reseau([], { lecture });
    await assert.rejects(surveiller(JETON, URL_ALERTE, JOUR, { appel }), (e) => {
      assert.ok(!e.message.includes(JETON));
      return true;
    });
    assert.equal(appels.length, 1);
  }
  const { appel } = reseau(magasin(1), { envoi: "reseau" });
  await assert.rejects(surveiller(JETON, URL_ALERTE, JOUR, { appel }),
    (e) => !e.message.includes("identifiant-secret"));
});

test("sans ALERTE_URL le contrôle échoue, les collectes continuent", async (t) => {
  t.mock.method(console, "log", () => {});
  const { appels, appel } = reponses(204);
  globalThis.fetch = appel;
  await assert.rejects(
    worker.scheduled({ scheduledTime: JOUR }, { GITHUB_TOKEN: JETON }), /ALERTE_URL absent/);
  await worker.scheduled({ scheduledTime: JOUR + 20 * MINUTE }, { GITHUB_TOKEN: JETON });
  assert.equal(appels.length, 1);
});
