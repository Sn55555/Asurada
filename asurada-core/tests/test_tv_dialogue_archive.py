from collections import Counter

from asurada.tv_dialogue import (
    tv_dialogue_episode_reviews,
    tv_dialogue_line,
    tv_dialogue_lines,
)


def test_all_episodes_remain_accounted_for_including_reviewed_empty_episodes():
    lines = tv_dialogue_lines()
    reviews = tv_dialogue_episode_reviews()
    per_episode = Counter(line.episode for line in lines.values())
    with_context = Counter(line.episode for line in lines.values() if len(line.turns) > 1)

    assert set(reviews) == set(range(1, 38))
    for episode, review in reviews.items():
        assert review.complete
        assert (per_episode[episode], with_context[episode]) == (
            review.catalogue_cards, review.context_cards,
        )
    assert len(lines) == 363
    assert set(reviews) - set(per_episode) == {15, 17, 22}
    assert per_episode[21] == 8
    assert sum(with_context.values()) == 88
    assert sum(len(line.turns) - 1 for line in lines.values()) == 137
    assert {line.line_id for line in lines.values() if line.needs_review} == {
        "tv01-096860", "tv23-088634",
    }


def test_scene_keeps_speakers_in_order_and_matches_archived_media_id():
    line = tv_dialogue_line("tv03-092601")

    assert line.evidence_stem == "tv03-092601-dialogue-926010-932500"
    assert [(turn.speaker, turn.chinese) for turn in line.turns] == [
        ("阿斯拉达", "听听引擎的声音。"),
        ("风见隼斗", "响得我耳朵都快聋了。"),
        ("阿斯拉达", "引擎也在硬撑。"),
        ("风见隼斗", "你说什么？"),
    ]
    assert line.japanese == "エンジンの音を聞け。"
