from asurada.tv_conversation import CHAMPIONSHIP
from tv_replay_social import replay_cases


def test_every_new_social_exchange_reaches_the_speech_queue_only_in_context():
    import csv
    from importlib.resources import files

    with files("asurada").joinpath("dialogue_assets/review_social.tsv").open() as stream:
        expected = {r["line_id"] for r in csv.DictReader(stream, delimiter="\t") if r["status"] == "used"}
    verified = replay_cases()
    assert expected <= verified.keys()
    assert not {k: row for k, row in verified.items() if not (row["positive"] and row["negative"])}
    assert verified[CHAMPIONSHIP]["channel"] == "主动播报/它问我答"
    warning = verified["tv26-047523"]
    assert warning["utterance"] == "刚才的黄旗，你怎么没提醒我？"
    assert warning["counter_utterance"] == "刚才的黄旗是怎么回事？"
    assert warning["counter_observed_id"] != "tv26-047523"


def test_different_warning_does_not_confirm_a_yellow_flag():
    from tv_replay_social import isolated_radio
    from phase3_voice_regression import make_strategy_decision

    with isolated_radio() as radio:
        caution = make_strategy_decision(state=radio.state, code="DYNAMICS_UNSTABLE",
                                         priority=90, title="车尾不稳", detail="稳住。")
        radio.output.emit(caution, state=radio.state, render=False)
        radio.finish()
        assert radio.output._personality_dialogue.recent_spoken.get("warning") is not None
        assert radio.say("刚才的黄旗，你怎么没提醒我？").get("metadata", {}).get("tv_dialogue_id") != "tv26-047523"
