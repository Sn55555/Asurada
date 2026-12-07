import pytest

from asurada.capabilities.resources import ers_deploy_phrases, ers_deploy_question
from tv_replay_vehicle import _frame, _speak


@pytest.mark.parametrize(("mode", "fault", "expected"), [
    (0, False, "ERS 当前未选部署模式。"),
    (1, False, "ERS 当前是中等部署。"),
    (2, False, "ERS 当前是热圈模式。"),
    (3, False, "ERS 已选超车模式。"),
    (3, True, "ERS 已选超车模式。ERS 报告故障。"),
    (None, True, "没有收到有效的 ERS 部署模式。ERS 报告故障。"),
    (None, None, "没有收到有效的 ERS 部署模式。"),
    (True, False, "没有收到有效的 ERS 部署模式。"),
    (4, False, "没有收到有效的 ERS 部署模式。"),
])
def test_microphone_reads_the_selected_game_mode_with_no_anime_attribution(mode, fault, expected):
    state = _frame(ers_store_energy=0, ers_deploy_mode=mode, ers_fault=fault)
    if mode is None:
        state.raw.pop("ers_deploy_mode")
    source_id, spoken, _, action = _speak(state, "超车模式启动了吗")
    assert (source_id, action, spoken) == (None, "QUERY_ERS_DEPLOY_MODE", expected)
    assert expected in {zh for _, zh, ja in ers_deploy_phrases() if ja}


@pytest.mark.parametrize("question", [
    "ERS模式是什么", "现在的ERS部署模式是什么", "ERS现在是什么模式", "ERS超车模式打开了吗",
    "我现在是超车模式吗", "已经切到超车模式了吗", "阿斯拉达，超车模式开了没有？",
])
def test_ordinary_mode_phrasing_precedes_the_ers_charge_intent(question):
    source_id, _, _, action = _speak(_frame(), question)
    assert (source_id, action) == (None, "QUERY_ERS_DEPLOY_MODE")


@pytest.mark.parametrize("question", [
    "替我打开超车模式", "ERS还剩多少电", "超车模式打开了吗还有多少油", "开启进攻模式",
])
def test_mode_status_does_not_claim_controls_or_instantaneous_discharge(question):
    assert not ers_deploy_question(question)


def test_battery_and_pit_safety_questions_keep_their_existing_routes():
    state = _frame()
    assert _speak(state, "ERS还剩多少电")[-1] == "QUERY_ERS_STATUS"
    assert _speak(state, "维修区为什么要减速")[-1] == "QUERY_PIT_SPEED_REASON"


def test_selected_mode_does_not_answer_a_battery_discharge_question():
    state = _frame(ers_deploy_mode=3, ers_store_energy=2_000_000, engine_power_mguk=96_000)
    source_id, spoken, _, action = _speak(state, "ERS还在放电吗")
    assert (source_id, action, spoken) == (None, "QUERY_ERS_DISCHARGE_STATUS", "没有电池瞬时放电功率的读数。")
