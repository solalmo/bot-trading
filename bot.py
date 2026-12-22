#!/usr/bin/env python3
"""Mon assistant trading v3 - signaux OR et BTC sur Telegram.
En option : passe les trades OR sur un compte DEMO Capital.com, jamais sur un compte reel.

  python bot.py          tourne en continu
  python bot.py --once   un seul passage (GitHub Actions)
  python bot.py --test   verifie la configuration
"""
import calendar, csv, datetime as dt, html, json, math, os, sys, time
import urllib.error, urllib.parse, urllib.request
import xml.etree.ElementTree as ET

ICI = os.path.dirname(os.path.abspath(__file__))

def charger_env():
    p = os.path.join(ICI, ".env")
    if os.path.exists(p):
        for l in open(p, encoding="utf-8-sig"):
            l = l.strip()
            if l and not l.startswith("#") and "=" in l:
                k, v = l.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip("\"'"))

charger_env()
def env(k, d=""): return (os.environ.get(k) or d).strip()

CAP_CLE, CAP_MAIL, CAP_MDP = env("CAPITAL_API_KEY"), env("CAPITAL_EMAIL"), env("CAPITAL_API_PASSWORD")
AUTO = bool(CAP_CLE and CAP_MAIL and CAP_MDP)
TOKEN, CHAT, TD_KEY = env("TELEGRAM_TOKEN"), env("TELEGRAM_CHAT_ID"), env("TWELVEDATA_KEY")
ETAT = os.path.join(ICI, "etat.json")
JOURNAL = os.path.join(ICI, "journal.csv")

# Regles figees apres les tests. Les changer annule les resultats du LISEZMOI.
R1, R2, DUREE, H_DEB, H_FIN = 1.5, 3.0, 192, 7, 20
CALME = dict(canal=480, sl=6.0, h4=False)    # tendance jour
ACTIF = dict(canal=192, sl=2.5, h4=True)     # tendance H4 : environ 2 fois plus de signaux, or seulement
def regle(actif, r): return ACTIF if actif == "OR" and r.get("mode", "actif") == "actif" else CALME
M15 = 900
ACTIFS = {
    "OR":  {"nom": "XAUUSD", "dec": 2, "contrat": float(env("CONTRAT_OR", "100")), "ico": "🥇"},
    "BTC": {"nom": "BTCUSD", "dec": 0, "contrat": float(env("CONTRAT_BTC", "1")), "ico": "₿"},
}

# ---------- outils ----------
def paris(ts):
    d = dt.datetime.fromtimestamp(ts, dt.timezone.utc)
    def dim(m):
        j = max(w[6] for w in calendar.monthcalendar(d.year, m))
        return dt.datetime(d.year, m, j, 1, tzinfo=dt.timezone.utc)
    return d + dt.timedelta(hours=2 if dim(3) <= d < dim(10) else 1)

def http(url, data=None, timeout=20):
    h = {"User-Agent": "Mozilla/5.0"}
    if data is not None:
        data = json.dumps(data).encode(); h["Content-Type"] = "application/json"
    with urllib.request.urlopen(urllib.request.Request(url, data=data, headers=h), timeout=timeout) as r:
        return r.read()

def log(*a):
    # ne jamais afficher les cles
    s = " ".join(str(x) for x in a)
    for k in (TOKEN, TD_KEY, CAP_CLE, CAP_MDP, CAP_MAIL, CHAT):
        if k: s = s.replace(k, "***")
    print(time.strftime("%Y-%m-%d %H:%M:%S"), s, flush=True)

def nb(x, dec=2):
    return f"{x:,.{dec}f}".replace(",", " ")

# ---------- Telegram ----------
def tg(methode, timeout=20, **p):
    for essai in range(4):
        try:
            return json.loads(http(f"https://api.telegram.org/bot{TOKEN}/{methode}", p, timeout))["result"]
        except urllib.error.HTTPError as e:
            try: r = json.loads(e.read())
            except Exception: r = {}
            if e.code == 429:
                time.sleep(min(60, r.get("parameters", {}).get("retry_after", 5))); continue
            if e.code < 500: raise RuntimeError(f"Telegram {e.code}: {r.get('description')}")
        except (urllib.error.URLError, TimeoutError, OSError):
            if methode == "sendMessage" and essai >= 1: break
        time.sleep(2 ** essai)
    raise RuntimeError(f"Telegram injoignable ({methode})")

def envoyer(txt, rep=None):
    p = dict(chat_id=CHAT, text=txt, parse_mode="HTML", link_preview_options={"is_disabled": True})
    if rep: p["reply_parameters"] = {"message_id": rep, "allow_sending_without_reply": True}
    return tg("sendMessage", **p)["message_id"]

# ---------- donnees : listes [debut, open, high, low, close] ----------
def nettoyer(b):
    d = {}
    for x in b:
        t, o, h, l, c = int(x[0]), *map(float, x[1:5])
        if all(map(math.isfinite, (o, h, l, c))) and 0 < l <= min(o, c) and h >= max(o, c): d[t] = [t, o, h, l, c]
    return [d[k] for k in sorted(d)]

def bitstamp(pas, n):
    r = json.loads(http(f"https://www.bitstamp.net/api/v2/ohlc/btcusd/?step={pas}&limit={n}"))
    return nettoyer([(x["timestamp"], x["open"], x["high"], x["low"], x["close"]) for x in r["data"]["ohlc"]])

def twelve(inter, n):
    q = urllib.parse.urlencode(dict(symbol="XAU/USD", interval=inter, outputsize=n, timezone="UTC", order="asc", apikey=TD_KEY))
    r = json.loads(http("https://api.twelvedata.com/time_series?" + q))
    if r.get("status") != "ok": raise RuntimeError(f"Twelve Data: {r.get('message')}")
    f = lambda s: calendar.timegm(time.strptime(s, "%Y-%m-%d %H:%M:%S"))
    return nettoyer([(f(x["datetime"]), x["open"], x["high"], x["low"], x["close"]) for x in r["values"]])

def yahoo(inter, plage, code="GC=F"):
    r = json.loads(http(f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(code)}?interval={inter}&range={plage}"))["chart"]["result"][0]
    q = r["indicators"]["quote"][0]
    b = [(t, *v) for t, *v in zip(r["timestamp"], q["open"], q["high"], q["low"], q["close"]) if None not in v]
    # flux differe : "connu" = heure du dernier prix reellement recu
    return nettoyer(b), int(r["meta"]["regularMarketTime"])

# ---------- Capital.com, compte DEMO uniquement ----------
class Refus(Exception): pass          # le courtier a repondu non : rien n'a ete ouvert

class Courtier:
    # Adresse demo ecrite en dur, volontairement non reglable.
    BASE = "https://demo-api-capital.backend-capital.com/api/v1"
    EPIC = "GOLD"
    def __init__(self): self.jetons, self.t, self.compte = None, 0, None

    def brut(self, methode, chemin, corps, entetes):
        d = None if corps is None else json.dumps(corps).encode()
        h = {"Content-Type": "application/json", **entetes}
        with urllib.request.urlopen(urllib.request.Request(self.BASE + chemin, data=d, headers=h, method=methode), timeout=20) as x:
            return json.loads(x.read() or b"{}"), x.headers

    def session(self):
        try:
            c, h = self.brut("POST", "/session", dict(identifier=CAP_MAIL, password=CAP_MDP), {"X-CAP-API-KEY": CAP_CLE})
        except urllib.error.HTTPError as e: raise RuntimeError(f"Capital.com : connexion refusée ({self.motif(e)})") from None
        self.compte = c.get("currentAccountId")
        self.jetons = {"CST": h["CST"], "X-SECURITY-TOKEN": h["X-SECURITY-TOKEN"]}

    @staticmethod
    def motif(e):
        try: return json.loads(e.read()).get("errorCode", e.code)
        except Exception: return e.code

    def req(self, methode, chemin, corps=None):
        if not self.jetons or time.time() - self.t > 480: self.session()
        for essai in range(2):
            self.t = time.time()
            try: return self.brut(methode, chemin, corps, self.jetons)[0]
            except urllib.error.HTTPError as e:
                if e.code == 401 and essai == 0: self.session(); continue
                if e.code < 500: raise Refus(str(self.motif(e))) from None
                raise RuntimeError(f"Capital.com {e.code}") from None

    def bougies(self, now, pas, res, duree, tranche):
        b, f = [], lambda t: time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(t))
        g = lambda x: calendar.timegm(time.strptime(x[:19], "%Y-%m-%dT%H:%M:%S"))
        t = now - duree
        while t < now:
            try: x = self.req("GET", f"/prices/{self.EPIC}?resolution={res}&max=1000&from={f(t)}&to={f(min(now, t + tranche))}")["prices"]
            except Refus as e:
                if "not-found" not in str(e): raise
                x = []                     # periode sans cotation
            b += [(g(p["snapshotTimeUTC"]), *(p[k]["bid"] for k in ("openPrice", "highPrice", "lowPrice", "closePrice"))) for p in x]
            t += tranche; time.sleep(.15)
        return nettoyer(b)

    def marche(self):
        m = self.req("GET", "/markets/" + self.EPIC); i, d, q = m["instrument"], m["dealingRules"], m["snapshot"]
        return dict(ouvert=q["marketStatus"] == "TRADEABLE", bid=q["bid"], ask=q["offer"], dec=int(q.get("decimalPlacesFactor", 2)),
                    lot=float(i["lotSize"]), devise=i["currency"], mini=float(d["minDealSize"]["value"]), pas=float(d["minSizeIncrement"]["value"]))

    def solde(self):
        l = self.req("GET", "/accounts")["accounts"]
        c = [x for x in l if x["accountId"] == self.compte] or [x for x in l if x.get("preferred")]
        if not c: raise RuntimeError("Capital.com : aucun compte actif")
        return c[0]["balance"]["balance"], c[0]["currency"]

    def positions(self):
        return {x["position"]["dealId"]: x["position"] for x in self.req("GET", "/positions")["positions"] if x["market"]["epic"] == self.EPIC}

    def fermer(self, deal):
        try: self.req("DELETE", f"/positions/{deal}")
        except Refus as e:
            if deal in self.positions(): raise RuntimeError(f"fermeture refusée : {e}")

    def raison(self, deal):
        """SL, TP ou None si le courtier ne le dit pas."""
        try:
            a = self.req("GET", f"/history/activity?lastPeriod=86400&dealId={urllib.parse.quote(deal)}")["activities"]
            return next((x["source"] for x in sorted(a, key=lambda x: x["dateUTC"], reverse=True) if x["source"] in ("SL", "TP")), None)
        except Exception as e: log("raison:", e); return None

    # --- ouverture : deux moities, meme stop, TP1 et TP2 geres par le courtier ---
    def ouvrir(self, p, reglages, etat):
        m = self.marche()
        if not m["ouvert"]: raise Refus("marché fermé")
        if m["devise"] != "USD" or not m["lot"] > 0: raise Refus("contrat inattendu")
        if self.positions(): raise Refus("une position or est déjà ouverte sur le compte")
        solde, dev = self.solde()
        px = m["ask"] if p["sens"] > 0 else m["bid"]
        if abs(px - p["entree"]) > .4 * p["risque"]: raise Refus("le prix a déjà bougé")
        budget = min(reglages["capital"], solde) * reglages["pct"] / 100
        n = math.floor(budget / 2 / (abs(px - p["sl"]) * m["lot"]) / m["pas"] + 1e-9)
        taille = round(n * m["pas"], 6)
        if taille < m["mini"]: raise Refus(f"capital trop petit (il faudrait 2 x {m['mini']:g})")
        sens = "BUY" if p["sens"] > 0 else "SELL"
        p["auto"] = dict(taille=taille, solde=solde, devise=dev, jambes={}, be=False, dec=m["dec"])
        sauver(etat)
        erreur = None
        for k in ("tp1", "tp2"):
            corps = dict(epic=self.EPIC, direction=sens, size=taille, stopLevel=round(p["sl"], m["dec"]), profitLevel=round(p[k], m["dec"]))
            avant = set(self.positions())
            try: ref = self.req("POST", "/positions", corps).get("dealReference")
            except Refus as e: erreur = str(e); break
            except Exception as e: ref = None; log("ordre sans réponse, vérification :", e)   # jamais renvoye a l'aveugle
            for _ in range(6):
                time.sleep(1.5)
                try: neuf = {d: x for d, x in self.positions().items() if d not in avant}
                except Exception as e: log(e); continue
                if neuf: break
                if ref:
                    try:
                        c = self.req("GET", f"/confirms/{ref}")
                        if c.get("dealStatus") == "REJECTED": erreur = c.get("rejectReason") or c.get("reason") or "ordre rejeté"; break
                    except Exception as e: log("confirmation:", e)
            else: neuf = {}; erreur = "ouverture non confirmée"; p["auto"]["doute"] = True
            if erreur: break
            d, x = next(iter(neuf.items()))
            p["auto"]["jambes"][k] = dict(id=d, prix=x["level"], ouvert=True); sauver(etat)
            if x.get("stopLevel") is None: erreur = "stop absent"; break
        if erreur:
            for j in p["auto"]["jambes"].values(): self.fermer(j["id"])
            time.sleep(1); reste = self.positions()
            doute = p["auto"].get("doute"); del p["auto"]; sauver(etat)
            raise Refus(erreur + (" ⚠️ Une position est peut-être ouverte : vérifie l'app Capital.com" if reste or doute else ""))
        p["entree"] = p["auto"]["jambes"]["tp2"]["prix"]; p["risque"] = abs(p["entree"] - p["sl"])

    # --- suivi : le courtier fait foi ---
    def suivre(self, p, b):
        a, s, ev = p["auto"], p["sens"], []
        pos = self.positions(); m = self.marche(); px = m["bid"] if s > 0 else m["ask"]
        def clore(k, force=None):
            j = a["jambes"][k]; j["ouvert"] = False
            z = [x[2] if s > 0 else x[3] for x in b if x[0] >= p["vu"] - M15] + [px]      # cote gain
            w = [x[3] if s > 0 else x[2] for x in b if x[0] >= p["vu"] - M15] + [px]      # cote perte
            q = force or self.raison(j["id"]) or ("SL" if any((v - p["sl"]) * s <= 0 for v in w) else "TP" if any((v - p[k]) * s >= 0 for v in z) else "?")
            niv = p[k] if q == "TP" else p["sl"] if q == "SL" else px
            p["gain"] += .5 * s * (niv - j["prix"]) / p["risque"]
            return q, niv
        j1, j2 = a["jambes"]["tp1"], a["jambes"]["tp2"]
        q1 = None
        if j1["ouvert"] and j1["id"] not in pos:
            q1, n1 = clore("tp1")
            if q1 == "TP": p["moitie"] = True; ev.append(("TP1", n1))
            elif q1 != "SL" and j2["id"] in pos: ev.append(("MAIN", n1))
        if j2["ouvert"] and j2["id"] not in pos:
            be = a["be"]; q2, n2 = clore("tp2")
            if not j1["ouvert"]: ev.append(({"TP": "TP2", "SL": "BE" if be else "SL"}.get(q2, "MAIN"), n2)); return ev, True
        if not j1["ouvert"] and not j2["ouvert"]: return ev or [("MAIN", px)], True
        # stop au prix d'entree apres TP1, revérifie a chaque passage
        if p["moitie"] and j2["ouvert"]:
            cible = round(j2["prix"], a["dec"])
            try:
                if abs((pos[j2["id"]].get("stopLevel") or 0) - cible) > 10 ** -a["dec"]:
                    if (px - cible) * s <= 0:      # prix deja repasse sous l'entree
                        self.fermer(j2["id"]); _, n = clore("tp2", "?"); return ev + [("BE", n)], True
                    self.req("PUT", f"/positions/{j2['id']}", dict(stopLevel=cible, profitLevel=round(p["tp2"], a["dec"])))
                a["be"] = True; p["sl"] = cible
            except (Refus, RuntimeError, OSError) as e: log("stop à remonter, nouvel essai au prochain passage :", e)
        neuves = [x for x in b if x[0] >= p["vu"]]
        p["barres"] += len(neuves)
        if neuves: p["vu"] = neuves[-1][0] + M15
        if p["barres"] >= DUREE and m["ouvert"]:
            for k, j in a["jambes"].items():
                if j["ouvert"]: self.fermer(j["id"]); clore(k, "?")
            return ev + [("TEMPS", px)], True
        return ev, False

    def tout_fermer(self, p):
        for j in p["auto"]["jambes"].values():
            if j["ouvert"]: self.fermer(j["id"])

BROKER = Courtier()

def par_jour(b):
    d = {}
    for t, o, h, l, c in b:
        j = t // 86400
        if j in d: d[j] = [j * 86400, d[j][1], max(d[j][2], h), min(d[j][3], l), c]
        else: d[j] = [j * 86400, o, h, l, c]
    return [d[k] for k in sorted(d)]

def donnees(actif, etat, now, force=None):
    """-> barres M15 cloturees, dernier prix, tendance jour, source"""
    src = "spot"
    if actif == "BTC":
        b, connu = bitstamp(M15, 1000), now
        jours = lambda: bitstamp(86400, 400)
    else:
        b = None
        if force == "capital" or (AUTO and not force):
            try:
                b, connu = BROKER.bougies(now, M15, "MINUTE_15", 70 * 86400, 10 * 86400), now; src = "capital"
                jours = lambda: BROKER.bougies(now, 86400, "DAY", 400 * 86400, 400 * 86400)
            except Exception as e:
                if force: raise
                b = None; src = "spot"; log("OR: Capital.com,", e)
        if not b and TD_KEY and force != "futures":
            try:
                b, connu = twelve("15min", 5000), now
                jours = lambda: par_jour(twelve("1h", 5000))
            except Exception as e:
                if force: raise   # un trade ouvert garde sa source de prix
                log("OR: secours Yahoo,", e)
        if not b:
            b, connu = yahoo("15m", "60d"); src = "futures"
            b = [x for x in b if x[0] % M15 == 0]
            jours = lambda: par_jour(yahoo("1d", "2y")[0])
    if len(b) < 700: raise RuntimeError(f"{actif}: historique trop court ({len(b)})")
    prix = b[-1][4]
    b = [x for x in b if x[0] + M15 <= connu]
    # tendance du jour : recalculee une fois par jour, sur des jours termines
    jour, cle = now // 86400, f"{actif}:{src}"
    t = etat["tendance"].get(cle)
    if not t or t["jour"] != jour:
        j = [x for x in jours() if x[0] // 86400 < jour]
        if len(j) < 150: raise RuntimeError(f"{actif}: {len(j)} jours, il en faut 150")
        t = etat["tendance"][cle] = {"jour": jour, "sens": tendance(j)}
    return b, prix, t["sens"], src

# ---------- strategie ----------
def ema(v, n):
    a, o = 2 / (n + 1), [v[0]]
    for x in v[1:]: o.append(o[-1] + a * (x - o[-1]))
    return o

def tendance(jours):
    c = [x[4] for x in jours]
    e20, e50 = ema(c, 20)[-1], ema(c, 50)[-1]
    return 1 if e20 > e50 and c[-1] > e50 else -1 if e20 < e50 and c[-1] < e50 else 0

def tendance_h4(b):
    """Tendance sur les bougies H4 terminees, reconstruites depuis le M15."""
    d, fin = {}, b[-1][0] + M15
    for t, o, h, l, c in b:
        k = t // 14400
        if (k + 1) * 14400 > fin: break
        d[k] = [k, d[k][1], max(d[k][2], h), min(d[k][3], l), c] if k in d else [k, o, h, l, c]
    v = [d[k] for k in sorted(d)]
    if len(v) < 150: raise RuntimeError(f"{len(v)} bougies H4, il en faut 150")
    c = [x[4] for x in v]; e20, e50, a = ema(c, 20)[-1], ema(c, 50)[-1], liste_atr(v)[-1]
    f = (e20 - e50) / a
    return 1 if f > .5 and c[-1] > e50 else -1 if f < -.5 and c[-1] < e50 else 0

def liste_atr(b, n=14):
    o, a, p = [], None, b[0][4]
    for _, _, h, l, c in b:
        tr = max(h - l, abs(h - p), abs(l - p)); p = c
        a = tr if a is None else a + (tr - a) / n
        o.append(a)
    return o

def signal(b, i, atr, tend, canal):
    """Cassure du plus haut / plus bas recent, dans le sens de la tendance."""
    if i < canal or not tend: return 0
    t, o, _, _, c = b[i]
    if not H_DEB <= t % 86400 // 3600 < H_FIN: return 0
    if tend > 0 and c > max(x[2] for x in b[i - canal:i]) and c - o > .5 * atr: return 1
    if tend < 0 and c < min(x[3] for x in b[i - canal:i]) and o - c > .5 * atr: return -1
    return 0

def ouvrir(actif, s, prix, atr, t, sl):
    r = sl * atr
    return dict(actif=actif, sens=s, entree=prix, risque=r, sl=prix - s * r, sl0=prix - s * r,
                tp1=prix + s * r * R1, tp2=prix + s * r * R2, t=t, vu=t, barres=0, moitie=False, gain=0.0)

def avancer(p, x):
    """Fait avancer le trade d'une bougie. En cas de doute, le stop passe avant l'objectif."""
    _, o, h, l, c = x
    s, ev, part = p["sens"], [], .5 if p["moitie"] else 1.
    p["barres"] += 1; p["vu"] = x[0] + M15
    if (l <= p["sl"]) if s > 0 else (h >= p["sl"]):
        px = min(p["sl"], o) if s > 0 else max(p["sl"], o)
        p["gain"] += part * s * (px - p["entree"]) / p["risque"]
        return [("BE" if p["moitie"] else "SL", px)], True
    if not p["moitie"] and ((h >= p["tp1"]) if s > 0 else (l <= p["tp1"])):
        p["moitie"] = True; p["gain"] += .5 * R1; p["sl"] = p["entree"]; ev.append(("TP1", p["tp1"]))
    if p["moitie"] and ((h >= p["tp2"]) if s > 0 else (l <= p["tp2"])):
        p["gain"] += .5 * R2
        return ev + [("TP2", p["tp2"])], True
    if p["barres"] >= DUREE:
        p["gain"] += (.5 if p["moitie"] else 1.) * s * (c - p["entree"]) / p["risque"]
        return ev + [("TEMPS", c)], True
    return ev, False

# ---------- annonces et actualite ----------
def annonces(etat, now):
    c = etat["annonces"]
    if now - c.get("t", 0) > 3 * 3600 and now - c.get("essai", 0) > 1800:
        c["essai"] = now
        try:
            r = json.loads(http("https://nfs.faireconomy.media/ff_calendar_thisweek.json"))
            c["liste"] = [[int(dt.datetime.fromisoformat(x["date"]).timestamp()), x["title"]]
                          for x in r if x["country"] in ("USD", "All") and x["impact"] == "High"]
            c["t"] = now
        except Exception as e: log("calendrier:", e)
    return c.get("liste", []), now - c.get("t", 0) < 24 * 3600

MOTS = ("war", "missile", "airstrike", "invasion", "sanctions", "ceasefire", "tariff", "nuclear", "attack", "emergency rate")
def geopolitique(now, depuis="3h", n=2):
    try:
        q = urllib.parse.quote(f"(gold OR bitcoin OR markets) (war OR sanctions OR tariff OR ceasefire OR attack) when:{depuis}")
        r = ET.fromstring(http(f"https://news.google.com/rss/search?q={q}&hl=en-US&gl=US&ceid=US:en", timeout=10))
        ti = [x.findtext("title") or "" for x in r.iter("item")]
        return [x for x in ti if any(m in x.lower() for m in MOTS)][:n]
    except Exception as e:
        log("actualite:", e); return []

# ---------- point marches (information, pas des signaux) ----------
MARCHES = [("Or", "GC=F"), ("Argent", "SI=F"), ("Pétrole", "CL=F"), ("Bitcoin", "BTC-USD"), ("Ethereum", "ETH-USD"),
           ("EUR/USD", "EURUSD=X"), ("GBP/USD", "GBPUSD=X"), ("USD/JPY", "JPY=X"),
           ("Nasdaq 100", "^NDX"), ("S&P 500", "^GSPC"), ("CAC 40", "^FCHI"), ("DAX", "^GDAXI")]
def msg_marches(etat, now):
    t = [f"🌍 <b>Point marchés du {paris(now):%d/%m}</b>", "<i>Information, pas des signaux</i>", ""]
    for nom, code in MARCHES:
        try:
            j = yahoo("1d", "1y", code)[0]; c = j[-1][4]; v = (c / j[-2][4] - 1) * 100
            fini = [x for x in j if x[0] // 86400 < now // 86400]
            haut, bas = max(x[2] for x in fini[-20:]), min(x[3] for x in fini[-20:])
            ic = {1: "↗️", -1: "↘️", 0: "➡️"}[tendance(fini)]
            ou = " | au plus haut de 20 jours" if c >= haut else " | au plus bas de 20 jours" if c <= bas else ""
            t.append(f"{ic} {html.escape(nom)} : {nb(c, 4 if c < 10 else 2)} ({v:+.1f} %){ou}")
        except Exception as e: log(nom, e); t.append(f"▫️ {html.escape(nom)} : indisponible")
    l, ok = annonces(etat, now)
    l = [f"{paris(x):%H:%M} {html.escape(n)}" for x, n in l if x > now and paris(x).date() == paris(now).date()]
    t += ["", "<b>Annonces US du jour</b>"] + (l or ["Aucune grosse annonce" if ok else "Calendrier indisponible"])
    g = geopolitique(now, "24h", 4)
    return "\n".join(t + ["", "<b>Géopolitique</b>"] + (["• " + html.escape(x[:120]) for x in g] or ["Rien de notable trouvé"]))

# ---------- messages ----------
def lots(actif, risque, r):
    b = r["capital"] * r["pct"] / 100
    un = risque * ACTIFS[actif]["contrat"]
    return b, math.floor(b / un * 100 + 1e-9) / 100, un

def msg_signal(p, r, src, alertes):
    a = ACTIFS[p["actif"]]; d = a["dec"]; s = p["sens"]
    b, l, un = lots(p["actif"], p["risque"], r)
    f = lambda k: f"<code>{p[k]:.{d}f}</code>  ({'+' if (p[k] - p['entree']) > 0 else '-'}{nb(abs(p[k] - p['entree']), d)} $)"
    t = [f"{'🟢 ACHAT' if s > 0 else '🔴 VENTE'}  {a['ico']} <b>{a['nom']}</b>", "",
         f"Entrée : <code>{p['entree']:.{d}f}</code>", f"Stop : {f('sl')}",
         f"TP1 : {f('tp1')} → ferme 50 %", f"TP2 : {f('tp2')} → ferme le reste", ""]
    if p.get("prevu_auto"): t.append("🤖 Ouverture automatique en démo…")
    elif l >= .01: t.append(f"Lots : <b>{l:.2f}</b>  (risque ≈ {nb(l * un)} $)")
    else: t.append(f"⛔ Trop gros pour {nb(r['capital'], 0)} $ : 0.01 lot risque {nb(un / 100)} $. Ne le prends pas.")
    t.append("Durée max : 48 h de marché")
    t.append("Après TP1 : stop au prix d'entrée")
    if src == "futures": t.append("ℹ️ Prix du contrat futures : pars de ton prix MT5 et reporte les écarts en $.")
    return "\n".join(t + [""] * bool(alertes) + ["⚠️ " + html.escape(x) for x in alertes])

EV = {"TP1": "✅ TP1 touché : ferme 50 % et mets le stop à l'entrée", "TP2": "🏆 TP2 touché : trade terminé",
      "SL": "❌ Stop touché : trade terminé", "BE": "➖ Stop à l'entrée touché : trade terminé",
      "MAIN": "✋ Position fermée chez le courtier",
      "TEMPS": "⏱ Durée max atteinte : ferme le trade"}
def msg_suivi(p, ev, px, fini):
    if p.get("auto"):
        t = {"TP1": "✅ TP1 : 50 % fermés, " + ("stop à l'entrée" if p["auto"]["be"] else "stop à remonter"), "TEMPS": "⏱ Durée max : trade fermé"}.get(ev, EV[ev])
        return f"🤖 {t}\n🥇 XAUUSD à <code>{px:.2f}</code>" + (f"\nRésultat : <b>{p['gain']:+.2f} R</b> environ" if fini else "")
    a = ACTIFS[p["actif"]]
    t = f"{EV[ev]}\n{a['ico']} {a['nom']} à <code>{px:.{a['dec']}f}</code>"
    return t + (f"\nRésultat : <b>{p['gain']:+.2f} R</b> (hors frais)" if fini else "")

def stats(h):
    if not h: return "Aucun trade terminé."
    g = [x["gain"] for x in h]; pos, neg = sum(x for x in g if x > 0), -sum(x for x in g if x < 0)
    pf = f"{pos / neg:.2f}" if neg else "-"
    return (f"Trades : {len(g)}\nGagnants : {sum(x > 0 for x in g) / len(g) * 100:.0f} %\n"
            f"Total : <b>{sum(g):+.2f} R</b> (hors frais)\nGains / pertes : {pf}"
            + ("\n<i>Moins de 30 trades : trop peu pour conclure.</i>" if len(g) < 30 else ""))

def msg_statut(etat):
    t = ["<b>Trades en cours</b>"]
    for p in etat["trades"].values():
        a = ACTIFS[p["actif"]]; d = a["dec"]
        t.append(f"{a['ico']} {'ACHAT' if p['sens'] > 0 else 'VENTE'} à {p['entree']:.{d}f} | stop {p['sl']:.{d}f} | "
                 + (f"TP2 {p['tp2']:.{d}f}" if p["moitie"] else f"TP1 {p['tp1']:.{d}f}"))
    if len(t) == 1: t.append("Aucun")
    n = {1: "hausse", -1: "baisse", 0: "neutre"}
    t += ["", "<b>Tendance du jour</b>"] + [f"{k.split(':')[0]} : {n[v['sens']]}" for k, v in etat["tendance"].items()]
    r = etat["reglages"]
    t += ["", f"Capital {nb(r['capital'], 0)} $ | risque {r['pct']:g} % | mode {r.get('mode', 'actif')} | auto démo {('oui' if r['auto'] else 'non') if AUTO else 'non relié'} | signaux {'en pause' if r['pause'] else 'actifs'}"]
    return "\n".join(t)

AIDE = ("/statut : trades en cours et tendance\n/bilan : résultats\n/annonces : grosses annonces US\n"
        "/marches : point sur 12 marchés\n/mode actif ou /mode calme : plus ou moins de signaux sur l'or\n/auto on ou /auto off : trades automatiques en démo\n/fermer : ferme le trade automatique\n/capital 1000 : ton solde en $\n/risque 1 : % risqué par trade (2 max)\n/pause et /reprendre")

# ---------- etat ----------
def lire_etat():
    e = json.load(open(ETAT, encoding="utf-8")) if os.path.exists(ETAT) else {}
    for k, v in dict(trades={}, vu={}, tendance={}, annonces={}, histo=[], alertes=[], offset=0, bilan="", matin="", pannes={},
                     reglages=dict(capital=float(env("CAPITAL", "1000")), pct=min(2., float(env("RISQUE", "1"))), pause=False, mode="actif", auto=True)).items():
        e.setdefault(k, v)
    e["reglages"].setdefault("auto", True)
    return e

def sauver(e):
    with open(ETAT + ".tmp", "w", encoding="utf-8") as f: json.dump(e, f, ensure_ascii=False, indent=1, sort_keys=True)
    os.replace(ETAT + ".tmp", ETAT)

def noter(p, fin):
    neuf = not os.path.exists(JOURNAL)
    with open(JOURNAL, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if neuf: w.writerow("ouverture fermeture actif sens entree stop tp1 tp2 fin resultat_R".split())
        q = lambda t: paris(t).strftime("%Y-%m-%d %H:%M")
        w.writerow([q(p["t"]), q(p["vu"]), p["actif"], "achat" if p["sens"] > 0 else "vente",
                    *(round(p[k], 2) for k in ("entree", "sl0", "tp1", "tp2")), fin, round(p["gain"], 3)])

# ---------- boucle ----------
def analyser(actif, etat, now):
    p = etat["trades"].get(actif)
    b, prix, tend, src = donnees(actif, etat, now, p and p["src"])
    if p:
        if b[0][0] > p["vu"]:   # bot arrete trop longtemps : on ne devine pas le resultat
            envoyer(f"⚠️ {actif} : suivi perdu (bot arrêté trop longtemps). Vérifie ce trade chez ton courtier.", p.get("msg"))
            del etat["trades"][actif]; sauver(etat); return
        for x in [None] if p.get("auto") else b:
            if x and x[0] < p["vu"]: continue
            ev, fini = BROKER.suivre(p, b) if x is None else avancer(p, x)
            for k, (nom, px) in enumerate(ev):
                envoyer(msg_suivi(p, nom, px, fini and k == len(ev) - 1), p.get("msg"))
            if fini:
                if p.get("auto"):
                    try:
                        v, d = BROKER.solde(); envoyer(f"💼 Solde démo : {nb(v)} {d} (avant ce trade : {nb(p['auto']['solde'])})")
                    except Exception as e: log("solde:", e)
                noter(p, ev[-1][0])
                etat["histo"].append({k: p[k] for k in ("actif", "sens", "t", "vu", "gain")} | {"auto": bool(p.get("auto"))})
                del etat["trades"][actif]
            sauver(etat)
            if fini: break
    dern = b[-1][0]
    if etat["vu"].get(actif, 0) >= dern: return
    etat["vu"][actif] = dern
    if actif in etat["trades"] or etat["reglages"]["pause"]: return
    g = regle(actif, etat["reglages"]); atr = liste_atr(b)[-1]
    if g["h4"]: tend = tendance_h4(b)
    s = signal(b, len(b) - 1, atr, tend, g["canal"])
    if not s: return
    # --- relecture avant envoi ---
    refus = []
    if now - (dern + M15) > 40 * 60: refus.append("signal trop vieux")
    if abs(prix - b[-1][4]) > atr: refus.append("le prix a déjà bougé")
    p = ouvrir(actif, s, prix, atr, now // M15 * M15, g["sl"])
    if not (p["sl"] < p["entree"] < p["tp1"] < p["tp2"] if s > 0 else p["sl"] > p["entree"] > p["tp1"] > p["tp2"] > 0): refus.append("niveaux incohérents")
    if not .0005 < p["risque"] / prix < .15: refus.append("stop anormal")
    liste, frais = annonces(etat, now)
    proche = [x for t, x in liste if -15 * 60 <= t - now <= 30 * 60]
    if proche: refus.append("annonce : " + proche[0])
    if refus: return log(actif, "signal refusé :", ", ".join(refus))
    al = [f"Annonce {paris(t).strftime('%a %H:%M').replace('Mon','lun.').replace('Tue','mar.').replace('Wed','mer.').replace('Thu','jeu.').replace('Fri','ven.')} : {x}" for t, x in liste if 0 < t - now <= 24 * 3600][:2]
    if not frais: al.append("Calendrier indisponible : vérifie les annonces toi-même")
    al += ["Actu : " + x[:110] for x in geopolitique(now)]
    p["src"] = src
    jour = lambda t: paris(t).date()
    pertes = sum(x["gain"] < 0 for x in etat["histo"] if x.get("auto") and jour(x["vu"]) == jour(now))
    p["prevu_auto"] = src == "capital" and etat["reglages"]["auto"] and pertes < 2
    p["msg"] = envoyer(msg_signal(p, etat["reglages"], src, al))
    etat["trades"][actif] = p
    sauver(etat)
    log(actif, "signal envoyé")
    if p.pop("prevu_auto"):
        try:
            BROKER.ouvrir(p, etat["reglages"], etat); a = p["auto"]
            t = f"🤖 <b>Ouvert en démo</b> : 2 x {a['taille']:g} à <code>{p['entree']:.2f}</code>\nStop, TP1 et TP2 sont chez le courtier."
        except Exception as e:
            log("ouverture:", e)
            flou = p.pop("auto", None) or {}
            if flou.get("jambes") or flou.get("doute"): t = "⚠️ Ouverture incomplète. Vérifie l'app Capital.com."
            else: t = f"🤖 Pas ouvert en démo : {html.escape(str(e))}\nJe suis quand même le signal."
        sauver(etat); envoyer(t, p["msg"])
    elif pertes >= 2 and etat["reglages"]["auto"] and src == "capital": envoyer("🤖 Pas ouvert : 2 pertes aujourd'hui, automatique en pause jusqu'à demain.", p["msg"])

def marche(etat, now):
    for a in ACTIFS:
        for essai in range(2):
            try:
                analyser(a, etat, now); etat["pannes"].pop(a, None); break
            except Exception as e:
                log(a, "erreur:", e)
                if essai == 0: time.sleep(5); continue
                q = etat["pannes"].setdefault(a, {"t": now, "dit": False})
                if now - q["t"] >= 3600 and not q["dit"]:
                    q["dit"] = True
                    try: envoyer(f"⚠️ {a} : données indisponibles depuis 1 h. Surveille ton trade chez ton courtier.")
                    except Exception as e2: log(e2)
        sauver(etat)

def rappels(etat, now):
    liste, _ = annonces(etat, now)
    for t, x in liste:
        k = f"{t}:{x}"
        if 0 < t - now <= 35 * 60 and k not in etat["alertes"]:
            envoyer(f"📅 <b>{html.escape(x)}</b> à {paris(t):%H:%M}\nPas de nouveau signal jusqu'à 15 min après.")
            etat["alertes"] = (etat["alertes"] + [k])[-50:]; sauver(etat)
    p = paris(now); j = f"{p:%Y-%m-%d}"
    if 8 <= p.hour < 12 and p.weekday() < 5 and etat["matin"] != j:
        envoyer(msg_marches(etat, now)); etat["matin"] = j; sauver(etat)
    if p.hour >= 18 and etat["bilan"] != j:
        du = [x for x in etat["histo"] if paris(x["vu"]).strftime("%Y-%m-%d") == j]
        envoyer(f"📊 <b>Bilan du {p:%d/%m}</b>\nTerminés aujourd'hui : {len(du)} ({sum(x['gain'] for x in du):+.2f} R)\n\n"
                + msg_statut(etat) + "\n\n<b>Depuis le début</b>\n" + stats(etat["histo"]))
        etat["bilan"] = j; sauver(etat)

def commande(etat, txt, now):
    m = txt.split(); c = m[0].split("@")[0].lower(); r = etat["reglages"]
    def val(lo, hi):
        try: v = float(m[1].replace(",", "."))
        except (IndexError, ValueError): return None
        return v if lo <= v <= hi else None
    if c == "/statut": return msg_statut(etat)
    if c == "/bilan": return "📊 <b>Bilan</b>\n" + stats(etat["histo"])
    if c == "/annonces":
        l, ok = annonces(etat, now)
        l = [f"{paris(t):%d/%m %H:%M} : {html.escape(x)}" for t, x in l if t > now]
        return "\n".join(l) if l else "Aucune grosse annonce US d'ici la fin de semaine." if ok else "Calendrier indisponible."
    if c == "/capital":
        v = val(1, 1e7)
        if v is None: return "Exemple : /capital 1000"
        r["capital"] = v; return f"Capital : {nb(v, 0)} $"
    if c == "/risque":
        v = val(.1, 2)
        if v is None: return "Exemple : /risque 1 (entre 0.1 et 2)"
        r["pct"] = v; return f"Risque : {v:g} % par trade"
    if c == "/marches": return msg_marches(etat, now)
    if c == "/auto":
        if len(m) < 2 or m[1].lower() not in ("on", "off"): return "Exemple : /auto on ou /auto off"
        r["auto"] = m[1].lower() == "on"
        return ("🤖 Automatique activé (démo)." if AUTO else "Il manque les 3 secrets Capital.com.") if r["auto"] else "🤖 Automatique coupé. Un trade déjà ouvert reste géré."
    if c == "/fermer":
        p = etat["trades"].get("OR")
        if not p or not p.get("auto"): return "Aucun trade automatique ouvert."
        BROKER.tout_fermer(p); return "Fermeture demandée. Confirmation dans le prochain message."
    if c == "/mode":
        if len(m) < 2 or m[1].lower() not in ("actif", "calme"): return "Exemple : /mode actif ou /mode calme"
        r["mode"] = m[1].lower(); return f"Mode {r['mode']} pour l'or."
    if c in ("/pause", "/reprendre"):
        r["pause"] = c == "/pause"
        return "⏸ Signaux en pause. Les trades en cours restent suivis." if r["pause"] else "▶️ Signaux actifs."
    return AIDE

def commandes(etat, now, attente=0):
    for u in maj(etat["offset"], attente):
        etat["offset"] = u["update_id"] + 1; m = u.get("message") or {}
        if str(m.get("chat", {}).get("id")) == CHAT and (m.get("text") or "").startswith("/"):
            try: envoyer(commande(etat, m["text"], now))
            except Exception as e: log("commande:", e)
        sauver(etat)

def maj(offset, attente):
    try:
        return json.loads(http(f"https://api.telegram.org/bot{TOKEN}/getUpdates",
                               dict(offset=offset, timeout=attente, allowed_updates=["message"]), attente + 15))["result"]
    except Exception as e:
        log("getUpdates:", e); time.sleep(5 if attente else 0); return []

def passage(etat):
    now = int(time.time())
    marche(etat, now)
    try: rappels(etat, now)
    except Exception as e: log("rappels:", e)
    sauver(etat)

def test():
    ok = True
    for nom, f in (("Telegram", lambda: envoyer("✅ Le bot est bien connecté.\n\n" + AIDE)),
                   ("BTC", lambda: donnees("BTC", lire_etat(), int(time.time()))[1:]),
                   ("OR", lambda: donnees("OR", lire_etat(), int(time.time()))[1:]),
                   *([("Capital.com démo", lambda: (BROKER.solde(), BROKER.marche()))] if AUTO else []),
                   ("Annonces", lambda: annonces(lire_etat(), int(time.time()))[1])):
        try:
            r = f(); bon = r is not False
            print("OK    " if bon else "ECHEC ", nom, r if nom[:3] in ("BTC", "OR", "Cap") else "")
        except Exception as e: bon = False; log("ECHEC ", nom, e)
        ok &= bon
    if not TD_KEY: print("INFO   sans TWELVEDATA_KEY, l'or vient du contrat futures Yahoo (différé).")
    sys.exit(not ok)

if __name__ == "__main__":
    if not TOKEN or not CHAT: sys.exit("Il manque TELEGRAM_TOKEN ou TELEGRAM_CHAT_ID.")
    if "--test" in sys.argv: test()
    etat = lire_etat()
    if "--once" in sys.argv:
        commandes(etat, int(time.time())); passage(etat); sys.exit()
    log("Bot démarré"); fait = 0
    while True:
        try:
            now = int(time.time())
            if now // M15 != fait and now % M15 >= 45: fait = now // M15; passage(etat)
            commandes(etat, now, 20)
        except KeyboardInterrupt: break
        except Exception as e: log("erreur:", e); time.sleep(10)
