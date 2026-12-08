"""不连接小车、不依赖ROS：--mode task 状态机离线回归。

覆盖执行单第6节的任务侧判据：start一次、重复start、错误类别、旧帧/重复stamp/未来stamp、
只成功一次、单帧detected=false不自动未找到、search_finished门控、取消、新任务替代、
位置默认未知、demo房间标记、非法事件拒绝、旧ID不复活、迟到结果丢弃重确认。
"""
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from task_state import (ITEM_AUDIO, STATUS_AUDIO, TARGET_LABELS,  # noqa: E402
                        TaskEventError, TaskManager, parse_task_event)

VERBOSE = os.environ.get('TASK_TEST_VERBOSE') == '1'
checks = []


def check(name, condition):
    checks.append((name, bool(condition)))
    if VERBOSE:
        print('%s %s' % ('ok  ' if condition else 'FAIL', name))
    if not condition:
        print('FAIL: %s' % name)


def ev(event, task_id='demo-001', **extra):
    payload = {'event': event, 'task_id': task_id}
    payload.update(extra)
    return json.dumps(payload)


def expect_reject(name, text):
    try:
        parse_task_event(text)
    except TaskEventError:
        check(name, True)
    else:
        check(name, False)


def start_action(actions, label='start'):
    hits = [a for a in actions if a['op'] == 'play' and a['label'] == label]
    return hits[0] if len(hits) == 1 else None


def feed(manager, labels, stamps, start=0.1, step=0.1):
    """按递增stamp与递增时刻喂帧，返回过程中产生的所有 action。"""
    out = []
    now = start
    for stamp in stamps:
        out.extend(manager.observe(labels, stamp, now))
        now += step
    return out


# ---- 素材命名与白名单一致性 ----
check('九类白名单固定', TARGET_LABELS == ('apple', 'banana', 'book', 'bottle', 'cup',
                                          'keyboard', 'mouse', 'orange', 'teacup'))
check('物品音频是裸文件名', all('/' not in v for v in ITEM_AUDIO.values()))
expected_status = {'search_start': 'status/search_start.wav',
                   'target_found': 'status/target_found.wav',
                   'search_not_found': 'status/search_not_found.wav',
                   'task_cancelled': 'status/task_cancelled.wav',
                   'position_unknown': 'status/position_unknown.wav'}
check('状态音频落在status子目录', STATUS_AUDIO == expected_status)

# ---- start 一次 ----
m = TaskManager()
actions = m.on_event(ev('start', target_label='banana'), now=0.0)
a = start_action(actions)
check('start 产生一条开始作业', a is not None)
check('开始提示＋指定物品顺序正确',
      a and a['wavs'] == ['status/search_start.wav', 'banana.wav'])
check('开始作业使用状态优先级', a and a['priority'] == 1)
check('开始作业记录task_id与代次', a and a['task_id'] == 'demo-001' and a['epoch'] == 1)
check('开始作业非演示位置', a and a['demo_location'] is False)
check('当前任务进入searching', m.phase == 'searching')

# ---- 重复 start 幂等 ----
m2 = TaskManager()
m2.on_event(ev('start', target_label='banana'), now=0.0)
check('重复start同ID不重播', m2.on_event(ev('start', target_label='banana'), now=0.5) == [])
check('重复start不重置代次', m2.current['epoch'] == 1)
feed(m2, ['banana'], [1, 2], start=0.6)
check('重复start不重置已累计帧数',
      m2.det.active.get('yolo:banana', {}).get('count') == 2)

# ---- 错误类别不成功 ----
m3 = TaskManager()
m3.on_event(ev('start', target_label='banana'), now=0.0)
check('请求banana只发apple不确认', feed(m3, ['apple'], [1, 2, 3]) == []
      and m3.phase == 'searching')
check('错误类别不占用候选', not m3.det.active)

# ---- 重复/倒序/过期stamp ----
m4 = TaskManager()
m4.on_event(ev('start', target_label='banana'), now=0.0)
check('同一stamp重复3次不确认', feed(m4, ['banana'], [7, 7, 7]) == []
      and m4.phase == 'searching')
m5 = TaskManager()
m5.on_event(ev('start', target_label='banana'), now=0.0)
check('倒序stamp不确认', feed(m5, ['banana'], [9, 8, 7]) == []
      and m5.phase == 'searching')
m6 = TaskManager()
m6.on_event(ev('start', target_label='banana'), now=0.0)
check('过期断流重新计数', feed(m6, ['banana'], [1, 2], start=0.1) == []
      and feed(m6, ['banana'], [3], start=0.9) == []
      and m6.phase == 'searching')

# ---- 正确目标连续新帧：只成功一次 ----
m7 = TaskManager()
m7.on_event(ev('start', target_label='banana'), now=0.0)
found = feed(m7, ['banana'], [1, 2, 3], start=0.1)
r = start_action(found, 'result')
check('三帧后确认找到', r is not None and m7.phase == 'found')
check('结果组合顺序：找到→物品→位置未知',
      r and r['wavs'] == ['status/target_found.wav', 'banana.wav',
                          'status/position_unknown.wav'])
check('结果组合优先级高于状态提示', r and r['priority'] == 2)
check('结果记录触发stamp', m7.current['found_stamp'] == 3)
check('成功后不再确认', feed(m7, ['banana'], [4, 5, 6], start=0.6) == [])
check('成功后目标消失也不重复', m7.no_target(1.5) == [] and m7.phase == 'found')
check('成功后不能报未找到',
      m7.on_event(ev('search_finished', reason='exhausted'), now=2.0) == []
      and m7.phase == 'found')

# ---- 单次 detected=false 不自动未找到 ----
m8 = TaskManager()
m8.on_event(ev('start', target_label='banana'), now=0.0)
m8.observe(['banana'], 1, 0.1)
m8.observe(['banana'], 2, 0.2)
check('detected=false 不产生任何动作', m8.no_target(0.25) == [] and m8.phase == 'searching')
check('detected=false 清空候选', not m8.det.active)
check('候选清理后单帧不足以确认', m8.observe(['banana'], 3, 0.3) == [])

# ---- search_finished 门控与幂等 ----
m9 = TaskManager()
m9.on_event(ev('start', target_label='cup'), now=0.0)
fin = m9.on_event(ev('search_finished', reason='exhausted'), now=1.0)
n = start_action(fin, 'not_found')
check('搜索结束播未找到', n is not None and n['wavs'] == ['status/search_not_found.wav'])
check('未找到作业优先级为状态级', n and n['priority'] == 1)
check('重复search_finished不重播',
      m9.on_event(ev('search_finished', reason='timeout'), now=1.5) == [])
check('未找到后迟到的检出不触发',
      feed(m9, ['cup'], [10, 11, 12], start=2.0) == [] and m9.phase == 'not_found')
check('未找到后cancel只清残留不播取消',
      [x['op'] for x in m9.on_event(ev('cancel'), now=3.0)] == ['revoke'])

# ---- 取消 ----
m10 = TaskManager()
m10.on_event(ev('start', target_label='banana'), now=0.0)
cancel = m10.on_event(ev('cancel'), now=0.5)
check('取消先作废旧音频再播取消提示',
      [x['op'] for x in cancel] == ['revoke', 'play'])
c = start_action(cancel, 'cancel')
check('取消提示最高优先级', c and c['priority'] == 3)
check('取消提示仅一句', c and c['wavs'] == ['status/task_cancelled.wav'])
check('取消后进入终态', m10.phase == 'cancelled')
check('重复cancel幂等', m10.on_event(ev('cancel'), now=0.6) == [])
check('取消后旧ID不能复活',
      m10.on_event(ev('start', target_label='banana'), now=0.7) == [])
check('取消后迟到检出无效', feed(m10, ['banana'], [10, 11, 12], start=1.0) == [])

# ---- 已找到后取消：保留事实并作废结果句 ----
m11 = TaskManager()
m11.on_event(ev('start', target_label='banana'), now=0.0)
feed(m11, ['banana'], [1, 2, 3], start=0.1)
m11.mark_result_started('demo-001', m11.current['epoch'])
cancel = m11.on_event(ev('cancel'), now=0.8)
check('成功后取消仍播取消提示', start_action(cancel, 'cancel') is not None)
check('成功后取消保留已找到事实', m11.current['found_stamp'] == 3
      and m11.current['result_audio_cancelled'] is True)
check('取消后结果作业失效', m11.job_valid('demo-001', m11.current['epoch'], 'result') is False)

# ---- 新任务B替代A ----
ma = TaskManager()
ma.on_event(ev('start', task_id='task-A', target_label='banana'), now=0.0)
ma.observe(['banana'], 1, 0.1)
ma.observe(['banana'], 2, 0.2)
replaced = ma.on_event(ev('start', task_id='task-B', target_label='cup'), now=0.3)
check('新任务先撤销旧任务',
      [x['op'] for x in replaced][0] == 'revoke'
      and replaced[0]['task_id'] == 'task-A')
check('新任务只播自己的开始与物品',
      start_action(replaced, 'start')['wavs'] == ['status/search_start.wav', 'cup.wav'])
check('A的search_finished不影响B',
      ma.on_event(ev('search_finished', task_id='task-A', reason='exhausted'), now=0.4) == []
      and ma.task_id == 'task-B' and ma.phase == 'searching')
check('B的候选从零开始，A的帧不累计',
      feed(ma, ['cup'], [3, 4], start=0.5) == [] and ma.phase == 'searching')
check('B用新stamp可正常确认',
      ma.observe(['cup'], 5, 0.8) != [] and ma.phase == 'found')
check('被替代的A不能复活',
      ma.on_event(ev('start', task_id='task-A', target_label='banana'), now=1.0) == [])

# ---- 位置未知 vs 演示房间 ----
md = TaskManager(demo_room='room2')
md.on_event(ev('start', target_label='banana'), now=0.0)
demo = start_action(feed(md, ['banana'], [1, 2, 3], start=0.1), 'result')
check('演示房间替换位置未知句',
      demo and demo['wavs'] == ['status/target_found.wav', 'banana.wav', 'room2.wav'])
check('演示房间标记 demo_location', demo and demo['demo_location'] is True)
plain = TaskManager()
plain.on_event(ev('start', target_label='banana'), now=0.0)
plain_result = start_action(feed(plain, ['banana'], [1, 2, 3], start=0.1), 'result')
check('非演示模式绝不含房间片段',
      plain_result is not None
      and all(not w.startswith('room') for w in plain_result['wavs']))

# ---- 迟到结果丢弃并重新确认 ----
ml = TaskManager()
ml.on_event(ev('start', target_label='banana'), now=0.0)
feed(ml, ['banana'], [1, 2, 3], start=0.1)
check('迟到结果可丢弃', ml.discard_result('demo-001', ml.current['epoch'], now=1.0) is True)
check('丢弃后退回searching', ml.phase == 'searching')
check('丢弃后需重新凑3帧',
      feed(ml, ['banana'], [4, 5], start=1.1) == []
      and ml.observe(['banana'], 6, 1.3) != [])
ml2 = TaskManager()
ml2.on_event(ev('start', target_label='banana'), now=0.0)
feed(ml2, ['banana'], [1, 2, 3], start=0.1)
ml2.mark_result_started('demo-001', ml2.current['epoch'])
check('已开播的结果不接受迟到丢弃',
      ml2.discard_result('demo-001', ml2.current['epoch'], now=1.0) is False)

# ---- 作业有效性与相位绑定 ----
mp = TaskManager()
start_actions = mp.on_event(ev('start', target_label='book'), now=0.0)
epoch = start_actions[0]['epoch']
check('searching阶段开始作业有效', mp.job_valid('demo-001', epoch, 'start') is True)
feed(mp, ['book'], [1, 2, 3], start=0.1)
check('找到后开始作业失效', mp.job_valid('demo-001', epoch, 'start') is False)
check('找到后结果作业有效', mp.job_valid('demo-001', epoch, 'result') is True)
check('找到后取消作业无效', mp.job_valid('demo-001', epoch, 'cancel') is False)
check('错误代次一律无效', mp.job_valid('demo-001', epoch + 99, 'result') is False)

# ---- 节点侧可选超时 ----
mt = TaskManager(search_timeout=5.0)
mt.on_event(ev('start', target_label='apple'), now=0.0)
check('超时窗口未到不结束', mt.search_timeout_event(now=4.9) == []
      and mt.phase == 'searching')
timeout_actions = mt.search_timeout_event(now=5.1)
check('超时窗口到点播未找到', start_action(timeout_actions, 'not_found') is not None)
check('超时后区分窗口超时', mt.current['finish_reason'] == 'timeout')

# ---- 非法事件全部拒绝且不改状态 ----
mg = TaskManager()
mg.on_event(ev('start', target_label='banana'), now=0.0)
snapshot = dict(mg.current)
for name, text in [
        ('未知事件', ev('explode')),
        ('非法JSON', '{oops'),
        ('非对象载荷', json.dumps(['start'])),
        ('task_id为空', ev('start', task_id='   ', target_label='banana')),
        ('task_id过长', ev('start', task_id='x' * 65, target_label='banana')),
        ('task_id含控制字符', '{"event":"start","task_id":"a\\u0007b","target_label":"banana"}'),
        ('目标不在白名单', ev('start', target_label='person')),
        ('目标含路径', ev('start', target_label='../../etc/passwd')),
        ('reason非法', ev('search_finished', reason='done')),
        ('start缺目标', json.dumps({'event': 'start', 'task_id': 'demo-001'})),
        ('超长载荷', 'x' * 5000)]:
    expect_reject('%s被拒绝' % name, text)
    try:
        mg.on_event(text, now=0.5)
    except TaskEventError:
        pass
    else:
        check('%s不进入状态机' % name, False)
check('被拒事件不改变当前任务', mg.current == snapshot)

failures = [n for n, ok in checks if not ok]
print(('PASS: %d checks (task mode state machine, offline)' % len(checks))
      if not failures else 'FAILED: %s' % failures)
raise SystemExit(1 if failures else 0)
