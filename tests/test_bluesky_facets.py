from app.platforms.bluesky import build_facets, make_tid, TID_CHARS


def spans(text, facets):
    b = text.encode()
    return [(b[f["index"]["byteStart"]:f["index"]["byteEnd"]].decode(), f["features"][0]["$type"].split("#")[1])
            for f in facets]


def test_links_tags_mentions_with_emoji_offsets():
    text = "😂 Joke via @friend.bsky.social: https://example.com/a_(b). #DadJokes #1 ok"
    f = build_facets(text, lambda h: "did:plc:x")
    assert spans(text, f) == [
        ("@friend.bsky.social", "mention"),
        ("https://example.com/a_(b)", "link"),
        ("#DadJokes", "tag"),
    ]


def test_hash_inside_url_is_not_a_tag_and_unresolved_mention_skipped():
    text = "see https://x.com/#frag and @nobody.example"
    f = build_facets(text, lambda h: None)
    assert spans(text, f) == [("https://x.com/#frag", "link")]


def test_tid_format():
    t = make_tid()
    assert len(t) == 13 and all(c in TID_CHARS for c in t)
    assert t[0] in "234567abcdefghij"
