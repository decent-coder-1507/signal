"""ADR-040: SIGNAL reads what short X posts link to, and says what media it could not see."""

import httpx
import respx

from signal_core.radar.postlinks import own_words, post_links, read_link
from signal_core.sources.adapters import social_entry
from signal_core.sources.http import PoliteClient

ARTICLE = (
    "<html><head><title>Docker vs Kubernetes in production</title></head><body><article>"
    + "<p>"
    + " ".join(["Kubernetes schedules containers across a cluster while Docker builds and runs them."] * 12)
    + "</p></article></body></html>"
)


def client() -> PoliteClient:
    return PoliteClient(per_host_interval_s=0, retries=0, backoff_s=0, guard=False)


def test_a_video_post_says_what_signal_could_not_see() -> None:
    row = {
        "id": "2128429537557881079",
        "author": "Ahmed___khaan",
        "text": "Difference between Docker and Kubernetes https://t.co/YzTiJzug0u",
        "has_media": True,
        "media_urls": ["https://video.twimg.com/amplify_video/1/vid/avc1/720x1280/a.mp4?tag=29"],
        "media_durations": [104298],
    }
    e = social_entry("x", row)
    assert e is not None and "Media: 1 video (1:44) (not viewed by SIGNAL" in e.summary
    photos = social_entry(
        "x",
        {
            "id": "2",
            "text": "Infra map",
            "has_media": True,
            "media_urls": ["a.jpg", "b.jpg"],
            "media_durations": [0, 0],
        },
    )
    assert photos is not None and "Media: 2 images" in photos.summary
    plain = social_entry("x", {"id": "3", "text": "No media here"})
    assert plain is not None and "Media:" not in plain.summary


def test_only_the_authors_own_words_count() -> None:
    text = "Difference between Docker and Kubernetes https://t.co/YzTiJzug0u\n\nMedia: 1 video (not viewed)"
    assert own_words(text) == 5
    assert post_links(text) == ["https://t.co/YzTiJzug0u"]
    assert own_words("@a @b thanks https://t.co/x") == 1


@respx.mock
async def test_a_tco_link_to_an_article_is_read() -> None:
    respx.head("https://t.co/abc").mock(
        return_value=httpx.Response(301, headers={"location": "https://blog.example/k8s?utm_source=x"})
    )
    respx.get("https://blog.example/robots.txt").mock(return_value=httpx.Response(404))
    respx.get("https://blog.example/k8s?utm_source=x").mock(
        return_value=httpx.Response(200, text=ARTICLE, headers={"content-type": "text/html; charset=utf-8"})
    )
    async with client() as c:
        found = await read_link(c, "https://t.co/abc", 4000)
    assert found["url"] == "https://blog.example/k8s?utm_source=x"
    assert found["title"] == "Docker vs Kubernetes in production"
    assert "schedules containers" in found["text"]


@respx.mock
async def test_x_own_media_and_blocked_pages_are_skipped_not_fatal() -> None:
    respx.head("https://t.co/vid").mock(
        return_value=httpx.Response(301, headers={"location": "https://x.com/a/status/1/video/1"})
    )
    respx.head("https://t.co/blocked").mock(
        return_value=httpx.Response(301, headers={"location": "https://private.example/p"})
    )
    respx.get("https://private.example/robots.txt").mock(
        return_value=httpx.Response(200, text="User-agent: *\nDisallow: /")
    )
    async with client() as c:
        media = await read_link(c, "https://t.co/vid", 4000)
        blocked = await read_link(c, "https://t.co/blocked", 4000)
    assert media == {"url": "https://x.com/a/status/1/video/1", "skipped": "x media or post"}
    assert "text" not in blocked and "robots" in blocked["skipped"]
