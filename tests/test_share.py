import share
import share_cards

INDEX = """<!doctype html>
<html lang="en">
<head>
  <title>Records &amp; Rebuttals</title>
  <meta name="description" content="Scores, favorites and hot takes from the record club.">
  <meta name="robots" content="noindex, nofollow">
  <meta property="og:type" content="website">
  <meta property="og:title" content="Records &amp; Rebuttals">
  <meta name="twitter:card" content="summary">
</head>
<body></body>
</html>
"""

# Fictional bands.
HARBOR = {"id": 7, "artist": "The Lanterns", "album": "Glass Harbor", "requester": "Alice", "mean": 78.36, "count": 9}
NEXT = {"id": 8, "artist": "Velvet Static", "album": "Low & Slow", "requester": "Bob", "mean": None, "count": 0}
CARDS = {"glass-harbor": HARBOR, "low-slow": NEXT}


def test_cards_come_from_the_payload_albums_by_slug():
    payload = {"albums": [
        {"album_id": 7, "slug": "glass-harbor", "artist": "The Lanterns", "album": "Glass Harbor",
         "requester": "Alice", "mean": 78.36, "count": 9, "genres": ["Rock"]},
        {"album_id": 8, "slug": "low-slow", "artist": "Velvet Static", "album": "Low & Slow",
         "requester": "Bob", "mean": None, "count": 0},
    ]}
    assert share_cards.share_cards(payload) == CARDS


def test_find_card_by_slug_or_old_number():
    assert share.find_card(CARDS, "glass-harbor") is HARBOR
    assert share.find_card(CARDS, "8") is NEXT
    assert share.find_card(CARDS, "nope") is None
    assert share.find_card(None, "glass-harbor") is None


def test_description_says_who_picked_it_and_the_average():
    assert share.describe(HARBOR) == "Picked by Alice. Club average 78.4 from 9 scores."
    assert share.describe(NEXT) == "Up next, picked by Bob."
    assert share.describe({**HARBOR, "count": 1}) == "Picked by Alice. Club average 78.4 from 1 score."


def test_album_page_replaces_the_site_tags():
    html = share.album_page(INDEX, NEXT, "https://club.test", "/album/low-slow")
    assert "<title>Low &amp; Slow · Records &amp; Rebuttals</title>" in html
    assert '<meta name="description" content="Up next, picked by Bob.">' in html
    assert '<meta property="og:title" content="Low &amp; Slow by Velvet Static">' in html
    assert '<meta property="og:image" content="https://club.test/api/album-art?artist=Velvet%20Static&amp;album=Low%20%26%20Slow">' in html
    assert '<meta property="og:url" content="https://club.test/album/low-slow">' in html
    assert '<meta name="twitter:card" content="summary_large_image">' in html
    # The site-wide ones are gone, not doubled.
    assert html.count('property="og:type"') == 1 and 'content="website"' not in html
    assert html.count("twitter:card") == 1
    assert html.index("og:url") < html.index("</head>")
    # Album pages stay out of search too.
    assert '<meta name="robots" content="noindex, nofollow">' in html


def test_html_in_a_name_is_escaped():
    card = {**HARBOR, "album": '"><script>x</script>'}
    html = share.album_page(INDEX, card, "https://club.test", "/album/7")
    assert "<script>x" not in html
