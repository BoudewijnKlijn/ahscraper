import datetime
import os
import sqlite3
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from scrapy import signals
from scrapy.exceptions import CloseSpider
from scrapy.linkextractors import LinkExtractor
from scrapy.spiders import CrawlSpider, Rule

DB = "seen_urls.sqlite"


class AHProductsSpider(CrawlSpider):
    name = "ah_simple"
    allowed_domains = ["ah.nl"]
    start_urls = ["https://www.ah.nl/producten"]
    # configurable max items to collect before stopping; can be passed via -a max_items=NN
    max_items = 100
    # number of items to buffer before committing to the DB
    commit_batch = 10

    custom_settings = {
        "USER_AGENT": "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:145.0) Gecko/20100101 Firefox/145.0",
        "ROBOTSTXT_OBEY": False,
        "LOG_LEVEL": "DEBUG",
    }

    # order of rules matters: more specific first
    rules = (
        Rule(
            LinkExtractor(allow=r"/producten/product/"),
            callback="parse_product",
            follow=True,
            process_links="clean_links",
        ),
        Rule(
            LinkExtractor(allow=r"/producten/"),
            follow=True,
            process_links="clean_links",
        ),
    )

    @classmethod
    def from_crawler(cls, crawler, *args, **kwargs):
        spider = super(AHProductsSpider, cls).from_crawler(crawler, *args, **kwargs)
        # ensure _seen_set attribute exists before spider starts
        spider._seen_set = set()
        spider._items_written = 0
        crawler.signals.connect(spider.open_spider, signal=signals.spider_opened)
        crawler.signals.connect(spider.close_spider, signal=signals.spider_closed)
        return spider

    def parse_product(self, response):
        url = response.url

        # fast in-memory seen check
        if url in self._seen_set:
            return

        ts = datetime.datetime.utcnow().isoformat()

        # write the row and update in-memory seen set immediately
        self._db.execute("INSERT OR IGNORE INTO seen(url, ts) VALUES(?, ?)", (url, ts))
        self._seen_set.add(url)

        # increment counter and commit every `commit_batch` items
        self._items_written += 1
        if self._items_written % int(self.commit_batch) == 0:
            self._db.commit()

        yield {"url": url, "ts": ts}

        max_items = int(self.max_items)
        if self._items_written >= max_items:
            raise CloseSpider(f"reached max_items={max_items}")

    def clean_links(self, links):
        """Normalize extracted Link objects: keep only the `page` query
        parameter (if present) and strip all other query params/fragments.
        This reduces near-duplicate pages with tracking params.
        """
        for link in links:
            parsed = urlparse(link.url)
            # Preserve only the 'page' param if present
            qs = dict(parse_qsl(parsed.query, keep_blank_values=True))
            new_qs = {}
            if "page" in qs:
                new_qs["page"] = qs["page"]

            new_query = urlencode(new_qs)
            cleaned = parsed._replace(query=new_query, fragment="")
            link.url = urlunparse(cleaned)

        return links

    def open_spider(self, spider):
        # open sqlite DB and load seen URLs into memory
        db_path = os.path.join(os.getcwd(), DB)
        self.logger.info("opening seen DB at %s", db_path)
        self._db = sqlite3.connect(db_path)
        cur = self._db.cursor()
        cur.execute("CREATE TABLE IF NOT EXISTS seen(url TEXT PRIMARY KEY, ts TEXT)")
        self._db.commit()

        # load existing seen urls into the in-memory set for fast checks
        cur.execute("SELECT url FROM seen")
        rows = cur.fetchall()
        self._seen_set.update(r[0] for r in rows)

    def close_spider(self, spider):
        try:
            self._db.close()
        except Exception:
            pass
