"""Read the decision and observation evidence carried by one receiver snapshot."""


def subset(data, keys):
    return {key: data[key] for key in keys if key in data}


def predictions(data):
    if isinstance(data, dict):
        if 'model' in data and 'enabled' in data:
            yield data['model'], subset(data, ('enabled', 'score', 'disabled_reason', 'target', 'threshold'))
        else:
            for item in data.values():
                yield from predictions(item)


def model_board(record, inputs):
    debug = record.get('debug') or {}
    modes = (inputs.get('model_admission') or {}).get('models') or {}
    lane = inputs.get('background_observations') or {}
    latest = lane.get('latest') or {}
    binding = latest.get('binding') or {}
    scope = (str(record.get('session_uid')), record.get('session_epoch', 0))
    if (str(binding.get('session_uid')), binding.get('epoch')) != scope:
        binding, latest = {}, {}
    observed = latest.get('results') or {}
    sidecars = dict(predictions(inputs.get('sidecar_scores')))
    applied = (debug.get('attack_decision') or {}).get('applied') or {}
    inline = dict(predictions({k: inputs.get(k) for k in ('resource_models', 'rival_pressure_models',
        'driving_quality_models', 'tyre_degradation_trend_models', 'defence_cost_model')}))
    inline.update(predictions(debug.get('front_attack_models')))
    previous = dict(predictions(observed))
    candidates = inputs.get('model_candidates') or []
    candidate_sources = {c.get('source_model') or c.get('source') for c in candidates}
    for results, target in ((observed, previous), (inputs, inline)):
        quality = (results.get('strategy_action_quality') or {}).get('output') or {}
        reason = quality.get('reason')
        if reason and reason != 'background_observation':
            target['strategy_action'] = {'disabled_reason': reason} if quality.get('valid') is not True else {'enabled': True}
        actions = results.get('strategy_action') if results is observed else results.get('observed_model_candidates')
        if actions:
            target['strategy_action'] = {'scores': {c['code']: c.get('score') for c in actions}}
    running = lane.get('running_model') or {}
    if (str(running.get('session_uid')), running.get('epoch')) != scope:
        running = {}
    snapshot = (record.get('decision_record') or {}).get('snapshot_id')
    models = []
    source_names = {'strategy_action' if s.startswith('strategy_action_model') else s for s in candidate_sources if s}
    for name in sorted(set(modes) | set(inline) | set(previous) | set(applied) | set(sidecars) | source_names):
        mode = (modes.get(name) or {}).get('mode')
        evidence = inline.get(name) or previous.get(name) or {}
        origin = 'frame' if name in inline or (snapshot and snapshot == binding.get('snapshot_id') and name in previous) else 'observation' if name in previous else None
        roles = []
        if name in applied:
            roles.append('进攻判断已采用')
        if name in sidecars:
            roles.append('评分进入仲裁')
        if name in source_names:
            roles.append('候选进入仲裁')
        reason = evidence.get('disabled_reason') or ''
        active = name == running.get('model')
        if active:
            status = 'running'
        elif mode == 'disabled':
            status = 'off'
        elif reason.startswith('missing_dependency:'):
            status = 'dependency'
        elif reason:
            status = 'blocked'
        elif evidence.get('score') is not None or evidence.get('scores'):
            status = 'scored'
        else:
            status = 'unknown'
        models.append(dict(name=name, mode=mode, status=status, evidence=evidence, origin=origin, roles=roles))
    return dict(models=models, observation=binding, running=running, inflight=lane.get('inflight'),
                named_sampling='running_model' in lane, candidates=candidates,
                admission_recorded='model_candidates' in inputs)


def frame_detail(record):
    raw, player = record.get('raw') or {}, record.get('player') or {}
    debug = record.get('debug') or {}
    arb = debug.get('arbiter_v2') or {}
    inputs, out = arb.get('input') or {}, arb.get('output') or {}
    voice = out.get('final_voice_action') or {}
    ranked = out.get('ordered_actions') or []
    decision = record.get('decision_record') or {}
    submission = (debug.get('speech_submission') or {}).get('event') or {}
    winner = next((c for c in ranked if c.get('code') == voice.get('code')), {})
    return dict(track=record.get('track'), lap=record.get('lap_number'), stamp=record.get('source_timestamp_ms'),
                frame=raw.get('frame_identifier'), lap_ms=raw.get('current_lap_time_ms'),
                segment=(debug.get('context') or {}).get('track_segment'), decision=decision.get('decision_id'),
                snapshot=decision.get('snapshot_id'), submission=submission, voice=voice, winner=winner,
                ranked=ranked, suppressed=out.get('suppressed_actions') or [],
                fallback=inputs.get('fallback_context') or {}, board=model_board(record, inputs),
                timing=subset(debug.get('runtime_timing') or {}, ('pipeline_latency_ms','decode_latency_ms',
                    'assemble_latency_ms','strategy_latency_ms','output_latency_ms')),
                car=subset(player, ('speed_kph','ers_pct','gap_ahead_s','gap_behind_s','position')),
                raw=subset(raw, ('lap_distance_m','gear','throttle','brake','ers_store_energy','fuel_in_tank',
                    'raw_fuel_laps_remaining','fuel_laps_remaining_source','front_rival_name','rear_rival_name')),
                fuel=(decision.get('assessment') or {}).get('fuel') or {})


def receipt_events(record):
    """Separate the lifecycle event's owner from the decision that drained the receipt."""
    speech = (record.get('debug') or {}).get('speech_submission') or {}
    for receipt in speech.get('receipts') or []:
        uid, epoch = str(receipt.get('session_uid', record.get('session_uid'))), receipt.get('session_epoch', record.get('session_epoch', 0))
        base = dict(race=f'{uid}:{epoch}', sid=receipt.get('submission_id'), decision=receipt.get('decision_id'),
                    status=receipt.get('status'), bound=None, text=None, code=None, event_ms=None, reason=None)
        lifecycle = receipt.get('lifecycle') or {}
        main = lifecycle.get('event') or {}
        attack = receipt.get('attack_radio') or {}
        if main.get('event_type') == 'idle' and attack.get('reason'):
            yield dict(base, kind='withheld', code='ATTACK_WINDOW', reason=attack['reason'])
        elif receipt.get('status') in ('expired','superseded','closed','delivery_unknown'):
            kind = 'unknown' if receipt['status'] == 'delivery_unknown' else 'withheld'
            yield dict(base, kind=kind, reason=receipt.get('error') or receipt['status'])
        seen = set()
        for event in (main, lifecycle.get('completed_output'), lifecycle.get('cancelled_output')):
            if not event or event.get('event_type') in (None, 'idle'):
                continue
            kind = event['event_type']
            key = (kind, event.get('output_event_id'), event.get('request_id'))
            if key in seen:
                continue
            seen.add(key)
            meta = event.get('metadata') or {}
            ref = event.get('snapshot_binding_id') or ''
            prefix = 'snap:'+uid+':'
            # A delayed player event can belong to a different submission.
            bound = int(ref[len(prefix):]) if ref.startswith(prefix) and ref[len(prefix):].isdigit() else None
            request = event.get('request_id') or ''
            request_prefix = 'req:strategy:'+uid+':'
            if not ref and request.startswith(request_prefix) and request[len(request_prefix):].isdigit():
                bound = int(request[len(request_prefix):])
            event_scope = meta.get('session_scope')
            if event_scope and tuple(map(str,event_scope)) != (uid,str(epoch)):
                continue
            yield dict(base, kind=kind, bound=bound, text=meta.get('race_voice_spoken') or event.get('speak_text'),
                       code=event.get('action_code'), event_ms=meta.get('radio_event_ms'),
                       reason=meta.get('reason'), speaker=meta.get('source_kind'), persona=meta.get('personality'),
                       binding=ref, request=event.get('request_id'),
                       output=event.get('output_event_id'), output_session=event.get('output_session_id'))
