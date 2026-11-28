"""Page Ranker: пошук по сторінках із БД. Чим частіше запит на сторінці, тим вища позиція.

Colab:  !pip install requests beautifulsoup4
Запуск: змініть URLS і QUERY внизу та виконайте файл.
"""
import csv
import re
import sqlite3
import time

import requests
from bs4 import BeautifulSoup

# ---------- Налаштування ----------
DB_PATH = "links.db"
REQUEST_TIMEOUT = 15
DELAY_SECONDS = 1.0
USER_AGENT = "PageRankerBot/1.0 (educational project; python-requests)"
WEIGHTS = {"title": 5, "h1": 3, "description": 2, "body": 1}  # вага збігу залежно від місця
TOP_N = 10

# ---------- База даних ----------
SCHEMA = """
CREATE TABLE IF NOT EXISTS urls (id INTEGER PRIMARY KEY AUTOINCREMENT, url TEXT UNIQUE NOT NULL);
CREATE TABLE IF NOT EXISTS pages (
    url_id INTEGER PRIMARY KEY REFERENCES urls(id),
    title TEXT, description TEXT, h1 TEXT, body TEXT, status TEXT,
    fetched_at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS search_results (
    id INTEGER PRIMARY KEY AUTOINCREMENT, query TEXT,
    url_id INTEGER REFERENCES urls(id),
    score REAL, matches INTEGER, density REAL, rank INTEGER,
    created TEXT DEFAULT CURRENT_TIMESTAMP);
"""


def open_db(path=DB_PATH):
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def add_urls(conn, urls):
    conn.executemany("INSERT OR IGNORE INTO urls (url) VALUES (?)", [(u,) for u in urls])
    conn.commit()


def save_page(conn, url_id, data, status="ok"):
    conn.execute(
        """INSERT OR REPLACE INTO pages (url_id, title, description, h1, body, status, fetched_at)
           VALUES (?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)""",
        (url_id, data.get("title", ""), data.get("description", ""),
         data.get("h1", ""), data.get("body", ""), status))
    conn.commit()


def get_pages(conn):
    return conn.execute(
        """SELECT u.id AS url_id, u.url, p.title, p.description, p.h1, p.body
           FROM pages p JOIN urls u ON u.id = p.url_id WHERE p.status = 'ok'""").fetchall()


def save_results(conn, query, ranked):
    conn.executemany(
        """INSERT INTO search_results (query, url_id, score, matches, density, rank)
           VALUES (?, ?, ?, ?, ?, ?)""",
        [(query, r["url_id"], r["score"], r["matches"], r["density"], r["rank"]) for r in ranked])
    conn.commit()


# ---------- Завантаження і розбір ----------
def fetch(url):
    r = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=REQUEST_TIMEOUT)
    r.raise_for_status()
    r.encoding = r.apparent_encoding or r.encoding
    return r.text


def extract(html):
    soup = BeautifulSoup(html, "html.parser")
    title = soup.title.get_text(strip=True) if soup.title else ""
    meta = soup.find("meta", attrs={"name": "description"}) or \
           soup.find("meta", attrs={"property": "og:description"})
    description = (meta.get("content") or "").strip() if meta else ""
    h1 = " ".join(h.get_text(" ", strip=True) for h in soup.find_all("h1"))
    for tag in soup(["script", "style", "noscript", "title"]):
        tag.decompose()
    body = " ".join(soup.get_text(separator=" ").split())
    return {"title": title, "description": description, "h1": h1, "body": body}


def crawl(conn):
    for row in conn.execute("SELECT id, url FROM urls").fetchall():
        print("→", row["url"])
        try:
            save_page(conn, row["id"], extract(fetch(row["url"])))
        except Exception as e:
            print("   помилка:", e)
            save_page(conn, row["id"], {}, status=f"error: {e}")
        time.sleep(DELAY_SECONDS)


# ---------- Ранжування ----------
def count_matches(text, terms):
    """Без урахування регістру, від початку слова («кіт» знайде і «кітів»)."""
    return sum(len(re.findall(r"(?<!\w)" + re.escape(t), text, re.IGNORECASE)) for t in terms)


def score_page(page, terms):
    parts = {f: count_matches(page[f] or "", terms) for f in WEIGHTS}
    score = sum(parts[f] * WEIGHTS[f] for f in WEIGHTS)
    matches = sum(parts.values())
    words = max(len((page["body"] or "").split()), 1)
    return {"score": score, "matches": matches, "density": round(matches / words * 1000, 2)}


def rank_pages(pages, query, top_n=TOP_N):
    terms = [t for t in query.lower().split() if t]
    ranked = []
    for p in pages:
        s = score_page(p, terms)
        if s["matches"] > 0:
            ranked.append({"url_id": p["url_id"], "url": p["url"], "title": p["title"], **s})
    ranked.sort(key=lambda r: (r["score"], r["density"]), reverse=True)
    for i, r in enumerate(ranked, 1):
        r["rank"] = i
    return ranked[:top_n]


# ---------- Звіт ----------
def print_table(ranked):
    if not ranked:
        print("Нічого не знайдено.")
        return
    print(f"{'#':>2}  {'Бал':>6}  {'Збігів':>6}  {'На 1000 слів':>12}  Сторінка")
    for r in ranked:
        print(f"{r['rank']:>2}  {r['score']:>6}  {r['matches']:>6}  {r['density']:>12}  {r['url']}")


def to_csv(ranked, path="results.csv"):
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=["rank", "url", "title", "score", "matches", "density"],
                           extrasaction="ignore")
        w.writeheader()
        w.writerows(ranked)


# ---------- Запуск ----------
if __name__ == "__main__":
    URLS = [
        "https://uk.wikipedia.org/wiki/Кіт_домашній",
        "https://en.wikipedia.org/wiki/Cat",
    ]
    QUERY = "кіт"

    conn = open_db()
    add_urls(conn, URLS)            # додає лише нові посилання
    crawl(conn)                     # завантажує сторінки
    pages = get_pages(conn)
    if not pages:
        print("Жодну сторінку не вдалося завантажити. Перевірте інтернет і посилання.")
    ranked = rank_pages(pages, QUERY)
    save_results(conn, QUERY, ranked)
    print_table(ranked)
    to_csv(ranked)
    print("\nЗбережено в results.csv")
    conn.close()