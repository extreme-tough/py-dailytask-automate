"""HTML scraping for yts.pw: listing pages and movie detail pages."""
from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, field
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup, Tag

log = logging.getLogger(__name__)

RES_ORDER = {"2160p": 2160, "1080p": 1080, "720p": 720, "480p": 480, "3D": 0}


@dataclass
class Torrent:
    resolution: str          # "2160p", "1080p", ...
    source: str              # "WEB", "BluRay", ...
    codec: str               # "x265" or "x264"
    extra: str               # e.g. ".x265.10bit"
    size: str
    url: str
    info_hash: str

    @property
    def res_value(self) -> int:
        return RES_ORDER.get(self.resolution, 0)

    @property
    def label(self) -> str:
        return f"{self.resolution}.{self.source}{self.extra}"


@dataclass(frozen=True)
class Upload:
    """A version the site shows with a progress bar: still being uploaded."""
    resolution: str
    codec: str               # "x265" if the site says so, else ""
    percent: int | None = None

    @property
    def res_value(self) -> int:
        return RES_ORDER.get(self.resolution, 0)

    @property
    def label(self) -> str:
        return self.resolution + (f".{self.codec}" if self.codec else "")


@dataclass
class Movie:
    slug: str
    url: str
    title: str = ""
    year: str = ""
    genres: list[str] = field(default_factory=list)
    rating: float | None = None
    votes: int | None = None
    imdb_code: str = ""
    language: str = "English"
    torrents: list[Torrent] = field(default_factory=list)
    uploading: list[Upload] = field(default_factory=list)


@dataclass
class ListedMovie:
    slug: str
    url: str
    title: str


class YtsClient:
    def __init__(self, cfg: dict):
        self.base = cfg["base_url"].rstrip("/")
        self.delay = float(cfg.get("request_delay_seconds", 1.5))
        self.timeout = float(cfg.get("request_timeout_seconds", 30))
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": cfg["user_agent"],
            "Accept-Language": "en-US,en;q=0.9",
        })
        self._last = 0.0

    # ------------------------------------------------------------------ http
    def get(self, url: str, attempts: int = 3) -> requests.Response:
        for i in range(1, attempts + 1):
            wait = self.delay - (time.monotonic() - self._last)
            if wait > 0:
                time.sleep(wait)
            try:
                self._last = time.monotonic()
                r = self.session.get(url, timeout=self.timeout)
                if r.status_code == 200:
                    return r
                log.warning("GET %s -> HTTP %s (attempt %d)", url, r.status_code, i)
            except requests.RequestException as e:
                log.warning("GET %s failed: %s (attempt %d)", url, e, i)
            time.sleep(5 * i)
        raise RuntimeError(f"Could not fetch {url}")

    # --------------------------------------------------------------- listings
    def home_sections(self) -> tuple[list[ListedMovie], list[ListedMovie]]:
        """(latest, popular) movies from /home: the 'Latest ... Torrents' block and the
        'Popular YTS Downloads' block. The 'Upcoming' block is deliberately ignored."""
        soup = BeautifulSoup(self.get(f"{self.base}/home").text, "html.parser")
        latest = None
        for section in soup.select("div.home-movies"):
            h2 = section.find("h2")
            heading = h2.get_text(" ", strip=True).lower() if h2 else ""
            if "latest" in heading and "upcoming" not in heading:
                latest = self._parse_cards(section)
                break
        if latest is None:
            raise RuntimeError("Could not find the 'Latest' section on the home page (layout changed?)")

        popular: list[ListedMovie] = []
        section = soup.select_one("#popular-downloads")
        if section is None:   # fall back to the heading text: nearest block holding movie cards
            h2 = soup.find("h2", string=re.compile("popular", re.I)) or next(
                (h for h in soup.find_all("h2") if "popular" in h.get_text(" ", strip=True).lower()), None)
            node = h2
            while node is not None and not (isinstance(node, Tag) and node.select("div.browse-movie-wrap")):
                node = node.parent
            section = node
        if section is not None:
            popular = self._parse_cards(section)
        else:
            log.warning("No 'Popular YTS Downloads' section found on the home page")
        return latest, popular

    def browse_latest(self, page: int) -> list[ListedMovie]:
        url = f"{self.base}/browse-movies" + (f"?page={page}" if page > 1 else "")
        soup = BeautifulSoup(self.get(url).text, "html.parser")
        return self._parse_cards(soup)

    def _parse_cards(self, root: Tag) -> list[ListedMovie]:
        out: list[ListedMovie] = []
        for card in root.select("div.browse-movie-wrap"):
            a = card.select_one("a.browse-movie-title") or card.select_one("a.browse-movie-link")
            if not a or not a.get("href"):
                continue
            url = urljoin(self.base + "/", a["href"])
            slug = url.rstrip("/").rsplit("/", 1)[-1]
            out.append(ListedMovie(slug=slug, url=url, title=a.get_text(" ", strip=True)))
        return out

    # ------------------------------------------------------------ movie page
    def movie(self, url: str) -> Movie:
        html = self.get(url).text
        soup = BeautifulSoup(html, "html.parser")
        slug = url.rstrip("/").rsplit("/", 1)[-1]
        m = Movie(slug=slug, url=url)

        info = soup.select_one("#movie-info")
        if info is None:
            raise RuntimeError(f"{url}: no #movie-info block (layout changed?)")
        h1 = info.find("h1")
        m.title = h1.get_text(" ", strip=True) if h1 else slug
        h2s = [h.get_text(" ", strip=True) for h in info.find_all("h2")]
        for h in h2s:
            ym = re.match(r"(\d{4})\b", h)        # "2019" or "2019 [PT]"
            if ym and not m.year:
                m.year = ym.group(1)
            elif "/" in h or (h and not h[0].isdigit()):
                m.genres = [g.strip() for g in h.split("/") if g.strip()]

        m.language = _parse_language(info, soup)

        rv = soup.select_one('[itemprop="ratingValue"]')
        rc = soup.select_one('[itemprop="ratingCount"]')
        m.rating = _to_float(rv.get_text(strip=True)) if rv else None
        m.votes = _to_int(rc.get_text(strip=True)) if rc else None
        imdb = soup.find("a", href=re.compile(r"imdb\.com/title/(tt\d+)"))
        if imdb:
            m.imdb_code = re.search(r"tt\d+", imdb["href"]).group(0)

        for block in soup.select("div.modal-torrent"):
            t = _parse_torrent_block(block, self.base)
            if t:
                m.torrents.append(t)
        m.uploading = _parse_uploads(info)
        return m

    def download_torrent(self, t: Torrent) -> tuple[bytes, str | None]:
        r = self.get(t.url)
        data = r.content
        if not data.startswith(b"d"):
            raise RuntimeError(f"{t.url} did not return a .torrent file")
        name = None
        cd = r.headers.get("content-disposition", "")
        mm = re.search(r'filename\*?=(?:UTF-8\'\')?"?([^";]+)"?', cd)
        if mm:
            name = requests.utils.unquote(mm.group(1))
        return data, name


def _parse_language(info: Tag, soup: BeautifulSoup) -> str:
    """Non-English movies carry a language link next to the year, e.g.
    <h2>2017 <a href=".../latest/0/fr" title="French YIFY Movies">[FR]</a></h2>.
    Fallback: the 'Language' entry of the tech specs ("English 5.1")."""
    for h2 in info.find_all("h2"):
        a = h2.find("a", href=re.compile(r"/browse-movies/"))
        if a:
            title = a.get("title", "")
            name = re.sub(r"\s*YIFY Movies\s*$", "", title, flags=re.I).strip()
            if name:
                return name
            code = a["href"].rstrip("/").rsplit("/", 1)[-1]
            if code and code != "all":
                return code.upper()
    spec = soup.find("span", attrs={"title": "Language"})
    if spec and spec.next_sibling and str(spec.next_sibling).strip():
        return re.sub(r"\s+[\d.]+\s*$", "", str(spec.next_sibling).strip()) or "English"
    return "English"


def _block_resolution(block: Tag) -> str:
    q = block.select_one(".modal-quality")
    return q.get_text(strip=True) if q else ""


def _parse_uploads(info: Tag) -> list[Upload]:
    """Unfinished uploads are listed under 'Available in' as
    <span>1080p: <progress value="88" max="100"></progress> 88%</span>
    (twice: desktop and mobile layout)."""
    found: dict[tuple[str, str], Upload] = {}
    for bar in info.select("progress"):
        text = bar.parent.get_text("", strip=True) if bar.parent.name == "span" else str(bar.previous_sibling or "")
        res = re.search(r"\b(\d{3,4}p)", text)
        if not res:
            log.warning("Unrecognised upload progress entry: %r", text[:80])
            continue
        codec = "x265" if "x265" in text.lower() else ""
        percent = _to_float(bar.get("value", ""))
        found.setdefault((res.group(1), codec),
                         Upload(res.group(1), codec, None if percent is None else int(percent)))
    return list(found.values())


def _parse_torrent_block(block: Tag, base: str) -> Torrent | None:
    res = _block_resolution(block)
    a = block.select_one("a.download-torrent")
    if not res or not a or not a.get("href"):
        return None
    sizes = block.select("p.quality-size")
    type_text = sizes[0].get_text("", strip=True) if sizes else ""
    size = sizes[1].get_text(strip=True) if len(sizes) > 1 else ""
    source, _, extra = type_text.partition(".")
    extra = "." + extra if extra else ""
    codec = "x265" if "x265" in type_text.lower() else "x264"
    url = urljoin(base + "/", a["href"])
    info_hash = url.rstrip("/").rsplit("/", 1)[-1].upper()
    return Torrent(resolution=res, source=source.strip() or "?", codec=codec, extra=extra,
                   size=size, url=url, info_hash=info_hash)


def _to_float(s: str) -> float | None:
    try:
        return float(s)
    except (TypeError, ValueError):
        return None


def _to_int(s: str) -> int | None:
    try:
        return int(re.sub(r"[^\d]", "", s))
    except (TypeError, ValueError):
        return None
