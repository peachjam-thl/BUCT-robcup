"""不连接小车：YOLO JSON帧校验回归（低分、过期、未来、非法框、无目标）。

detect 与 task 两种模式共用 yolo_frame.parse_yolo_frame，这里锁定其行为，
防止为了任务模式而放松原有 v3 的0.5秒新鲜度与3帧确认前提。
"""
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from yolo_frame import FrameError, parse_yolo_frame  # noqa: E402

ALLOWED = {x: x + '.wav' for x in
           ('apple', 'banana', 'book', 'bottle', 'cup',
            'keyboard', 'mouse', 'orange', 'teacup')}
NOW = 1000.0
BOX = [10, 10, 50, 60]
VERBOSE = os.environ.get('TASK_TEST_VERBOSE') == '1'
checks = []


def check(name, condition):
    checks.append((name, bool(condition)))
    if VERBOSE:
        print('%s %s' % ('ok  ' if condition else 'FAIL', name))
    if not condition:
        print('FAIL: %s' % name)


def stamp_of(ros_now):
    whole = int(ros_now)
    return {'sec': whole, 'nanosec': int(round((ros_now - whole) * 1e9))}


def frame(rows=None, labels=None, score=0.9, when=None, boxes=None,
          detected=None, status='ok', include_detections=True):
    if labels is not None:
        rows = [{'label': x, 'score': score, 'bbox_xyxy': BOX} for x in labels]
    rows = rows if rows is not None else []
    payload = {'stamp': stamp_of(NOW if when is None else when)}
    if detected is not None:
        payload['detected'] = detected
    if status != 'ok':
        payload['status'] = status
    if include_detections:
        payload['detections'] = rows
    else:
        payload.update(rows[0] if rows else {})
    return json.dumps(payload)


def expect_error(name, text, ros_now=NOW):
    try:
        parse_yolo_frame(text, ros_now, 0.55, ALLOWED)
    except FrameError:
        check(name, True)
    else:
        check(name, False)


labels, stamp = parse_yolo_frame(frame(labels=['banana']), NOW, 0.55, ALLOWED)
check('正常帧保留白名单内目标', labels == ['banana'])
check('正常帧返回纳秒stamp', stamp == 1000 * 10 ** 9)

labels, _ = parse_yolo_frame(frame(labels=['banana'], score=0.5), NOW, 0.55, ALLOWED)
check('低分(0.50)被过滤', labels == [])
labels, _ = parse_yolo_frame(frame(labels=['banana'], score=0.55), NOW, 0.55, ALLOWED)
check('边界分(0.55)保留', labels == ['banana'])

labels, _ = parse_yolo_frame(frame(labels=['person', 'banana']), NOW, 0.55, ALLOWED)
check('白名单外类别被过滤', labels == ['banana'])

labels, _ = parse_yolo_frame(frame(labels=[], detected=False), NOW, 0.55, ALLOWED)
check('detected=false 视为无目标', labels is None)
labels, _ = parse_yolo_frame(frame(labels=[], status='error'), NOW, 0.55, ALLOWED)
check('status!=ok 视为无目标', labels is None)

expect_error('过期stamp(1.0s前)被拒绝', frame(labels=['banana'], when=NOW - 1.0))
expect_error('未来stamp(0.5s后)被拒绝', frame(labels=['banana'], when=NOW + 0.5))
expect_error('纳秒越界被拒绝', json.dumps({'stamp': {'sec': 1000, 'nanosec': 10 ** 9},
                                        'detections': []}))
expect_error('sec为浮点被拒绝', json.dumps({'stamp': {'sec': 1000.0, 'nanosec': 0},
                                        'detections': []}))
expect_error('缺stamp被拒绝', json.dumps({'detections': []}))
expect_error('超大sec被拒绝(不抛OverflowError)',
             json.dumps({'stamp': {'sec': 10 ** 400, 'nanosec': 0}, 'detections': []}))
expect_error('零面积框被拒绝',
             frame(rows=[{'label': 'banana', 'score': 0.9, 'bbox_xyxy': [10, 10, 10, 60]}]))
expect_error('框长度非4被拒绝',
             frame(rows=[{'label': 'banana', 'score': 0.9, 'bbox_xyxy': [10, 10, 50]}]))
expect_error('NaN分数被拒绝',
             frame(rows=[{'label': 'banana', 'score': float('nan'),
                          'bbox_xyxy': BOX}]))
expect_error('缺label被拒绝',
             frame(rows=[{'score': 0.9, 'bbox_xyxy': BOX}]))
expect_error('detections非列表被拒绝', json.dumps({'stamp': stamp_of(NOW),
                                               'detections': 'banana'}))
expect_error('非法JSON被拒绝', 'not json')
expect_error('非对象载荷被拒绝', json.dumps(['banana']))
expect_error('空字符串被拒绝', '')

legacy = json.dumps({'stamp': stamp_of(NOW), 'label': 'banana', 'score': 0.9,
                     'bbox_xyxy': BOX, 'detected': True})
labels, _ = parse_yolo_frame(legacy, NOW, 0.55, ALLOWED)
check('旧单行载荷仍可用', labels == ['banana'])

labels, _ = parse_yolo_frame(frame(labels=[]), NOW, 0.55, ALLOWED)
check('空检测列表返回空列表而非None', labels == [])

failures = [n for n, ok in checks if not ok]
print('PASS: %d checks (score/stamp/bbox/no-target/legacy payload)' % len(checks)
      if not failures else 'FAILED: %s' % failures)
raise SystemExit(1 if failures else 0)
