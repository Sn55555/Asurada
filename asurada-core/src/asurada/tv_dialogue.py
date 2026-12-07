"""Reviewed 1991 TV dialogue, identified by episode and the start of Asurada's line."""

import csv
from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache
from importlib.resources import files
from types import MappingProxyType
from typing import Mapping


@dataclass(frozen=True)
class TVDialogueTurn:
    speaker: str
    japanese: str
    chinese: str
    start_ms: int
    end_ms: int


@dataclass(frozen=True)
class TVDialogueLine(TVDialogueTurn):
    line_id: str
    episode: int
    category: str
    turns: tuple[TVDialogueTurn, ...]

    @property
    def needs_review(self) -> bool:
        return "待核" in self.category or "［不明瞭］" in self.japanese

    @property
    def evidence_stem(self) -> str:
        """Basename of the audio and frame sheet in the source page's evidence/."""
        if len(self.turns) == 1:
            return self.line_id
        return f"{self.line_id}-dialogue-{self.turns[0].start_ms}-{self.turns[-1].end_ms}"


@dataclass(frozen=True)
class TVEpisodeReview:
    episode: int
    complete: bool
    status: str
    detail: str
    catalogue_cards: int
    context_cards: int


def _records(name):
    source = files("asurada").joinpath("dialogue_assets").joinpath(name)
    with source.open("r", encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream, delimiter="\t"))


def _milliseconds(seconds: str) -> int:
    return round(float(seconds) * 1000)


def _turn(row, speaker: str) -> TVDialogueTurn:
    return TVDialogueTurn(
        speaker=speaker,
        japanese=row["japanese"],
        chinese=row["chinese"],
        start_ms=_milliseconds(row["start"]),
        end_ms=_milliseconds(row["end"]),
    )


@lru_cache(maxsize=1)
def tv_dialogue_lines() -> Mapping[str, TVDialogueLine]:
    """All source cards, including unresolved Japanese and lines without context."""
    context = defaultdict(list)
    for row in _records("dialogue-context.tsv"):
        key = int(row["episode"]), _milliseconds(row["anchor"])
        context[key].append(_turn(row, row["speaker"]))

    catalogue = {}
    for row in _records("reviewed.tsv"):
        main = _turn(row, "阿斯拉达")
        episode = int(row["episode"])
        line_id = f"tv{episode:02}-{main.start_ms // 10:06}"
        if line_id in catalogue:
            raise ValueError(f"Duplicate TV dialogue ID: {line_id}")
        turns = context.pop((episode, main.start_ms), [])
        turns.append(main)
        turns.sort(key=lambda turn: turn.start_ms)
        catalogue[line_id] = TVDialogueLine(
            speaker=main.speaker,
            japanese=main.japanese,
            chinese=main.chinese,
            start_ms=main.start_ms,
            end_ms=main.end_ms,
            line_id=line_id,
            episode=episode,
            category=row["category"],
            turns=tuple(turns),
        )
    if context:
        raise ValueError(f"Context has no matching TV dialogue card: {next(iter(context))}")
    return MappingProxyType(catalogue)


def tv_dialogue_line(line_id: str) -> TVDialogueLine:
    return tv_dialogue_lines()[line_id]


@lru_cache(maxsize=1)
def tv_dialogue_episode_reviews() -> Mapping[int, TVEpisodeReview]:
    """Source review status for each episode, including episodes with zero cards."""
    reviews = {}
    for row in _records("episode-review.tsv"):
        episode = int(row["episode"])
        reviews[episode] = TVEpisodeReview(
            episode=episode,
            complete=row["complete"] == "1",
            status=row["status"],
            detail=row["detail"],
            catalogue_cards=int(row["catalogue_cards"]),
            context_cards=int(row["context_cards"]),
        )
    return MappingProxyType(reviews)
