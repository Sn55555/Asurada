"""Small wire format for open local radio answers. The normal evidence gate still runs."""
import json
import re
from decimal import Decimal, ROUND_HALF_UP

from .llm_claims import CLAIM_UNITS, TOKEN, UNIT_TEXT
from .llm_evidence import InvalidLlmEvidence, evidence_fields


QUERIES = {"overall_situation", "open_fallback"}
FIELDS = {
    "track": "track", "lap": "lap_number", "position": "player_position",
    "front": "front_rival.name", "rear": "rear_rival.name",
    "ahead": "gap_ahead_s", "behind": "gap_behind_s", "drs": "drs_available",
    "ers": "ers_pct", "wear": "tyre.wear_pct", "fuel_margin": "fuel_assessment.mfd_margin_laps",
    "weather": "weather", "control": "safety_car",
    "attack": "assessment.labels.attack_state", "defend": "assessment.labels.defend_state",
    "fuel": "assessment.labels.fuel_state", "tyres": "assessment.labels.tyre_state",
    "balance": "assessment.labels.dynamics_state", "pit": "pit.pit_status",
    "left_wing": "damage.wing_damage_pct.front_left", "right_wing": "damage.wing_damage_pct.front_right",
}
INSTRUCTIONS = (
    "你是阿斯拉达，直接用简短中文回答车手，一句话说最重要的判断和依据。"
    "facts 是被问时这一帧的数据；ahead、behind 是前后车差距（秒），fuel_margin 是仪表余量（圈）。"
    "依据 attack、defend 等当前判定，不推断一段时间里的趋势或过去事件，不编造动作。"
    "需要报数字时使用 {{字段名}}，只可用 numeric 列出的字段，不自行写数字。"
    "evidence 列出答句实际使用的字段。证据不足以回答时返回空答句和空列表。"
)
QUANTITY = re.compile(r"(?<![\d.])([+-]?\d+(?:\.\d{1,3})?)\s*(秒|%|圈|公里/小时|名)")
SLOT_UNIT = re.compile(TOKEN.pattern + r"\s*(公里/小时|毫秒|秒|圈|%|名|米)")


def race_brief(request):
    available = evidence_fields(request.state_summary)
    paths = {key: "state_snapshot." + path for key, path in FIELDS.items()
             if "state_snapshot." + path in available}
    facts = {key: available[path] for key, path in paths.items()}
    schema = {"type": "object", "additionalProperties": False,
              "properties": {"answer": {"type": "string"}, "evidence": {
                  "type": "array", "items": {"type": "string", "enum": list(paths)}}},
              "required": ["answer", "evidence"]}
    content = {"question": request.normalized_query_text, "facts": facts,
               "numeric": [key for key, path in paths.items() if path in CLAIM_UNITS]}
    messages = [{"role": "system", "content": INSTRUCTIONS},
                {"role": "user", "content": json.dumps(content, ensure_ascii=False, separators=(",", ":"))}]
    return messages, schema, paths


def decode_brief(payload, paths, request):
    answer = payload["answer"].strip()
    refs = payload["evidence"]
    if not isinstance(refs, list) or any(not isinstance(key, str) or key not in paths for key in refs):
        raise InvalidLlmEvidence("unavailable_brief_evidence")
    if answer and not refs:
        raise InvalidLlmEvidence("missing_evidence")
    available = evidence_fields(request.state_summary)
    claims = []
    precision_by_key = {}

    def bind_quantity(match):
        literal, unit = match.groups()
        quantity = Decimal(literal)
        precision = max(0, -quantity.as_tuple().exponent)
        candidates = []
        for key in set(refs):
            path = paths[key]
            if path not in CLAIM_UNITS or UNIT_TEXT[CLAIM_UNITS[path]] != unit:
                continue
            number = Decimal(str(available[path]))
            if quantity == 0 and number != 0:
                continue
            if number.quantize(Decimal(1).scaleb(-precision), rounding=ROUND_HALF_UP) == quantity:
                candidates.append(key)
        if len(candidates) != 1:
            raise InvalidLlmEvidence("ambiguous_or_incorrect_brief_number")
        key = candidates[0]
        if precision_by_key.setdefault(key, precision) != precision:
            raise InvalidLlmEvidence("inconsistent_brief_precision")
        return "{{" + key + "}}"

    def strip_slot_unit(match):
        key, unit = match.groups()
        if paths.get(key) not in CLAIM_UNITS or UNIT_TEXT[CLAIM_UNITS[paths[key]]] != unit:
            raise InvalidLlmEvidence("conflicting_brief_unit")
        return "{{" + key + "}}"

    answer = SLOT_UNIT.sub(strip_slot_unit, answer)
    answer = QUANTITY.sub(bind_quantity, answer)
    for key in dict.fromkeys(TOKEN.findall(answer)):
        path = paths.get(key)
        if key not in refs or path not in CLAIM_UNITS:
            raise InvalidLlmEvidence("unsupported_brief_number")
        unit = CLAIM_UNITS[path]
        precision = {"s": 3, "%": 1, "lap": 1}.get(unit, 0) if key != "lap" else 0
        precision = precision_by_key.get(key, precision)
        value = Decimal(str(available[path])).quantize(Decimal(1).scaleb(-precision), rounding=ROUND_HALF_UP)
        claims.append(dict(id=key, operation="value", refs=[path], value=float(value),
                           unit=unit, precision=precision))
    refs = list(refs)
    for key in ("front", "rear"):
        if key in paths and str(available[paths[key]]) in answer and key not in refs:
            refs.append(key)
    return {"status": "answerable" if answer else "unsupported", "answer_text": answer,
            "confidence": 0.5, "reason_fields": [paths[key] for key in refs], "claims": claims,
            "requires_confirmation": False, "metadata": {"request_id": request.request_id}}
