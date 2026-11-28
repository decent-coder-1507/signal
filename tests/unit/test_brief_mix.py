"""ADR-034: the brief is a mix of post types, and engagement bait never takes a slot."""

import uuid
from types import SimpleNamespace

from signal_core.brief.assemble import MAX_PER_TYPE, pick_mixed


def _stories(n: int) -> list[SimpleNamespace]:
    return [SimpleNamespace(id=uuid.uuid4()) for _ in range(n)]


def test_at_most_two_of_one_type_when_others_exist() -> None:
    s = _stories(6)
    types = {s[0].id: "launch", s[1].id: "launch", s[2].id: "launch", s[3].id: "research", s[4].id: "tool"}
    picked = pick_mixed(s, 4, types)  # type: ignore[arg-type]
    assert picked == [s[0], s[1], s[3], s[4]]  # the third launch waits; "other" (s[5]) isn't needed
    assert sum(types.get(x.id) == "launch" for x in picked) == MAX_PER_TYPE


def test_a_short_day_still_fills_the_brief() -> None:
    s = _stories(3)
    types = {x.id: "launch" for x in s}
    assert pick_mixed(s, 3, types) == s  # nothing else to show: the capped one fills the slot  # type: ignore[arg-type]


def test_unknown_type_is_not_capped() -> None:
    s = _stories(4)
    assert pick_mixed(s, 4, {}) == s  # type: ignore[arg-type]
