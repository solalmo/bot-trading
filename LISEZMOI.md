# Mon assistant trading v3 (OR et BTC)

Bot de signaux Telegram. En option, il passe les trades sur l'or sur un compte **démo** Capital.com. Il ne peut pas utiliser un compte réel : l'adresse démo est écrite en dur.

## Installation gratuite, 24 h/24 (GitHub)

1. Telegram : écris à **@BotFather**, envoie `/newbot`, garde le jeton pour toi. Prends un nouveau bot, pas l'ancien.
2. Envoie « bonjour » à ton nouveau bot. Pour ton identifiant, écris à **@userinfobot**.
3. GitHub : crée un dépôt **public** (minutes gratuites illimitées). Ajoute `bot.py` et `.gitignore`.
4. Dans le dépôt : **Add file > Create new file**. Nom exact : `.github/workflows/bot.yml`. Colle le contenu de `workflow-bot.yml`.
5. **Settings > Secrets and variables > Actions > New repository secret** : ajoute `TELEGRAM_TOKEN` et `TELEGRAM_CHAT_ID`.
   Facultatif : `TWELVEDATA_KEY` (clé gratuite sur twelvedata.com) pour le prix spot de l'or.
6. **Actions > bot > Run workflow**. Envoie `/statut` au bot, puis relance : il répond à chaque passage.

Ne mets jamais le jeton dans un fichier du dépôt. `etat.json` est public : il contient tes trades et le capital saisi, pas tes clés.

## Trades automatiques en démo (facultatif, or seulement)

1. Crée un compte sur Capital.com et reste en **démo** (réservé aux plus de 18 ans).
2. Active la double authentification.
3. Paramètres > API integrations > Generate new key. Choisis un mot de passe réservé à cette clé.
4. Dans GitHub, ajoute 3 secrets : `CAPITAL_API_KEY`, `CAPITAL_EMAIL`, `CAPITAL_API_PASSWORD` (celui de la clé, pas celui du compte).
5. Envoie `/capital 5000` au bot, puis lance **Run workflow**. `/statut` doit afficher « auto démo oui ».

Cette clé donne le droit de trader. Garde-la secrète, et supprime-la dans Capital.com si elle fuite.

Comment ça marche :
- Chaque signal ouvre 2 moitiés avec le même stop : une vise TP1, l'autre TP2. Stop et objectifs sont chez le courtier, actifs même si GitHub est en retard.
- Après TP1, le bot remonte le stop à l'entrée au passage suivant (environ 15 min, parfois plus).
- Pas d'ouverture si : une position or existe déjà, le marché est fermé, le prix a trop bougé, ou après 2 trades automatiques perdants dans la journée.
- `/auto off` coupe les ouvertures. `/fermer` ferme le trade en cours au passage suivant. En urgence, ferme dans l'app Capital.com.
- N'ouvre pas de trade or à la main sur ce compte démo : le bot n'ouvrirait plus rien.

## Ou sur un ordinateur allumé (réponses immédiates)

Copie `env.example` en `.env`, remplis-le, puis `python bot.py --test` et `python bot.py`. Python 3.10 ou plus, rien d'autre à installer.
N'utilise pas GitHub et l'ordinateur en même temps.

## Réglages à vérifier dans MT5

Symbole > Spécification > Taille du contrat. Le bot suppose 100 pour l'or et 1 pour le BTC.
Si c'est différent : variables `CONTRAT_OR` et `CONTRAT_BTC`.

## Deux modes pour l'or

- `/mode actif` (par défaut) : environ 1,5 signal par semaine sur l'or.
- `/mode calme` : environ 0,7 par semaine, meilleurs résultats aux tests.
- Le BTC garde la règle calme (environ 0,8 par semaine) : son mode actif perdait en 2025.
- Chaque matin en semaine : point sur 12 marchés, annonces et géopolitique. Aussi avec `/marches`. Ce sont des informations, pas des signaux.

## La règle calme

- Tendance du jour : moyennes 20 et 50 jours.
- Entrée : clôture M15 au-delà du plus haut ou plus bas des 480 dernières bougies, entre 7 h et 20 h UTC.
- Stop : 6 ATR. TP1 à 1,5 R (50 %), puis stop à l'entrée. TP2 à 3 R. Durée max : 192 bougies.
- Pas de signal de 30 min avant à 15 min après une grosse annonce US. Un seul trade par actif.

## La règle active (or)

Pareil, avec la tendance H4, les 192 dernières bougies et un stop à 2,5 ATR.

## Résultats des tests (frais inclus)

R = la somme risquée sur un trade. 5 109 variantes différentes au maximum par actif ont été essayées sur les années jusqu'à 2024.
La règle a été figée, puis testée sur 2025-2026.

| Actif | Période | Trades | Gagnants | Moyenne par trade | Pire baisse |
|---|---|---|---|---|---|
| OR | 2012-2024 | 337 | 53 % | +0,20 R | 13,8 R |
| OR | 2025 | 42 | 69 % | +0,49 R | 3,3 R |
| OR | 2026 | 33 | 52 % | +0,24 R | 6,5 R |
| BTC | 2017-2024 | 357 | 51 % | +0,22 R | 13,5 R |
| BTC | 2025 | 46 | 44 % | +0,14 R | 4,1 R |
| BTC | 2026 | 39 | 41 % | +0,05 R | 5,9 R |
| OR actif | 2012-2024 | 754 | 48 % | +0,14 R | 36 R |
| OR actif | 2025 | 86 | 44 % | +0,19 R | 6,7 R |
| OR actif | 2026 | 67 | 45 % | +0,22 R | 8,5 R |

La règle active a été choisie après avoir vu 2025-2026 : ce test est moins solide que celui de la règle calme.

Marchés écartés : sur 11 paires de devises (2012-2022), la règle calme donne -0,02 R par trade, et les stratégies plus fréquentes entre -0,02 et -0,21 R.
Les trades limités à 4-8 h : 0 % des variantes rentables sur devises, 0 à 10 % sur l'or.

Limites : le BTC est trop faible en 2025-2026 pour conclure. Le filtre d'annonces et les frais de nuit (swap) ne sont pas dans ces tests.
Les prix de ton courtier peuvent différer. Des résultats passés ne garantissent rien.

Données : ejtraderLabs/historical-data, Touhid-HZ/xauusd-tick-data (Dukascopy), ff137/bitstamp-btcusd-minute-data.
