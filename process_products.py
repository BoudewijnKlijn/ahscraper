import html
import os
import re
import sqlite3
import time

import requests
from scrapy import Selector

# Configure here
SOURCE_DB = "seen_urls.sqlite"
# TARGET_DB = f"products{int(time.time())}.sqlite"
TARGET_DB = "products1763933840.sqlite"
LIMIT = 100_000
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:145.0) Gecko/20100101 Firefox/145.0"
)


def fetch(url, timeout=30):
    headers = {"User-Agent": USER_AGENT}
    r = requests.get(url, headers=headers, timeout=timeout)
    r.raise_for_status()
    return r.text


def parse_product_html(html_text):
    sel = Selector(text=html_text)

    # try the specific product H1 span used on these pages
    title = sel.css("h1.product-card-header_title__1W74B span::text").get()
    title = title.strip()

    # find image by class substring since class contains special chars
    img_src = sel.xpath('//img[contains(@class, "lazy-image_image__o9P+M")]/@src').get()
    if img_src:
        img_src = html.unescape(img_src.strip())

    # extract product description text
    desc_parts = sel.css("div.product-summary_root__prkLR ::text").getall()
    if desc_parts:
        # unescape and join text parts, normalize whitespace and non-breaking spaces
        desc_joined = " ".join(p.strip() for p in desc_parts if p and p.strip())
        desc_joined = html.unescape(desc_joined)
        desc_joined = desc_joined.replace("\u00a0", " ")
        description = " ".join(desc_joined.split())
    else:
        description = None

    # extract nutrition table HTML if present
    nutrition_html = sel.css("table.product-info-nutrition_table__Q3m80").get()
    if nutrition_html:
        nutrition_html = html.unescape(nutrition_html.strip())
    else:
        nutrition_html = None

    return {
        "title": title,
        "image_url": img_src,
        "description": description,
        "nutrition_table": nutrition_html,
    }


def ensure_target_db(conn):
    cur = conn.cursor()
    cur.execute(
        "CREATE TABLE IF NOT EXISTS products(url TEXT PRIMARY KEY, product_id TEXT, title TEXT, image_path TEXT, description TEXT, nutrition_table TEXT)"
    )
    conn.commit()


def download_image(url, dest_path, timeout=30):
    headers = {"User-Agent": USER_AGENT}
    try:
        r = requests.get(url, headers=headers, timeout=timeout, stream=True)
        r.raise_for_status()
        with open(dest_path, "wb") as fh:
            for chunk in r.iter_content(8192):
                if chunk:
                    fh.write(chunk)
        return True
    except Exception as exc:
        print("image download failed:", url, exc)
        return False


def run():
    src_db = SOURCE_DB
    tgt_db = TARGET_DB
    limit = LIMIT

    print(f"source: {src_db}, target: {tgt_db}, limit: {limit}")

    src_conn = sqlite3.connect(src_db)
    tgt_conn = sqlite3.connect(tgt_db)

    ensure_target_db(tgt_conn)

    src_cur = src_conn.cursor()
    tgt_cur = tgt_conn.cursor()

    # select oldest-first
    src_cur.execute("SELECT url, ts FROM seen ORDER BY ts ASC")

    processed = 0
    for row in src_cur:
        url = row[0]

        # only keep product id and not possible name
        product_id = re.findall(r"product/(wi\d+)", url)[0]
        url = f"https://www.ah.nl/producten/product/{product_id}/"

        # skip if already in products
        tgt_cur.execute("SELECT 1 FROM products WHERE url=?", (url,))
        if tgt_cur.fetchone():
            print("skip (already parsed):", url)
            continue

        print("processing:", url)
        try:
            html = fetch(url)
        except Exception as exc:
            print("failed to fetch:", url, exc)
            continue

        data = parse_product_html(html)

        # ensure img directory exists
        os.makedirs("img", exist_ok=True)

        image_path = None
        image_url = data.get("image_url")
        if image_url:
            dest = os.path.join("img", f"{product_id}.jpg")
            # download only if missing
            if not os.path.exists(dest):
                ok = download_image(image_url, dest)
                if ok:
                    image_path = dest
            else:
                image_path = dest

        tgt_cur.execute(
            "INSERT OR REPLACE INTO products(url, product_id, title, image_path, description, nutrition_table) VALUES(?, ?, ?, ?, ?, ?)",
            (
                url,
                product_id,
                data.get("title"),
                image_path,
                data.get("description"),
                data.get("nutrition_table"),
            ),
        )
        tgt_conn.commit()

        print("stored ->", url)
        processed += 1
        if processed >= limit:
            break

    print("done. processed:", processed)
    src_conn.close()
    tgt_conn.close()


if __name__ == "__main__":
    run()
