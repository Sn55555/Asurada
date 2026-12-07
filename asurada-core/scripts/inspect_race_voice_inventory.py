"""Export the source-owned fixed lines, slot combinations and open-ended query producers."""

import argparse
import json
from collections import Counter
from pathlib import Path

from asurada.capability_definitions import CAPABILITIES
from asurada.personality_dialogue import (
    EVENT_LINES,
    HUMOR_LINES,
    PIT_FOLLOW_UP_LINES,
    PIT_WINDOW_LINES,
)
from asurada.personality_setback import SETBACK_LINES
from asurada.race_voice_catalog import key, phrases


def main():
    p = argparse.ArgumentParser()
    p.add_argument("output", type=Path)
    args = p.parse_args()
    lines = {key(zh): dict(category=c, zh=zh, ja=ja) for c, zh, ja in phrases()}
    persona = {}

    def attach(text, origin):
        if key(text) not in lines:
            raise RuntimeError(f"Unlisted personality line in {origin}: {text}")
        persona[text] = origin

    for kind, levels in EVENT_LINES.items():
        for stage, variants in enumerate(levels):
            for line in variants:
                attach(line, f"personality_dialogue.EVENT_LINES.{kind}.H{stage}")
    for field, groups in [
        ("HUMOR_LINES", HUMOR_LINES),
        ("PIT_FOLLOW_UP_LINES", PIT_FOLLOW_UP_LINES),
    ]:
        for kind, variants in groups.items():
            for line in variants:
                attach(line, f"personality_dialogue.{field}.{kind}")
    for kind, line in SETBACK_LINES.items():
        attach(line, "personality_setback." + kind)
    for stage, line in enumerate(PIT_WINDOW_LINES):
        attach(line, f"personality_dialogue.PIT_WINDOW_LINES.H{stage}")
    for text, origin in persona.items():
        lines[key(text)]["source"] = origin
    query = {
        k: dict(lane=s.lane, handler=s.handler_name, example=s.default_query_text)
        for k, s in CAPABILITIES.items()
    }
    args.output.write_text(
        json.dumps(
            dict(
                fixed_lines=list(lines.values()),
                counts=dict(Counter(row["category"] for row in lines.values())),
                capabilities=query,
                open_text=[
                    "自由对话及能力答复中的任意车手、动态时间、跨圈记忆、多个遥测字段。",
                    "策略调度器给出的车手名、赛道片段、损伤组合、人格修饰等形成开放组合。",
                    "模型生成的玩笑前缀通过原有人格准入后，缓存缺失可退到该次选中的完整人格句。",
                ],
            ),
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
