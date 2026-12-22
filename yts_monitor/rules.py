"""Exclusion filters and torrent selection."""
from __future__ import annotations

from .scraper import Movie, Torrent, Upload

# Reasons that cannot change later -> the movie is never looked at again.
PERMANENT_REASONS = ("genre:",)


def exclusion_reason(m: Movie, f: dict) -> str | None:
    """Return why the movie is excluded, or None if it may be downloaded."""
    genres = [g.lower() for g in m.genres]
    for g in f["excluded_genres"]:
        if g.lower() in genres:
            return f"genre:{g}"

    rating = m.rating
    votes = m.votes or 0
    if rating is None:
        return "no IMDb rating"
    if rating < f["min_rating"]:
        return f"rating {rating} < {f['min_rating']}"

    ne = f.get("non_english")
    if ne and not is_english(m.language):
        if rating < ne["min_rating"]:
            return f"non-English ({m.language}) with rating {rating} < {ne['min_rating']}"
        if votes < ne["min_votes"]:
            return f"non-English ({m.language}), rating {rating} but only {votes} votes (< {ne['min_votes']})"

    band = f.get("low_rating_band")
    if band and band["from_rating"] <= rating <= band["to_rating"] and votes < band["min_votes"]:
        return (f"rating {rating} (between {band['from_rating']} and {band['to_rating']}) "
                f"with only {votes} votes (< {band['min_votes']})")
    if votes < f.get("min_votes", 0):
        return f"rating {rating} but only {votes} votes (< {f['min_votes']})"

    mode = f.get("main_genre_mode", "first_listed")
    for rule in f.get("main_genre_exclusions", []):
        if is_main_genre(m.genres, rule["genre"], mode):
            if not (rating > rule["allow_if_rating_above"] and votes > rule["allow_if_votes_above"]):
                return (f"{rule['genre']} is the main genre (rating {rating}, {votes} votes; needs "
                        f"> {rule['allow_if_rating_above']} and > {rule['allow_if_votes_above']} votes)")
    return None


def is_english(language: str) -> bool:
    return (language or "English").strip().lower() in ("english", "en")


def is_main_genre(genres: list[str], genre: str, mode: str) -> bool:
    if not genres:
        return False
    lower = [g.lower() for g in genres]
    genre = genre.lower()
    if mode == "any":
        return genre in lower
    if mode == "only":
        return lower == [genre]
    # "first_listed": the genre is the first one the site lists for the movie.
    return lower[0] == genre


def _matches(t: Torrent, rule: dict) -> bool:
    if rule.get("resolution") and t.resolution.lower() != rule["resolution"].lower():
        return False
    if rule.get("source") and rule["source"].lower() not in t.source.lower():
        return False
    if rule.get("codec") and t.codec.lower() != rule["codec"].lower():
        return False
    return True


def rank(t: Torrent, prefs: list[dict]) -> int | None:
    """Lower is better; None if no preference rule matches."""
    for i, rule in enumerate(prefs):
        if _matches(t, rule):
            return i
    return None


def is_better(u: Upload, best: Torrent | None, have_res: int) -> bool:
    """Is this unfinished upload worth waiting for, given the best torrent available now
    and the resolution already downloaded (0 = nothing)?"""
    if u.res_value <= have_res:
        return False
    if best is None or u.res_value > best.res_value:
        return True
    return u.res_value == best.res_value and u.codec == "x265" and best.codec != "x265"


def best_torrent(torrents: list[Torrent], prefs: list[dict]) -> Torrent | None:
    ranked = [(rank(t, prefs), t) for t in torrents]
    ranked = [(r, t) for r, t in ranked if r is not None]
    if not ranked:
        return None
    # tie-break inside a rule: BluRay over WEB, x265 over x264
    ranked.sort(key=lambda rt: (rt[0],
                                0 if "bluray" in rt[1].source.lower() else 1,
                                0 if rt[1].codec == "x265" else 1))
    return ranked[0][1]
