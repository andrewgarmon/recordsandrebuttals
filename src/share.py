"""Link previews for album pages (Open Graph and Twitter tags).

A link to /album/<slug> pasted into iMessage, Discord or WhatsApp shows
whatever tags the HTML carries: the page's JavaScript never runs there. The
Worker fills them in from the album's card (pipeline/share_cards.py). Plain
Python, tested without the runtime.
"""

from __future__ import annotations

import re
from html import escape
from urllib.parse import quote

SITE = "Records & Rebuttals"
# Tags index.html carries for every page; an album page's replace them.
_OLD_TAGS = re.compile(r'[ \t]*<meta (?:property="og:|name="twitter:)[^>]*>\n?')
_TITLE = re.compile(r"<title>.*?</title>", re.S)
_DESCRIPTION = re.compile(r'<meta name="description" content="[^"]*">')


def find_card(cards: dict, segment: str) -> dict | None:
    """The card for /album/<segment>: by slug, else by the old number, as js/app.js routes."""
    if not isinstance(cards, dict):
        return None
    if segment in cards:
        return cards[segment]
    if segment.isdigit():
        return next((c for c in cards.values() if c.get("id") == int(segment)), None)
    return None


def describe(card: dict) -> str:
    who = card.get("requester")
    if not card.get("count") or card.get("mean") is None:
        return f"Up next, picked by {who}." if who else "Up next."
    scores = f"{card['count']} score{'' if card['count'] == 1 else 's'}"
    picked = f"Picked by {who}. " if who else ""
    return f"{picked}Club average {card['mean']:.1f} from {scores}."


def album_page(html: str, card: dict, origin: str, path: str) -> str:
    """index.html with the album's title, description and preview tags."""
    title = f"{card['album']} by {card['artist']}"
    description = describe(card)
    image = f"{origin}/api/album-art?artist={quote(card['artist'], safe='')}&album={quote(card['album'], safe='')}"
    tags = [
        ("property", "og:type", "music.album"),
        ("property", "og:site_name", SITE),
        ("property", "og:title", title),
        ("property", "og:description", description),
        ("property", "og:image", image),
        ("property", "og:url", origin + path),
        ("name", "twitter:card", "summary_large_image"),
    ]
    head = "".join(f'  <meta {k}="{escape(n)}" content="{escape(v)}">\n' for k, n, v in tags)
    html = _OLD_TAGS.sub("", html)
    html = _TITLE.sub(lambda _: f"<title>{escape(card['album'])} · {escape(SITE)}</title>", html, count=1)
    html = _DESCRIPTION.sub(lambda _: f'<meta name="description" content="{escape(description)}">', html, count=1)
    return html.replace("</head>", head + "</head>", 1)
