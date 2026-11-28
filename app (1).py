"""
Supplier Finder - a shareable web app (Streamlit)

Type a product (e.g. "led bulb") and get supplier price, MOQ, location, rating
and key specs from IndiaMART's verified exporters, read through TinyFish's
Fetch API. The TinyFish key stays on the server and is never shown to visitors.

Secrets (environment variables, or Streamlit "Secrets" when deployed):
    TINYFISH_API_KEY   required - create one at https://agent.tinyfish.ai/api-keys
    APP_PASSWORD       optional - if set, visitors must enter this access code

Run locally:
    pip install -r requirements.txt
    streamlit run app.py
"""

import os
import re
from html import escape
from urllib.parse import quote

import pandas as pd
import requests
import streamlit as st

API = "https://api.fetch.tinyfish.ai"
BASE = "https://export.indiamart.com"

SORTS = {
    "IndiaMART order": ("order", True),
    "Price: low to high": ("pn", True),
    "Price: high to low": ("pn", False),
    "MOQ: low to high": ("mn", True),
    "Rating: high to low": ("rn", False),
}


def secret(name):
    value = os.environ.get(name)
    if value:
        return value
    try:
        return st.secrets.get(name)
    except Exception:
        return None


# ---- TinyFish Fetch API -----------------------------------------------------
def fetch(urls, links=False):
    key = secret("TINYFISH_API_KEY")
    if not key:
        raise RuntimeError("TINYFISH_API_KEY is not set on the server.")
    resp = requests.post(
        API,
        headers={"X-API-Key": key, "Content-Type": "application/json"},
        json={"urls": urls, "format": "markdown", "links": links, "ttl": 3600},
        timeout=120,
    )
    resp.raise_for_status()
    return resp.json()


# ---- Parsing (tested against real IndiaMART Export pages) -------------------
def lines(text):
    return [s.strip() for s in (text or "").split("\n") if s.strip()]


def norm(s):
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def num(s):
    m = re.search(r"\d[\d,]*(?:\.\d+)?", str(s or ""))
    return float(m.group(0).replace(",", "")) if m else None


def parse_moq(text):
    """Map normalised product title -> MOQ text from the search page."""
    L, out = lines(text), {}
    for i, line in enumerate(L):
        m = re.match(r"^MOQ:\s*(.+)$", line)
        if m and i >= 2 and L[i - 1].startswith("₹"):
            out[norm(L[i - 2])] = m.group(1)
    return out


def parse_product(text):
    L = lines(text)
    o = {}
    title = next((l for l in L if l.startswith("# ")), "")
    o["product"] = title[2:].strip()
    price = next((l for l in L if l.startswith("₹")), "")
    o["price"] = re.sub(r"Get Best Price", "", price, flags=re.I).strip()
    ri = next((i for i, l in enumerate(L) if re.match(r"^\d(\.\d)?/5$", l)), -1)
    rest = L[ri:] if ri >= 0 else []
    o["supplier"] = L[ri - 2] if ri >= 2 else ""
    place = [p.strip() for p in (L[ri - 1] if ri >= 1 else "").split(",")]
    o["city"], o["state"] = place[0], (place[1] if len(place) > 1 else "")
    o["rating"] = L[ri].split("/")[0] if ri >= 0 else ""
    o["reviews"] = next((l.strip("()") for l in rest if re.match(r"^\(\d+\)$", l)), "")
    o["gst"] = "Yes" if any(re.match(r"^GST Verified$", l, re.I) for l in rest) else ""
    o["type"] = next((l for l in rest if re.match(
        r"^(Manufacturer|Wholesaler|Retailer|Trader|Distributor|Exporter|Supplier|Service Provider)\b", l, re.I)), "")
    since = next((l for l in rest if re.match(r"^Exporting since", l, re.I)), "")
    o["since"] = re.sub(r"^Exporting since:?\s*", "", since, flags=re.I)
    specs = []
    for l in L:
        if re.match(r"^\|[^|]+\|[^|]+\|$", l) and not re.match(r"^\|\s*-", l):
            k, v = [c.strip() for c in l.split("|")[1:3]]
            if k and v:
                specs.append(f"{k}: {v}")
    o["specs"] = " · ".join(specs[:4])
    return o


@st.cache_data(ttl=3600, show_spinner=False)
def search(keyword):
    """Return up to 10 listing dicts for a keyword (cached for an hour)."""
    p1 = fetch([f"{BASE}/search.php?ss={quote(keyword)}"], links=True)
    results = p1.get("results") or []
    if not results:
        return []
    r1 = results[0]
    moq = parse_moq(r1.get("text"))
    seen, ids = set(), []
    for link in r1.get("links") or []:
        m = re.search(r"/products/\?id=(\d+)&pos=(\d+)&", link)
        if m and m.group(1) not in seen:
            seen.add(m.group(1))
            ids.append((int(m.group(2)), m.group(1)))
    ids = sorted(ids)[:10]
    if not ids:
        return []
    p2 = fetch([f"{BASE}/products/?id={i}" for _, i in ids])
    by_id = {}
    for r in p2.get("results") or []:
        m = re.search(r"id=(\d+)", r.get("url") or "")
        if m:
            by_id[m.group(1)] = r
    rows = []
    for order, (_, pid) in enumerate(ids):
        r = by_id.get(pid)
        if not r:
            continue
        o = parse_product(r.get("text"))
        if not o["product"]:
            continue
        o.update(order=order, url=f"{BASE}/products/?id={pid}", moq=moq.get(norm(o["product"]), ""))
        o["pn"], o["mn"] = num(o["price"]), num(o["moq"])
        o["rn"] = float(o["rating"]) if o["rating"] else None
        rows.append(o)
    return rows


# ---- UI ---------------------------------------------------------------------
CSS = """
<style>
.block-container{padding-top:1.6rem;max-width:1250px}
footer{visibility:hidden}
.sf-hero{padding:22px 26px;border-radius:16px;margin-bottom:18px;color:#fff;
  background:linear-gradient(135deg,#1b5fd1 0%,#5b8def 100%)}
.sf-h{font-size:1.9rem;font-weight:750;line-height:1.2}
.sf-hero p{margin:6px 0 0;opacity:.92}
.sf-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(330px,1fr));gap:14px;margin:8px 0 18px}
.sf-card{border:1px solid rgba(128,128,128,.28);background:rgba(128,128,128,.07);
  border-radius:14px;padding:16px 18px;display:flex;flex-direction:column}
.sf-title{font-weight:650;font-size:1.02rem;line-height:1.3;margin-bottom:8px}
.sf-price{font-size:1.35rem;font-weight:700;color:#2f7bf5}
.sf-moq{display:block;font-size:.86rem;opacity:.75;margin-top:2px}
.sf-sup{margin:10px 0 2px;font-weight:600}
.sf-meta{font-size:.88rem;opacity:.75}
.sf-pill{display:inline-block;padding:2px 9px;margin:8px 6px 0 0;border-radius:999px;
  font-size:.76rem;font-weight:600;background:rgba(47,123,245,.15);color:#2f7bf5}
.sf-specs{font-size:.82rem;opacity:.7;margin-top:10px}
.sf-btn{display:inline-block;margin-top:auto;align-self:flex-start;padding:7px 14px;border-radius:9px;
  background:#1b5fd1;color:#fff !important;text-decoration:none;font-weight:600;font-size:.88rem}
.sf-card .sf-gap{height:12px}
</style>
"""


def card_html(r):
    pills = "".join(
        f'<span class="sf-pill">{escape(p)}</span>'
        for p in [r.get("type", ""), "GST verified" if r.get("gst") else "",
                  f"Exporting {r['since']}" if r.get("since") else ""] if p
    )
    place = ", ".join(p for p in [r.get("city", ""), r.get("state", "")] if p)
    rating = f"★ {escape(str(r['rating']))}" + (f" ({escape(str(r['reviews']))} reviews)" if r.get("reviews") else "") \
        if r.get("rating") else ""
    meta = " · ".join(x for x in [escape(place), rating] if x)
    moq = f"MOQ: {escape(r['moq'])}" if r.get("moq") else "MOQ not listed"
    specs = f'<div class="sf-specs">{escape(r["specs"])}</div>' if r.get("specs") else ""
    return (
        '<div class="sf-card">'
        f'<div class="sf-title">{escape(r.get("product", ""))}</div>'
        f'<div class="sf-price">{escape(r.get("price") or "Price on request")}</div>'
        f'<span class="sf-moq">{moq}</span>'
        f'<div class="sf-sup">{escape(r.get("supplier", ""))}</div>'
        f'<div class="sf-meta">{meta}</div>'
        f'{pills}{specs}<div class="sf-gap"></div>'
        f'<a class="sf-btn" href="{escape(r.get("url", ""))}" target="_blank" rel="noopener noreferrer">'
        'Ask supplier ↗</a></div>'
    )


def gate():
    password = secret("APP_PASSWORD")
    if not password or st.session_state.get("ok"):
        return
    entered = st.text_input("Access code", type="password")
    if entered and entered == password:
        st.session_state["ok"] = True
        st.rerun()
    elif entered:
        st.error("Wrong access code.")
    st.stop()


def http_message(e):
    code = e.response.status_code if e.response is not None else 0
    if code in (401, 403):
        return "TinyFish rejected the server’s API key. The app owner needs to check the key."
    if code == 429:
        return "TinyFish is rate-limiting requests right now. Wait a minute and search again."
    return f"TinyFish returned an error (HTTP {code}). Try again in a moment."


def main():
    st.set_page_config(page_title="Supplier Finder", page_icon="🔎", layout="wide")
    st.markdown(CSS, unsafe_allow_html=True)
    st.markdown(
        '<div class="sf-hero"><div class="sf-h">Supplier Finder</div>'
        "<p>Compare supplier prices, MOQ, location and ratings from IndiaMART’s verified exporters.</p></div>",
        unsafe_allow_html=True,
    )
    gate()

    with st.form("search", border=False):
        c1, c2 = st.columns([6, 1])
        keyword = c1.text_input("Product", "led bulb", placeholder="Search a product, e.g. led bulb",
                                label_visibility="collapsed")
        go = c2.form_submit_button("Search", type="primary")
    if go and keyword.strip():
        try:
            with st.spinner("Reading IndiaMART…"):
                st.session_state["rows"] = search(keyword.strip())
                st.session_state["kw"] = keyword.strip()
        except requests.HTTPError as e:
            st.error(http_message(e))
        except requests.RequestException:
            st.error("Couldn’t reach TinyFish. Try again in a moment.")
        except RuntimeError as e:
            st.error(str(e))

    rows = st.session_state.get("rows")
    if rows is None:
        st.info("Enter a product above and press Search, for example “led bulb”.")
        return
    if not rows:
        st.warning("No exporter listings found. Try a more general keyword.")
        return

    df = pd.DataFrame(rows)
    c1, c2, c3 = st.columns([3, 2, 2])
    query = c1.text_input("Filter", placeholder="Filter by product, supplier or city")
    sort_label = c2.selectbox("Sort by", list(SORTS))
    view = c3.radio("View", ["Cards", "Table"], horizontal=True)
    if query:
        hay = df[["product", "supplier", "city", "state", "type"]].astype(str).agg(" ".join, axis=1)
        df = df[hay.str.contains(query, case=False, regex=False)]
    if df.empty:
        st.info("No listings match that filter.")
        return
    col, asc = SORTS[sort_label]
    df = df.sort_values(col, ascending=asc, na_position="last")

    m1, m2, m3 = st.columns(3)
    m1.metric("Listings", len(df))
    priced = df.dropna(subset=["pn"])
    if not priced.empty:
        low = priced.loc[priced["pn"].idxmin()]
        m2.metric("Lowest price", low["price"], help=f"{low['supplier']} · {low['product']}")
    rated = df.dropna(subset=["rn"])
    if not rated.empty:
        best = rated.loc[rated["rn"].idxmax()]
        m3.metric("Best rated", f"★ {best['rating']}", help=best["supplier"])

    if view == "Cards":
        st.markdown('<div class="sf-grid">' + "".join(card_html(r) for r in df.to_dict("records")) + "</div>",
                    unsafe_allow_html=True)
    show = df.rename(columns={
        "product": "Product", "price": "Price", "moq": "MOQ", "supplier": "Supplier",
        "city": "City", "state": "State", "rating": "Rating", "reviews": "Reviews",
        "type": "Type", "gst": "GST verified", "since": "Exporting since",
        "specs": "Key specs", "url": "Lead days / contact",
    })[["Product", "Price", "MOQ", "Supplier", "City", "State", "Rating", "Reviews", "Type",
        "GST verified", "Exporting since", "Key specs", "Lead days / contact"]]
    if view == "Table":
        st.dataframe(
            show, hide_index=True,
            column_config={"Lead days / contact": st.column_config.LinkColumn(
                "Lead days / contact", display_text="Ask supplier ↗")},
        )
    st.download_button("Download CSV", show.to_csv(index=False).encode("utf-8-sig"),
                       file_name="suppliers.csv", mime="text/csv")
    st.caption("Lead days and phone numbers aren’t published on these pages; IndiaMART shares them after "
               "you send an enquiry (use “Ask supplier”). Only verified exporters are listed, so this is a "
               "subset of IndiaMART’s suppliers. Prices are as shown on the page and may change.")


if __name__ == "__main__":
    main()
