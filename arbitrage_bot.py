"""Bot sure bet per odss-api.com (bookmaker italiani).

Scarica le quote, cerca gli arbitraggi e ti scrive su Telegram.
Non piazza nessuna scommessa. Ogni pagina di quote costa 1 richiesta
del piano gratuito (500 al mese): lancialo a mano quando vuoi controllare.
"""
import json
import os
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone

import requests

BASE = "https://odss-api.com/api/v1"
KEY = os.environ.get("ODDS_API_KEY", "")
TOKEN = os.environ.get("TG_TOKEN", "")
CHAT = os.environ.get("TG_CHAT", "")
TEST = os.environ.get("TEST") == "1"

SPORT = os.environ.get("SPORT", "calcio").strip()
MARKET = os.environ.get("MARKET", "").strip()       # vuoto o "tutti" = tutti i mercati
if MARKET.lower() in ("tutti", "all"):
    MARKET = ""
PAGES = int(os.environ.get("PAGES", "3"))            # pagine da 500 righe = richieste usate
# Pezzi di nome (chiave) dei bookmaker su cui hai un conto
BOOKS = [b.strip().lower() for b in os.environ.get(
    "BOOKMAKERS",
    "sisal,snai,goldbet,eurobet,lottomatica,planetwin,bwin,888,dazn,eplay,betfair",
).split(",") if b.strip()]
MIN_PROFIT = float(os.environ.get("MIN_PROFIT", "0.3"))   # % minima
MAX_PROFIT = float(os.environ.get("MAX_PROFIT", "8"))     # sopra = sospetta
MAX_AGE_MIN = float(os.environ.get("MAX_AGE_MIN", "5"))   # quote più vecchie scartate
MAX_GAP_MIN = float(os.environ.get("MAX_GAP_MIN", "3"))   # distanza massima tra gli aggiornamenti delle quote usate
ROUND_TO = float(os.environ.get("ROUND_TO", "0.5"))       # arrotonda le puntate (0.5 = 49,50 / 50,00; 1 = euro interi; 0 = no)
MIN_START_MIN = float(os.environ.get("MIN_START_MIN", "10"))  # partite che iniziano troppo presto scartate
TOTAL = float(os.environ.get("TOTAL", "100"))             # € da ripartire
MAX_SHOWN = int(os.environ.get("MAX_SHOWN", "5"))
USE_EXCHANGE = os.environ.get("USE_EXCHANGE", "1") == "1"         # Betfair Exchange incluso
EX_COMMISSION = float(os.environ.get("EX_COMMISSION", "5")) / 100  # commissione sulle vincite

# Solo esiti che si escludono a vicenda e coprono tutti i casi.
# Esclude di proposito doppia chance, risultato esatto e simili.
VALID_SETS = [
    {"HOME", "DRAW", "AWAY"},
    {"HOME", "AWAY"},
    {"OVER", "UNDER"},
    {"YES", "NO"},
    {"GG", "NG"},
    {"ODD", "EVEN"},
]
NAMES_IT = {"HOME": "1", "DRAW": "X", "AWAY": "2", "OVER": "Over", "UNDER": "Under",
            "YES": "Sì", "NO": "No", "GG": "Gol", "NG": "NoGol", "ODD": "Dispari", "EVEN": "Pari"}
ORDER = ["HOME", "DRAW", "AWAY", "OVER", "UNDER", "YES", "NO", "GG", "NG", "ODD", "EVEN"]
THREE_WAY_HINTS = ("1x2", "3way", "three", "esito")
# Mercati considerati sicuri per le sure bet. Esclusi di proposito: statistiche
# dei giocatori (regole diverse se il giocatore non gioca), totali squadra,
# handicap, doppia chance, angoli e tiri (conteggi che possono differire).
SAFE_MARKETS = {m.strip().lower() for m in os.environ.get(
    "SAFE_MARKETS", "1x2,ou,btts,dnb,odd_even").split(",") if m.strip()}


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


def price(x):
    try:
        v = float(str(x).replace(",", "."))
    except (TypeError, ValueError):
        return None
    return v if v > 1 else None


def ts(v):
    if not v:
        return None
    try:
        d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def is_exchange(b):
    key = str(b.get("key", "")).lower()
    return bool(b.get("is_exchange")) or "exchange" in key


def book_ok(b):
    key = str(b.get("key", "")).lower()
    if is_exchange(b) and not USE_EXCHANGE:
        return False
    if b.get("playable_it") is False:
        return False
    return "*" in BOOKS or any(x in key for x in BOOKS)


def market_label(row):
    parts = [str(row.get("market") or "?")]
    if row.get("line") not in (None, ""):
        parts.append(str(row["line"]))
    if row.get("period") and row["period"] != "full_time":
        parts.append(str(row["period"]))
    return " ".join(parts)


def analyze(rows, stats):
    now = datetime.now(timezone.utc)
    max_age = timedelta(minutes=MAX_AGE_MIN)
    arbs = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        stats["righe"] += 1
        stats["mercati_visti"][str(row.get("market"))] += 1
        for b in row.get("bookmakers") or []:
            if isinstance(b, dict) and is_exchange(b):
                stats["exchange_visti"][(str(b.get("key")), b.get("playable_it"))] += 1
        start = ts(row.get("commence_time"))
        if row.get("state") not in (None, "prematch"):
            continue
        if start and start - now < timedelta(minutes=MIN_START_MIN):
            continue
        best = {}
        n_books = 0
        for b in row.get("bookmakers") or []:
            if not isinstance(b, dict) or not book_ok(b):
                continue
            upd = ts(b.get("last_update"))
            if upd is None or now - upd > max_age:
                continue  # quota senza orario o troppo vecchia: potrebbe non esserci più
            outs = b.get("outcomes")
            if not isinstance(outs, dict):
                continue
            suspended = {str(s).upper() for s in (b.get("suspended") or [])}
            ex = is_exchange(b)
            n_books += 1
            for label, p in outs.items():
                lab = str(label).upper()
                p = price(p)
                if p is None or lab in suspended:
                    continue
                # Sull'exchange la commissione riduce la vincita: quota netta
                eff = 1 + (p - 1) * (1 - EX_COMMISSION) if ex else p
                if lab not in best or eff > best[lab][0]:
                    best[lab] = (eff, str(b.get("key")), upd, p, ex)
        if n_books < 2:
            continue
        stats["confrontabili"] += 1
        if str(row.get("market") or "").lower() not in SAFE_MARKETS:
            continue
        labels = set(best)
        if labels not in VALID_SETS:
            continue
        mkt = str(row.get("market") or "").lower()
        if labels == {"HOME", "AWAY"} and any(h in mkt for h in THREE_WAY_HINTS):
            continue  # manca il pareggio: non è una copertura completa
        if len({v[1] for v in best.values()}) < 2:
            continue  # tutte le quote migliori dallo stesso bookmaker
        times = [v[2] for v in best.values()]
        if (max(times) - min(times)).total_seconds() > MAX_GAP_MIN * 60:
            continue  # quote lette in momenti troppo diversi
        s = sum(1 / v[0] for v in best.values())
        if s >= 1:
            continue
        profit = (1 / s - 1) * 100
        if profit < MIN_PROFIT:
            continue
        legs = [(NAMES_IT.get(l, l), *best[l]) for l in sorted(best, key=ORDER.index)]
        arbs.append({
            "profit": profit,
            "title": row.get("event") or f"{row.get('home_team')} - {row.get('away_team')}",
            "league": row.get("league") or "",
            "start": start,
            "market": market_label(row),
            "legs": legs,
            "s": s,
        })
    return arbs


def round_stakes(a):
    """Puntate arrotondate (meno riconoscibili) e guadagno minimo reale."""
    raw = [TOTAL / a["s"] / leg[1] for leg in a["legs"]]
    if ROUND_TO <= 0:
        stakes = raw
    else:
        stakes = [max(ROUND_TO, round(x / ROUND_TO) * ROUND_TO) for x in raw]
    spent = sum(stakes)
    worst = min(st * leg[1] for st, leg in zip(stakes, a["legs"])) - spent
    return stakes, spent, worst


def ago(upd, now):
    if not upd:
        return "ora sconosciuta"
    m = int((now - upd).total_seconds() // 60)
    return "aggiornata ora" if m < 1 else f"aggiornata {m} min fa"


def format_arb(a):
    now = datetime.now(timezone.utc)
    stakes, spent, worst = round_stakes(a)
    ok = a["profit"] <= MAX_PROFIT
    head = ("SURE BET" if ok else "DA VERIFICARE (margine anomalo)") + f" +{a['profit']:.2f}%"
    when = ""
    if a["start"]:
        when = " (" + a["start"].astimezone(timezone(timedelta(hours=1))).strftime("%d/%m %H:%M") + ")"
    lines = [head, f"{a['title']}{when}", a["league"], "Mercato: " + a["market"]]
    has_ex = False
    for stake, (label, eff, book, upd, quoted, ex) in zip(stakes, a["legs"]):
        where = f"{book} (exchange, PUNTA non banca)" if ex else book
        has_ex = has_ex or ex
        lines.append(f"- {label} su {where} a {eur(quoted)}: punta € {eur(stake)} ({ago(upd, now)})")
    lines.append(f"Spendi € {eur(spent)}, guadagno minimo € {eur(worst)} comunque vada.")
    if worst <= 0:
        lines.append("Con le puntate arrotondate il guadagno sparisce: non conviene.")
    if has_ex:
        lines.append(f"Calcolato con commissione exchange del {EX_COMMISSION*100:.0f}%. "
                     "Controlla che ci sia abbastanza liquidità a quella quota.")
    if not ok:
        lines.append("Margine troppo alto: di solito è un errore di quota, rischia di essere annullata.")
    lines.append("Apri ENTRAMBE le app: se una quota è sparita o cambiata, non puntare.")
    return "\n".join(l for l in lines if l)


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
        print(f"Errore {r.status_code} su {path}: {r.text[:500]}")
        r.raise_for_status()
    return r.json()


def main():
    if not KEY:
        sys.exit("Manca ODDS_API_KEY.")

    if MARKET and MARKET.lower() not in SAFE_MARKETS:
        print(f"Attenzione: il mercato {MARKET} non è tra quelli sicuri, non darà sure bet.")
    stats = {"righe": 0, "confrontabili": 0, "mercati_visti": Counter(),
             "exchange_visti": Counter()}
    arbs, total_rows, used = [], None, 0
    for page in range(PAGES):
        params = {"sport": SPORT, "offset": page * 500}
        if MARKET:
            params["market"] = MARKET
        try:
            data = call("/odds", **params)
        except requests.HTTPError:
            if page == 0:
                raise
            break  # se l'offset non è accettato, teniamo la prima pagina
        used += 1
        rows = data.get("odds") if isinstance(data, dict) else data
        rows = rows or []
        if isinstance(data, dict):
            total_rows = data.get("count", total_rows)
        if page == 0 and TEST:
            print("Esempio risposta:", json.dumps(data, ensure_ascii=False)[:1500])
        arbs += analyze(rows, stats)
        if len(rows) < 500:
            break

    print("Mercati visti:", stats["mercati_visti"].most_common(30))
    print("Exchange visti (chiave, giocabile in Italia):", stats["exchange_visti"].most_common(10))
    arbs.sort(key=lambda a: -a["profit"])
    summary = (f"{stats['righe']} quote lette su {total_rows or '?'} disponibili, "
               f"{stats['confrontabili']} confrontabili tra i tuoi bookmaker, "
               f"{used} richieste usate.")
    summary = f"Mercato: {MARKET or 'tutti'}. " + summary
    if arbs:
        tg(f"Trovate {len(arbs)} possibili sure bet. {summary}\n"
           "Ricontrolla sempre le quote nelle app prima di puntare.")
        for a in arbs[:MAX_SHOWN]:
            tg(format_arb(a))
    else:
        tg(f"Nessuna sure bet adesso. {summary}")


if __name__ == "__main__":
    main()
