# Site statique neige : toutes les pages de données

Objectif : retrouver sur le site **toutes** les informations affichées par le dashboard
neige Streamlit, en 4 pages au lieu de 8, avec une présentation plus claire. Streamlit reste en
place et inchangé tant que la parité n'est pas validée. Le pilote existant est décrit dans
`docs/PILOTE_SITE_STATIQUE.md`.

## Pages cibles

| Page du site | Reprend | Question à laquelle elle répond |
|---|---|---|
| **Prévision** (accueil) | Bulletin neige + Vue d'ensemble | Quand neige-t-il, combien, jusqu'où ? |
| **Observations** | Observations | Que mesure-t-on maintenant ? |
| **Modèles** | Explorer un run + Maille fine Météo-France | Que dit chaque modèle ? |
| **Fiabilité** | Convergence des runs + Contrôle des runs | Peut-on s'y fier ? |

« Lancer le pipeline » reste dans Streamlit : c'est une page d'action protégée par mot de
passe, sans donnée météo. Le seul tableau de données qu'elle touche, l'état des flux, est
couvert par Fiabilité.

## Liste de contrôle

Regrouper ou replier est permis, supprimer non. Une ligne se coche quand la valeur a été
comparée à celle de Streamlit sur les mêmes données.

### Prévision
Déjà faits dans le pilote :
- [x] Scénario du jour, probabilités par événement, maille fine, cumuls Météo-France
- [x] Calendrier 7/15 jours, tableau des probabilités
- [x] Évolution par édition, coupe par altitude en créneaux de 6 h
- [x] Sources, états et âges

Depuis la Vue d'ensemble (`domains/neige/page.py`) :
- [x] Prochaine neige au sommet : date, palier, cm attendus, part des scénarios
- [x] Limite pluie-neige sur 48 h, avec la conséquence village/sommet
- [x] Changement de temps : régime et date de bascule de pression
- [x] Dernier run à horizon plein par modèle, et modèles à horizon réduit
- [x] 48 h heure par heure aux quatre altitudes (pluie et neige)
- [x] Cumul au sommet et iso 0° minimale sur 48 h, avec leur source
- [x] Bilan quotidien par altitude (cm et mm)
- [x] Provenance de la coupe : AROME-PI, puis AROME-IFS, puis AROME HD/ICON-D2, et replis
- [x] Frise du type de temps à 15 jours
- [x] Répartition des membres par jour, repère HD, membres non classés
- [x] Explications : seuils, pondérations, couverture PE-AROME et PE-ARPEGE
- [x] Cumuls de neige par jour au Mont d'Arbois, et liste des jours à neige
- [x] Messages « aucun signal » (température médiane, sorties isolées)
- [x] Limite pluie-neige à 15 jours
- [x] Contexte synoptique et masse d'air

Comparé le 2026-12-31 à la page Streamlit rendue sur les mêmes données. Trois écarts de
présentation, voulus :
- **Type de temps** : le graphique garde les ensembles mondiaux seuls, comme le calendrier de la
  même page. Streamlit y mêle PE-AROME en rangeant son cumul de 24 h au jour où il se termine :
  un cumul finissant à 04 h y décrit surtout la veille. Ses valeurs figurent sous le graphique et
  dans le tableau, avec leur fenêtre.
- **Limite pluie-neige** : bornée à 0 m. Retirer la marge à une iso 0° au sol donne une altitude
  négative.
- **Cumuls** : la probabilité est une ligne de chiffres sous les barres, pas un second axe.

### Observations
- [x] Carte par station (3 de référence, 2 d'appoint) : température, neige au sol, vent ou
      rafales, humidité, heure, mention « ancienne »
- [x] Iso 0 °C observée, gradient thermique, inversion probable
- [x] Température comparée des stations
- [x] Hauteur de neige au sol
- [x] Tx/Tn des jours révolus complets

Comparé le 2026-12-31 à la page Streamlit rendue sur les mêmes données : 5 cartes, 360 points de
température et 35 couples Tx/Tn identiques. Écarts voulus :
- **Cartes** : seul le dernier relevé est montré. Streamlit complète un champ manquant par sa
  dernière valeur connue, sous l'heure du relevé récent. Rafales et vent moyen sont tous deux donnés.
- **Iso 0° et gradient** : stations relevées à la même heure seulement ; iso 0° arrondie à 10 m.
- **Trous** : la courbe s'interrompt, là où Streamlit relie les points.
- **Neige au sol** : aucune des cinq stations n'en a fourni depuis le 15 juillet 2026. La page le dit ;
  le graphique, testé sur données fictives, paraîtra dès la première valeur.
- **Tx/Tn** : même calcul, mais la page précise que la journée va de 23 h la veille à 23 h.

### Modèles
Explorer un run :
- [x] Choix du run : le plus frais, horizon plein, ou un cycle précis
- [x] Choix du lieu et de la variable. Village : T2m, T850, pression, épaisseur, iso 0°, Z500,
      T500. Sommet : T2m, neige horaire, neige au sol, rafales
- [x] Super-ensemble (éventail) et médianes par modèle, avec les seuils repères
- [x] Table large par échéance : médiane, P10, P90, dispersion, membres, modèles, puis par
      modèle médiane, contrôle, nombre de membres et écart au run précédent. Export CSV

Maille fine Météo-France :
- [x] Météogramme AROME-PI et AROME-IFS : pluie, neige, T2m, aux deux lieux
- [x] Dispersion des membres PE-AROME et PE-ARPEGE par fenêtre de cumul
- [x] Probabilité de dépasser 1, 5 et 20 cm par fenêtre
- [x] Frise du type de précipitation AROME-PI, avec son caractère provisoire

Comparé le 2026-12-31 aux pages Streamlit rendues sur les mêmes données : 41 choix de run
identiques ; sur trois d'entre eux (le plus frais, horizon plein, 26/12 18Z), toutes les variables,
tables, courbes et seuils, soit environ 350 000 valeurs, puis toute la maille fine. Écarts voulus :
- **Arrondis** : 0,1 pour les températures, la pression et les rafales, 1 m pour les altitudes,
  0,01 pour la neige. Streamlit affiche deux décimales partout.
- **Heures avant le run** : grisées. Un run contient aussi les heures du jour antérieures à son départ.
- **Fin de portée d'un modèle** : signalée, car l'éventail change de forme sans que la météo change.
- **Iso 0°** : seul GEFS la fournit sur la fenêtre. La page prévient que l'éventail ne vient que de lui.
- **Météogramme** : pluie et température sur deux graphiques, et non sur deux axes superposés.
- **PE-AROME, PE-ARPEGE** : la boîte (1 scénario sur 2) et les traits (8 sur 10) sont légendés tels
  quels. Streamlit annonce P10 et P90 pour une boîte Plotly qui montre les quartiles.
- **« Pluie » d'AROME** : c'est le total moins la neige ; sous 0 °C, la page prévient qu'il s'agit
  sans doute d'autre chose. Streamlit l'affiche comme de la pluie.
- **Type de précipitation** : montré aux deux lieux, code brut visible sans survol.

PE-ARPEGE n'a encore aucune partition dans le magasin : son graphique suit le même code que
PE-AROME, mais n'a pas pu être comparé sur données réelles.

### Fiabilité
Convergence des runs :
- [x] Choix de la variable, du modèle ou « Tous modèles », et du nombre de runs (2 à 16)
- [x] Superposition des runs, bande d'écart-type ou d'amplitude entre modèles
- [x] Révisions d'un run à l'autre : écart absolu, biais, échéances comparées
- [x] Heatmap des révisions

Contrôle des runs :
- [x] Flux à jour, derniers runs partiels, cycles manquants
- [x] Synthèse par modèle et par flux
- [x] Complétude des runs récents
- [x] Anomalies de publication

Comparé le 2026-12-31 aux pages Streamlit rendues sur les mêmes données : 4 variables, 4 choix de
modèle, 2, 7 et 16 runs. Les 98 717 points de courbe, 19 284 points de bande et 232 bilans de
révision sont identiques, comme les 6 flux, les 226 cases de complétude et les 48 anomalies.
Écarts voulus :
- **Heures communes** : deux runs ne sont comparés que sur les heures fournies par les deux. Dans
  Streamlit, une case de 6 h couverte en partie compare des heures différentes (135 cases sur
  11 897, jusqu'à 1,3 °C).
- **« Tous modèles »** : seules restent les heures où tous les modèles communs sont présents (171
  points écartés). Streamlit y garde la moyenne d'un modèle seul, d'où 9 bilans de révision différents.
- **Runs incomparables** : au-delà de 7 runs, il ne restait ce jour-là qu'un modèle commun. Streamlit,
  réglé sur 8 runs, n'affiche rien ; le site s'ouvre sur le plus grand nombre comparable et propose
  d'y revenir.
- **« En retard »** : Streamlit attend un cycle 4 h après son départ, ce qui mettait les 6 flux en retard.
  Le site dit « attendu » tant que le dernier run a moins de 18 h (`PEREMPTION_ENS_H`).
- **Cases vides** : manquant, pas encore reçu, non attendu ou hors contrôle ; Streamlit les laisse vides.
- **Heatmap** : échéances en abscisse, teintes à paliers fixes, donc comparables d'un modèle à l'autre.

Ajouts : dispersion, désaccord et révision du T850 par tranche d'échéance, car une moyenne d'ensemble
bouge peu à longue échéance sans être plus sûre ; intervalle entre les runs comparés.

À vérifier côté collecte : ECMWF 06Z et 18Z s'arrêtent normalement vers 6 jours, mais le magasin en
contient des runs « complets ». Sur 97 cycles 0Z/12Z d'ECMWF_MEAN, 3 seulement sont suivis d'un
06Z/18Z : ces runs ne semblent passer que si le cycle précédent manque, donc avec sa queue que rien ne
permet alors de reconnaître. La page le signale ; le pipeline n'a pas été touché.

## Règles techniques
- Mêmes principes que le pilote : Python calcule avec les fonctions existantes, aucune règle
  métier en JavaScript, « — » pour une absence, export refusé plutôt que faux.
- Un fichier JSON par page, chargé à l'ouverture de cette page seulement. Pour « Modèles »,
  un fichier par run, chargé au choix du run.
- L'export publie un ensemble cohérent : tous les fichiers valides, ou aucun remplacé.
- Un module graphique partagé, dessiné en SVG comme dans le pilote. Une bibliothèque
  seulement si la heatmap ou les séries horaires le justifient, mesure à l'appui.
- À mesurer à chaque lot : durée de l'export, pic de RAM, poids des fichiers. Le point à
  surveiller est « Modèles », qui expose tous les runs de la fenêtre de 10 jours.

## Ordre
1. **Prévision**, avec la navigation et le module graphique partagé
2. **Observations**
3. **Modèles**
4. **Fiabilité**
5. Contrôle de parité complet, puis décision sur la publication
