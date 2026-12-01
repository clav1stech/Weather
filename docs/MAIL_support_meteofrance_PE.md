**Objet : HTTP 429 intermittents sur PE-AROME et PE-ARPEGE bien en deçà des limites souscrites**

Bonjour,

Mes collectes WCS sur les API PE-AROME (900 req/min) et PE-ARPEGE (400 req/min) échouent en HTTP 429 : `868500 – Synopsis backend error`, contenant `900804 – Message throttled out, You have exceeded your quota`.

**Observations du 1er décembre 2026 (heures UTC)**

- 15:02 à 15:07, environ 4 requêtes par minute et par API : PE-AROME refusé 16 fois sur 16 ; PE-ARPEGE accepté 8 fois puis refusé 8 fois.
- 15:16, après 9 minutes sans appel de ma part : PE-AROME toujours refusé, avec une heure de réouverture (15:12) déjà passée.
- 15:43 à 15:47 : 16 appels `GetCapabilities` PE-AROME avec deux clés différentes, tous acceptés.
- 15:55 : nouveaux 429. PE-AROME refusé sur les champs juste après un catalogue accepté ; PE-ARPEGE refusé dès le catalogue.

Les 5 traitements automatiques vérifiés entre le 30/11 à 14:40 et le 01/12 à 12:03 ont aussi rencontré des 429.

**Second problème, sur PE-ARPEGE**

À 15:36, un `GetCoverage` a renvoyé en HTTP 400 : `868400 – Lat and long parameters are not allowed for the MF-NWP-GLOBAL-PEARP001-01-EUROPE-WCS model`. Des champs avaient été servis juste avant avec le même découpage `lat`/`long`.

**Mes questions**

1. Le quota atteint est-il propre à mon abonnement ou partagé côté serveur ?
2. Pourquoi le refus persiste-t-il après l'heure de réouverture annoncée ?
3. Les paramètres `lat`/`long` sont-ils pris en charge sur PE-ARPEGE Europe ? Sinon, comment limiter la zone demandée ?
4. Le portail affichait 0 requête consommée le 1er décembre : est-ce attendu ?

Merci d'avance.

[Signature]
