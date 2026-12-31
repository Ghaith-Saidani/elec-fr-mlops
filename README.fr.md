# elec-fr-mlops

[English](README.md) · **Français**

Toute la vie d'un modèle de machine learning, pour 0 € : suivre, comparer, promouvoir, servir, surveiller, alerter et revenir en arrière. Le modèle prévoit la consommation d'électricité en France pour le lendemain. Il vient d'[elec-fr-platform](https://github.com/Ghaith-Saidani/elec-fr-platform), et ce projet ajoute la couche MLOps.

[![CI](https://github.com/Ghaith-Saidani/elec-fr-mlops/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/Ghaith-Saidani/elec-fr-mlops/actions/workflows/ci.yml)

> **Page d'état en ligne :** [ghaith-saidani.github.io/elec-fr-mlops/fr](https://ghaith-saidani.github.io/elec-fr-mlops/fr/). Modèle actuel, erreur réelle, dérive, et dernières décisions avec leurs raisons. Refaite chaque jour.

## Fonctionnement

```mermaid
flowchart TB
    DATA[(Données publiques d'elec-fr-platform<br>lues à un commit exact)] --> TRAIN[Entraînement hebdomadaire<br>recette du champion et challenger]
    TRAIN --> RULES{Règles écrites<br>sur un an de simulation}
    RULES -->|accepté| CHAMP[Champion]
    RULES -->|refusé, avec une raison| LOG[(branche state<br>MLflow, décisions, prévisions)]
    CHAMP --> LOG
    CHAMP --> LIVE[Prévision réelle quotidienne]
    CHAMP --> API[Image FastAPI<br>Kubernetes, 2 réplicas]
    LIVE --> LOG
    LOG --> WATCH[Contrôles quotidiens<br>erreur réelle, dérive, tâches]
    DATA --> WATCH
    WATCH --> ISSUES[Issues GitHub]
    WATCH --> PAGE[Page d'état]
    PAGE --> GRAFANA[Prometheus et Grafana]
    API --> GRAFANA
    ROLL[Retour arrière, une commande] --> CHAMP
```

- **Suivre.** Chaque entraînement enregistre ses données, son code et son résultat dans MLflow. Chaque version peut être réentraînée à partir de cette trace, avec des prévisions identiques.
- **Comparer.** Chaque lundi, un challenger doit battre le champion de 3 % sur un an, sans perte importante les jours froids ou fériés. Chaque décision est enregistrée, refus compris.
- **Servir.** Le champion est inclus dans une image Docker. Deux réplicas répondent dans un cluster Kubernetes local.
- **Surveiller.** Prometheus et Grafana montrent le trafic de chaque réplica et l'erreur réelle. Chaque jour, trois détecteurs distinguent les entrées fausses, les erreurs plus fortes et les données corrigées. Un problème ouvre une issue GitHub, qui se ferme quand il est terminé.

## Résultats

Tout ce qui suit vient d'une **simulation sur des jours passés ou d'un test, pas de résultats réels**. Les seuils ont été choisis sur 2025, et 2026 a été gardée pour les résultats.

| Question | Réponse |
|---|---|
| Un challenger gagne-t-il ? | **Non.** Les arbres boostés font 1 386 MW d'erreur contre 954 MW pour le champion, sur les 365 derniers jours. Ils sont refusés |
| L'API change-t-elle la prévision ? | Non. 17 448 heures de 2025 et 2026 sont égales au backtest |
| Une mise à jour du cluster perd-elle des requêtes ? | Non. 0 échec sur 528 pendant la mise à jour, et 0 sur 436 pendant le retour arrière |
| En combien de temps un capteur bloqué est-il détecté ? | En 1 jour, dans les 33 essais |
| Et une température fausse de 2 °C partout ? | En 1 jour en général, 2 au pire |
| Combien de fausses alertes ? | 4 en 364 jours, soit 0,33 par mois |
| Qu'est-ce qui échappe à la détection ? | **Une consommation fausse de 2 % échappe à la détection 3 fois sur 4** |

### Ce qui n'est pas encore prouvé

- **Aucune erreur réelle n'est connue.** La première prévision réelle concerne le 1er janvier 2027.
- **Aucun modèle n'a été promu**, car aucun challenger n'était meilleur. Les tests montrent qu'un meilleur modèle passerait.
- **Un retour arrière du vrai champion.** Il n'y a eu qu'un seul champion. Le retour arrière est testé dans la CI, sur les données réelles.

## Choix techniques

| Besoin | Choix | Raison |
|---|---|---|
| Suivi et registre | MLflow, dans un fichier SQLite sur une branche Git | Ni compte ni secret. En contrepartie : pas de serveur partagé, et une seule écriture à la fois |
| Fichiers des modèles | skops | Contrairement à pickle, charger un fichier ne peut pas exécuter de code inconnu |
| Décisions | Des règles dans un petit module Python | Faciles à lire et à tester |
| Service | FastAPI, une image Docker par champion | Un retour arrière est un retour arrière Kubernetes normal |
| Cluster | kind, fichiers Kubernetes simples | Gratuit, et identique sous Windows et dans la CI |
| Supervision | Prometheus et Grafana, tableaux de bord en fichiers | Un nouveau cluster les affiche sans étape manuelle |
| Planification, alertes et page | GitHub Actions, Issues et Pages | Gratuits, sans serveur |
| Dérive | Détecteurs du projet | Les outils généraux ont tendance à prendre les saisons pour une dérive |

## Lancer le projet

Il faut Python 3.12 et Git (commandes PowerShell) :

```powershell
git clone https://github.com/Ghaith-Saidani/elec-fr-mlops.git
cd elec-fr-mlops
py -3.12 -m venv .venv
.venv\Scripts\pip install -e ".[dev]"
.venv\Scripts\python -m pytest -n auto -m "not replay"
.venv\Scripts\python -m elec_mlops compare --last-day 2026-12-30
```

La dernière commande simule une année et applique les règles de promotion. [Le guide d'utilisation](docs/running.md) (en anglais) contient tout le reste : MLflow, l'API, le cluster, la dérive, les alertes et le retour arrière.

## Tests et CI

Chaque pull request lance, sur les vraies données publiques :

- les tests unitaires sous Linux et Windows, et un contrôle qu'aucune recette ne voit le futur ;
- deux semaines d'entraînement, une actualisation et un retour arrière, enregistrés dans un dépôt temporaire ;
- un modèle entraîné sur un système puis réentraîné sur l'autre ;
- l'API comparée au backtest, pour chaque jour de deux années ;
- un nouveau cluster Kubernetes : mise à jour, retour arrière et image cassée, pendant que des clients envoient des requêtes ;
- chaque panneau des tableaux de bord, interrogé à travers Grafana.

## Limites

- **Le modèle lui-même n'est pas nouveau.** Les variables et les modèles viennent d'elec-fr-platform. Ce projet porte sur ce qui les entoure.
- **Le cluster et Grafana sont une démonstration.** Ils tournent sur un ordinateur ou dans la CI. Seule la page d'état est publique.
- **Rien ne déploie un nouveau champion dans le cluster automatiquement.** Il faut deux commandes.
- **Le planificateur de GitHub ne garantit rien.** Une prévision réelle manquée reste manquante.
- **Peu d'historique.** La dernière année compte 20 jours froids et 11 jours fériés, et la référence pour la dérive repose sur la seule année 2025.

## Coût : 0 €

Aucun service payant, aucune carte bancaire. Voici les limites gratuites qui ont guidé le projet :

| Service | Limite | Réponse |
|---|---|---|
| GitHub Actions | Gratuit pour les dépôts publics seulement | Le dépôt reste public |
| GitHub Actions | La planification s'arrête après 60 jours sans activité | Réactivée à la main |
| MLflow hébergé | Demande un compte et un jeton, avec des quotas | Un fichier sur une branche : 4,6 Mo pour 52 versions hebdomadaires |
| Kubernetes | Aucun cluster gratuit utilisé | kind, sur un ordinateur ou dans la CI |

## Pour aller plus loin

Ces documents sont en anglais.

- [Plan, état et décisions](docs/plan.md)
- [Origine de chaque chiffre](docs/numbers.md)
- [Guide d'utilisation](docs/running.md) · [Ajouter un modèle](docs/adding-a-recipe.md) · [Format du rapport de dérive](docs/drift-report.md)
- Rapports de phase : [0, fondations](docs/reports/phase-0-foundations.md) · [1, suivi](docs/reports/phase-1-tracking.md) · [2, champion](docs/reports/phase-2-champion.md) · [3, service](docs/reports/phase-3-serving.md) · [4, Kubernetes](docs/reports/phase-4-kubernetes.md) · [5, supervision](docs/reports/phase-5-monitoring.md) · [6, dérive](docs/reports/phase-6-drift.md) · [7, alertes](docs/reports/phase-7-alerts.md)

## Données et licences

- Électricité : éco2mix, RTE, publié par [ODRÉ](https://odre.opendatasoft.com/), [Licence Ouverte 2.0](https://www.data.gouv.fr/pages/legal/licences/etalab-2-0).
- Météo : données d'[Open-Meteo.com](https://open-meteo.com/), [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Son API gratuite est réservée à un usage non commercial.
- Les données sont transformées : moyennes horaires, et une température nationale.
- Code : [MIT](LICENSE).
