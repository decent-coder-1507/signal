"""ADR-043: a claim worded slightly differently from the post still covers it; a changed number never does."""

from signal_core.studio.service import uncited_factual_sentences

CLAIMS = [
    {
        "sentence": "Cloudflare moved its deadline to be fully post-quantum from 2029 to 2027.",
        "source_ids": ["a"],
    },
    {
        "sentence": "The NSA issued guidance on December 2 to accelerate the move to post-quantum cryptography.",
        "source_ids": ["b"],
    },
]


def test_a_close_paraphrase_is_covered() -> None:
    post = (
        "The NSA issued guidance on December 2 to speed up the move to post-quantum.\n"
        "Cloudflare pulled its full post-quantum deadline from 2029 to 2027."
    )
    assert uncited_factual_sentences(post, CLAIMS) == []


def test_a_changed_number_or_new_fact_is_not() -> None:
    post = (
        "Cloudflare pulled its full post-quantum deadline from 2029 to 2026.\n"
        "Google will stop trusting P-256 certificates in Chrome next March."
    )
    assert len(uncited_factual_sentences(post, CLAIMS)) == 2
