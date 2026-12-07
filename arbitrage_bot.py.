"""Bot sure bet per odss-api.com (bookmaker italiani).

Scarica le quote, cerca da solo gli arbitraggi e ti scrive su Telegram.
Non piazza nessuna scommessa. Ogni esecuzione usa poche richieste del
piano gratuito (500 al mese): lancialo a mano quando vuoi controllare.
"""
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone

import requests

BASE = "https://odss-api.com/api/v1"
KEY = os.environ.get("ODDS_API_KEY", "")
TOKEN = os.environ.get("TG_TOKEN", "")
CHAT = os.environ.get("TG_CHAT", "")
TEST = os.environ.get("TEST") == "1"

# Sport da controllare: ogni sport costa 1 richiesta per esecuzione.
SPORTS = [s.strip() for s in os.environ.get("SPORTS", "calcio").split(",") if s.strip()]
# Vuoto = tutti i mercati in una sola richiesta. Esempio: 1x2
MARKET = os.environ.get("MARKET", "").strip()
# Pezzi di nome dei bookmaker da usare ("*" = tutti)
BOOKS = [b.strip().lower() for b in os.environ.get(
    "BOOKMAKERS",
    "sisal,snai,goldbet,eurobet,lottomatica,planetwin,bwin,888,dazn,eplay,betfair",
).split(",") if b.strip()]
ALLOW_EXCHANGE = os.environ.get("ALLOW_EXCHANGE") == "1"
MIN_PROFIT = float(os.environ.get("MIN_PROFIT", "0.3"))   # % minima
MAX_PROFIT = float(os.environ.get("MAX_PROFIT", "8"))     # sopra = sospetta
MAX_AGE_MIN = float(os.environ.get("MAX_AGE_MIN", "20"))  # quote più vecchie scartate
TOTAL = float(os.environ.get("TOTAL", "100"))             # € da ripartire
MAX_SHOWN = int(os.environ.get("MAX_SHOWN", "5"))


def tg(text):
    print(text)
    if not (TOKEN and CHAT):
        return
    try:
        requests.post(f"https://api.telegram.org/bot{TOKEN}/sendMessage",
                      data={"chat_id": CHAT, "text": text[:4000]}, timeout=30)
    except requests.RequestException as exc:
        print("Telegram non raggiungibile:", exc)


def eur(x):
    return f"{x:.2f}".replace(".", ",")


def num(x):
    try:
        v = float(str(x).replace(",", "."))
    except (TypeError, ValueError):
        return None
    return v if v > 1 else None


def ts(v):
    if v in (None, ""):
        return None
    try:
        if isinstance(v, (int, float)) or str(v).isdigit():
            n = float(v)
            n = n / 1000 if n > 1e12 else n
            return datetime.fromtimestamp(n, timezone.utc)
        d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except (ValueError, OverflowError, OSError):
        return None


def pick(d, *names):
    if isinstance(d, dict):
        for n in names:
            if d.get(n) not in (None, ""):
                return d[n]
    return None


def book_ok(key, entry):
    k = str(key).lower()
    if not ALLOW_EXCHANGE and ("exchange" in k or (isinstance(entry, dict) and entry.get("is_exchange"))):
        return False
    return "*" in BOOKS or any(b in k for b in BOOKS)


def rows_of(payload):
    if isinstance(payload, list):
        items = payload
    elif isinstance(payload, dict):
        items = []
        for k in ("data", "events", "results", "items", "odds"):
            if isinstance(payload.get(k), list):
                items = payload[k]
                break
    else:
        items = []
    return [i for i in items if isinstance(i, dict)]


def market_rows(item):
    ms = item.get("markets")
    if isinstance(ms, list):
        for m in ms:
            if isinstance(m, dict):
                yield m, str(pick(m, "market", "name", "key") or "?")
    else:
        yield item, str(item.get("market") or "?")


def books_of(row):
    b = row.get("bookmakers")
    if isinstance(b, dict):
        return [dict(v, key=k) for k, v in b.items() if isinstance(v, dict)]
    return [x for x in (b or []) if isinstance(x, dict)]


def outcomes_of(b):
    outs = pick(b, "outcomes", "odds", "prices")
    res = []
    if isinstance(outs, dict):
        for name, price in outs.items():
            res.append((name, price, None, None))
    elif isinstance(outs, list):
        for o in outs:
            if isinstance(o, dict):
                res.append((pick(o, "name", "outcome", "selection", "label", "key"),
                            pick(o, "price", "odds", "quote", "value"),
                            pick(o, "line", "point", "handicap", "hdp", "total"),
                            o.get("last_update")))
    return res


def split_ou(name):
    n = str(name).strip()
    low = n.lower()
    for w in ("over", "under", "più", "piu", "meno", "sopra", "sotto", "oltre"):
        if low.startswith(w):
            m = re.search(r"[-+]?\d+(?:[.,]\d+)?", n[len(w):])
            return w, (m.group(0).replace(",", ".") if m else "")
    return n, ""


def title_of(item):
    h = pick(item, "home", "home_team")
    a = pick(item, "away", "away_team")
    if h and a:
        return f"{h} - {a}"
    return str(pick(item, "event", "name", "title", "event_id") or "?")


def analyze(payload):
    """Restituisce (eventi letti, gruppi controllati, lista sure bet)."""
    now = datetime.now(timezone.utc)
    limit = timedelta(minutes=MAX_AGE_MIN)
    items = rows_of(payload)
    groups_n, arbs = 0, []
    for item in items:
        for row, market in market_rows(item):
            groups = {}
            for b in books_of(row):
                key = pick(b, "key", "name", "bookmaker")
                if key is None or not book_ok(key, b):
                    continue
                name = str(pick(b, "name") or key)
                upd_book = ts(b.get("last_update"))
                for oname, price, line, o_upd in outcomes_of(b):
                    p = num(price)
                    if p is None or oname is None:
                        continue
                    upd = ts(o_upd) or upd_book
                    if upd and now - upd > limit:
                        continue
                    label, ln = split_ou(oname)
                    ln = str(line) if line not in (None, "") else (ln or str(row.get("line") or ""))
                    g = groups.setdefault(ln, {})
                    if label not in g or p > g[label][0]:
                        g[label] = (p, name, upd)
            for ln, g in groups.items():
                groups_n += 1
                if len(g) not in (2, 3):
                    continue
                s = sum(1 / v[0] for v in g.values())
                if s >= 1:
                    continue
                profit = (1 / s - 1) * 100
                if profit < MIN_PROFIT:
                    continue
                arbs.append({
                    "profit": profit,
                    "title": title_of(item),
                    "start": ts(item.get("commence_time")),
                    "market": (market + " " + ln).strip(),
                    "legs": [(label, v[0], v[1], v[2]) for label, v in g.items()],
                    "s": s,
                })
    arbs.sort(key=lambda a: -a["profit"])
    return len(items), groups_n, arbs


def format_arb(a):
    ok = a["profit"] <= MAX_PROFIT
    head = ("SURE BET" if ok else "DA VERIFICARE (margine anomalo)") + f" +{a['profit']:.2f}%"
    lines = [head, a["title"]]
    if a["start"]:
        lines[-1] += " (" + a["start"].astimezone().strftime("%d/%m %H:%M") + ")"
    lines.append("Mercato: " + a["market"])
    for label, price, book, upd in a["legs"]:
        stake = TOTAL / a["s"] / price
        when = f", quota del {upd.astimezone().strftime('%H:%M')}" if upd else ""
        lines.append(f"- {label} su {book} a {eur(price)}: punta € {eur(stake)}{when}")
    lines.append(f"Su € {eur(TOTAL)} incassi € {eur(TOTAL / a['s'])} in ogni caso.")
    if not ok:
        lines.append("Margine troppo alto: di solito è un errore dei dati o un mercato incompleto.")
    return "\n".join(lines)


def call(path, key=True, **params):
    headers = {"x-api-key": KEY} if key else {}
    r = requests.get(BASE + path, params=params, headers=headers, timeout=60)
    if r.status_code == 401:
        tg("Chiave API non valida: controlla il segreto ODDS_API_KEY su GitHub.")
        sys.exit(1)
    if r.status_code == 429:
        tg("Limite di richieste raggiunto: riprova più tardi o il mese prossimo.")
        sys.exit(1)
    if not r.ok:
        print(f"Errore {r.status_code} su {path}: {r.text[:300]}")
        r.raise_for_status()
    return r.json()


def main():
    if not KEY:
        sys.exit("Manca ODDS_API_KEY.")

    if TEST:
        # Prova senza consumare richieste: dati finti dell'API.
        try:
            mock = call("/mock/odds", key=False)
            print("MOCK (inizio risposta):", json.dumps(mock, ensure_ascii=False)[:1500])
            n, g, arbs = analyze(mock)
            tg(f"Bot attivo. Prova con dati finti: {n} eventi letti, {g} mercati, {len(arbs)} sure bet.")
        except Exception as exc:  # la prova non deve fermare il resto
            tg(f"Bot attivo, ma la prova con dati finti è fallita: {exc}")

    tot_events, tot_groups, all_arbs = 0, 0, []
    for sport in SPORTS:
        params = {"sport": sport}
        if MARKET:
            params["market"] = MARKET
        payload = call("/odds", **params)
        n, g, arbs = analyze(payload)
        print(f"{sport}: {n} eventi, {g} mercati, {len(arbs)} sure bet")
        if n == 0:
            print("Nessun evento letto. Inizio risposta:", json.dumps(payload, ensure_ascii=False)[:1500])
        elif TEST:
            print("Esempio risposta:", json.dumps(payload, ensure_ascii=False)[:1500])
        tot_events += n
        tot_groups += g
        all_arbs += arbs

    all_arbs.sort(key=lambda a: -a["profit"])
    if all_arbs:
        tg(f"Trovate {len(all_arbs)} possibili sure bet ({tot_events} eventi controllati). "
           "Ricontrolla le quote nelle app prima di puntare.")
        for a in all_arbs[:MAX_SHOWN]:
            tg(format_arb(a))
    else:
        tg(f"Nessuna sure bet adesso ({tot_events} eventi e {tot_groups} mercati controllati).")


if __name__ == "__main__":
    main()
