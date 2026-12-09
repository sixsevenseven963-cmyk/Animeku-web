#!/usr/bin/env python3
import os, re, json, requests
from bs4 import BeautifulSoup
from urllib.parse import urljoin, quote, unquote
from flask import Flask, render_template, request, Response, stream_with_context

app = Flask(__name__)
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
BASE = "https://anime.komiku01.my.id"

def fetch(path):
    try:
        r = requests.get(urljoin(BASE, path), headers=UA, timeout=10)
        return BeautifulSoup(r.text, "html.parser") if r.status_code == 200 else None
    except: return None

def fetch_raw(path):
    try:
        r = requests.get(urljoin(BASE, path), headers=UA, timeout=10)
        return r.text if r.status_code == 200 else None
    except: return None

def parse_item(card):
    title_link = card.find("a", class_="card-title")
    if not title_link: return None
    href = title_link.get("href", "")
    cover_img = card.find("img", class_="cover-link") or card.find("img")
    episode_span = card.find("span", class_="media-episode")
    badge = card.find("span", class_="media-badge")
    status_span = card.find("span", class_="media-meta")
    
    return {
        "title": title_link.get_text(strip=True),
        "url": urljoin(BASE, href),
        "slug": href.replace("/anime/", "").strip("/"),
        "cover": cover_img.get("src") if cover_img else None,
        "episode": episode_span.get_text(strip=True) if episode_span else "",
        "country": badge.get_text(strip=True) if badge else "",
        "status": status_span.get_text(strip=True) if status_span else "",
    }

def scrape_anime_list(limit=None, type_filter=None):
    path = f"/anime?type={type_filter}" if type_filter and type_filter != "all" else "/anime"
    soup = fetch(path)
    if not soup: return []
    items = []
    for card in soup.find_all("article", class_="media-card media-anime"):
        item = parse_item(card)
        if item:
            items.append(item)
            if limit and len(items) >= limit: break
    return items

def scrape_search(query):
    soup = fetch(f"/cari?q={quote(query)}")
    if not soup: return []
    return [parse_item(c) for c in soup.find_all("article", class_="media-card media-anime") if parse_item(c)]

def scrape_detail(slug):
    soup = fetch(f"/anime/{slug}")
    if not soup: return None
    title = (soup.find("h1").get_text(strip=True) if soup.find("h1") else slug.replace("-", " ").title())
    cover_img = soup.find("img", class_="cover-link") or soup.find("img", attrs={"alt": re.compile("Cover")})
    synopsis = next((p.get_text(strip=True) for p in soup.find_all("p") if len(p.get_text(strip=True)) > 100), "")
    
    episodes = []
    seen = set()
    for a in soup.find_all("a", href=re.compile(rf"/anime/{re.escape(slug)}/episode/\d+")):
        m = re.search(r"/episode/(\d+)", a.get("href", ""))
        if m and m.group(1) not in seen:
            seen.add(m.group(1))
            episodes.append({"number": int(m.group(1)), "url": urljoin(BASE, a.get("href"))})
    episodes.sort(key=lambda x: x["number"])
    
    return {"title": title, "slug": slug, "cover": cover_img.get("src") if cover_img else None, "synopsis": synopsis, "episodes": episodes}

def scrape_episode(slug, ep_num):
    html = fetch_raw(f"/anime/{slug}/episode/{ep_num}")
    if not html: return None
    stream_url, download_url = None, None
    pattern = r'https?://[^"\'\\ ]+\.mp4[^"\'\\ ]*'
    
    for url in re.findall(pattern, html):
        url = url.replace("\\u0026", "&").replace("\\/", "/").replace("&amp;", "&")
        if "/public/download/" in url and not download_url: download_url = url
        elif "/hal/streaming/" in url and not stream_url: stream_url = url

    if not stream_url:
        next_f = re.findall(r'self\.__next_f\.push\(\[1,"(.+?)"\]\)', html, re.DOTALL)
        full_text = "".join([json.loads(f'"{m}"') if m.startswith('\\') else m for m in next_f])
        for url in re.findall(pattern, full_text):
            url = url.replace("\\u0026", "&").replace("\\/", "/")
            if "/public/download/" in url and not download_url: download_url = url
            elif "/hal/streaming/" in url and not stream_url: stream_url = url

    if stream_url:
        try:
            player = requests.get(stream_url, headers={"Referer": BASE, "User-Agent": UA["User-Agent"]}, timeout=10).text
            m = re.search(r'data-src="([^"]+)"', player)
            if m: stream_url = m.group(1).replace("&amp;", "&").replace("\\u0026", "&")
        except: pass

    title = f"{slug} - Ep {ep_num}"
    m_title = re.search(r'<title>([^<]+)</title>', html)
    if m_title: title = m_title.group(1).split("—")[0].strip()

    return {"title": title, "slug": slug, "episode": int(ep_num), "stream_url": stream_url, "download_url": download_url, "url": urljoin(BASE, f"/anime/{slug}/episode/{ep_num}")}

@app.route("/")
def index():
    return render_template("index.html", anime_list=scrape_anime_list(limit=5), page="home")

@app.route("/all")
def all_anime():
    type_filter = request.args.get("type", "all")
    return render_template("index.html", anime_list=scrape_anime_list(type_filter=type_filter), page="all", filter=type_filter)

@app.route("/search")
def search():
    q = request.args.get("q", "").strip()
    results = scrape_search(q)
    if not results: # Fallback
        results = [a for a in scrape_anime_list() if q.lower() in a["title"].lower()]
    return render_template("index.html", anime_list=results, query=q, page="search")

@app.route("/anime/<slug>")
def detail(slug):
    anime = scrape_detail(slug)
    return render_template("detail.html", anime=anime) if anime else (render_template("404.html", slug=slug), 404)

@app.route("/watch/<slug>/<ep_num>")
def watch(slug, ep_num):
    ep, anime = scrape_episode(slug, ep_num), scrape_detail(slug)
    if not ep or not anime: return render_template("404.html", slug=f"{slug} Ep {ep_num}"), 404
    
    eps = anime.get("episodes", [])
    idx = next((i for i, e in enumerate(eps) if str(e["number"]) == str(ep_num)), -1)
    prev_ep = eps[idx - 1]["number"] if idx > 0 else None
    next_ep = eps[idx + 1]["number"] if 0 <= idx < len(eps) - 1 else None
    
    return render_template("watch.html", ep=ep, prev_ep=prev_ep, next_ep=next_ep)

@app.route("/about")
def about(): return render_template("about.html")

@app.route("/proxy")
def proxy_video():
    url = request.args.get("url")
    if not url: return "Missing URL", 400
    range_header = request.headers.get("Range")
    headers = {"User-Agent": UA["User-Agent"], "Referer": BASE, "Origin": BASE, "Accept": "*/*"}
    if range_header: headers["Range"] = range_header
    try:
        req = requests.get(unquote(url), headers=headers, stream=True, timeout=30)
        res_headers = {"Accept-Ranges": "bytes", "Content-Type": req.headers.get("Content-Type", "video/mp4")}
        if "Content-Range" in req.headers: res_headers["Content-Range"] = req.headers["Content-Range"]
        if "Content-Length" in req.headers: res_headers["Content-Length"] = req.headers["Content-Length"]
        return Response(stream_with_context((c for c in req.iter_content(8192))), status=req.status_code, headers=res_headers)
    except Exception as e: return f"Proxy Error: {e}", 500

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8089, debug=True)
