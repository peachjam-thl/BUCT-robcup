"""不连接小车、不依赖ROS：串行播放队列离线回归（假播放器，不调声卡）。

覆盖：顺序、任务提示不被0.5秒新鲜度截断、结果抢占开始提示、取消立即中断并先停后播、
有界队列、设备/文件失败不报SPOKEN、迟到结果丢弃、退出及时、无shell=True。
"""
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
from playback_queue import (Job, PlaybackAborted, PlaybackQueue,  # noqa: E402
                            silence_player)

AUDIO_DIR = '/fake/audio'
VERBOSE = os.environ.get('TASK_TEST_VERBOSE') == '1'
checks = []
LOGS = []


def check(name, condition):
    checks.append((name, bool(condition)))
    if VERBOSE:
        print('%s %s' % ('ok  ' if condition else 'FAIL', name))
    if not condition:
        print('FAIL: %s' % name)


def test_log(message):
    LOGS.append(message)


def wait_for(predicate, timeout=2.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(0.01)
    return False


def rel(path):
    return os.path.relpath(path, AUDIO_DIR).replace(os.sep, '/')


class FakePlayer:
    def __init__(self, events, durations=None, missing=()):
        self.events = events
        self.durations = durations or {}
        self.missing = set(missing)

    def __call__(self, path, should_stop):
        name = rel(path)
        self.events.append(('play', name))
        if name in self.missing:
            raise FileNotFoundError(name)
        end = time.monotonic() + self.durations.get(name, 0.03)
        while time.monotonic() < end:
            if should_stop():
                self.events.append(('abort', name))
                raise PlaybackAborted(name)
            time.sleep(0.005)
        self.events.append(('done', name))


def job(wavs, priority, label, task_id='t1', epoch=1, created_at=None, demo=False):
    return Job(wavs, priority, task_id, epoch, label,
               time.monotonic() if created_at is None else created_at, demo)


def spoken_count(needle=''):
    return sum(1 for m in LOGS if m.startswith('[SPOKEN]') and needle in m)


def cancelled_count():
    return sum(1 for m in LOGS if m.startswith('[CANCELLED_AUDIO]'))


def new_queue(events, validator=None, durations=None, missing=(), maxsize=8, start=True):
    LOGS.clear()  # 每个用例独立的日志，避免上一用例的SPOKEN串味
    queue = PlaybackQueue(FakePlayer(events, durations, missing), AUDIO_DIR,
                          log=test_log, warn=test_log, maxsize=maxsize)
    queue.validator = validator
    if start:
        queue.start()
    return queue


# ---- 1. 结果组合顺序与只报一次SPOKEN ----
events = []
queue = new_queue(events)
queue.put(job(['status/target_found.wav', 'banana.wav', 'status/position_unknown.wav'],
              2, 'result'))
check('结果组合播完', wait_for(lambda: spoken_count('label=result') == 1))
order = [e for e in events if e[0] in ('play', 'done')]
check('结果组合三段顺序正确',
      [x[1] for x in order if x[0] == 'play'] ==
      ['status/target_found.wav', 'banana.wav', 'status/position_unknown.wav'])
check('SPOKEN只记一次', spoken_count() == 1)
check('未被打断', cancelled_count() == 0)
queue.close()

# ---- 2. 状态提示不依赖图像新鲜度，不会被截断 ----
events = []
queue = new_queue(events, validator=lambda j: True,
                  durations={'status/search_start.wav': 0.30, 'banana.wav': 0.30})
queue.put(job(['status/search_start.wav', 'banana.wav'], 1, 'start'))
check('开始提示完整播完(0.6s>0.5s新鲜度)', wait_for(lambda: spoken_count('label=start') == 1))
check('开始提示未出现取消', cancelled_count() == 0)
check('开始提示两段都播', [e[1] for e in events if e[0] == 'done'] ==
      ['status/search_start.wav', 'banana.wav'])
queue.close()

# ---- 3. 结果抢占正在播的开始提示 ----
events = []
queue = new_queue(events, validator=lambda j: True,
                  durations={'status/search_start.wav': 0.30, 'banana.wav': 0.30})
queue.put(job(['status/search_start.wav', 'banana.wav'], 1, 'start'))
check('开始提示已开播', wait_for(lambda: ('play', 'status/search_start.wav') in events))
queue.put(job(['status/target_found.wav', 'banana.wav',
               'status/position_unknown.wav'], 2, 'result'))
check('结果组合播完', wait_for(lambda: spoken_count('label=result') == 1))
check('开始提示被抢占', ('abort', 'status/search_start.wav') in events)
check('开始提示未报SPOKEN', spoken_count('label=start') == 0)
plays = [e[1] for e in events if e[0] == 'play']
check('抢占后从结果段继续',
      'status/target_found.wav' in plays
      and plays.index('status/target_found.wav') > plays.index('status/search_start.wav'))
abort_at = events.index(('abort', 'status/search_start.wav'))
result_at = events.index(('play', 'status/target_found.wav'))
check('先中止旧句再播结果', abort_at < result_at)
queue.close()

# ---- 4. 取消：先停旧aplay，再播取消提示，不残留尾音 ----
events = []
epoch = [1]
queue = new_queue(events, validator=lambda j: j.epoch >= epoch[0],
                  durations={'status/target_found.wav': 0.40,
                             'status/task_cancelled.wav': 0.05})
queue.put(job(['status/target_found.wav', 'banana.wav', 'status/position_unknown.wav'],
              2, 'result'))
check('结果句已开播', wait_for(lambda: ('play', 'status/target_found.wav') in events))
epoch[0] = 2
dropped = queue.revoke('t1')
queue.put(job(['status/task_cancelled.wav'], 3, 'cancel', epoch=2))
check('取消提示播完', wait_for(lambda: spoken_count('label=cancel') == 1))
check('旧结果句被中止', ('abort', 'status/target_found.wav') in events)
check('旧结果句未报SPOKEN', spoken_count('label=result') == 0)
check('旧结果句剩余片段未播放',
      not any(e[0] == 'play' and e[1] == 'status/position_unknown.wav' for e in events))
index_abort = events.index(('abort', 'status/target_found.wav'))
index_cancel = next(i for i, e in enumerate(events)
                    if e == ('play', 'status/task_cancelled.wav'))
check('先确认旧播放退出再播取消', index_abort < index_cancel)
check('撤销返回丢弃的排队作业数', dropped == 0)
queue.close()

# ---- 5. 有界队列：低优先级被挤掉，取消提示保留 ----
events = []
queue = new_queue(events, maxsize=4, start=False)
for i in range(6):
    queue.put(job(['status/search_start.wav'], 1, 'start', task_id='t%d' % i))
check('队列不超过上限', len(queue._pending) <= 4)
queue.put(job(['status/task_cancelled.wav'], 3, 'cancel', task_id='tc'))
check('高优先级可挤入满队列', any(j.label == 'cancel' for j in queue._pending))
check('挤入后仍不超过上限', len(queue._pending) <= 4)
queue.close()

# ---- 6. 撤销只影响指定任务 ----
events = []
queue = new_queue(events, maxsize=8, start=False)
queue.put(job(['status/target_found.wav'], 2, 'result', task_id='t1'))
queue.put(job(['status/search_start.wav'], 1, 'start', task_id='t2'))
check('撤销返回条数', queue.revoke('t1') == 1)
check('其他任务排队的作业仍在',
      [j.task_id for j in queue._pending] == ['t2'])
queue.close()

# ---- 7. 文件/设备失败：报PLAY_FAILED，不报SPOKEN，不卡死 ----
events = []
queue = new_queue(events, missing={'banana.wav'})
queue.put(job(['status/target_found.wav', 'banana.wav'], 2, 'result'))
check('失败作业不报SPOKEN', wait_for(lambda: any(
    m.startswith('[PLAY_FAILED]') for m in LOGS)) and spoken_count('label=result') == 0)
queue.put(job(['status/task_cancelled.wav'], 3, 'cancel', epoch=2, task_id='t2'))
check('失败后仍能继续后续作业', wait_for(lambda: spoken_count('label=cancel') == 1))
queue.close()

# ---- 8. 迟到结果丢弃并回调重新确认 ----
events = []
stale = []
queue = new_queue(events)
queue.on_stale = stale.append
queue.put(job(['status/target_found.wav', 'banana.wav'], 2, 'result',
              created_at=time.monotonic() - 1.0))
check('迟到结果被丢弃', wait_for(lambda: len(stale) == 1))
check('迟到结果未播放任何片段', not [e for e in events if e[0] == 'play'])
check('迟到结果被记录', any('late result candidate' in m for m in LOGS))
queue.close()

# ---- 9. 退出时立即中断 ----
events = []
queue = new_queue(events, durations={'status/search_start.wav': 5.0})
queue.put(job(['status/search_start.wav', 'banana.wav'], 1, 'start'))
check('长音频已开播', wait_for(lambda: ('play', 'status/search_start.wav') in events))
begin = time.monotonic()
queue.close(timeout=2.0)
check('退出在1秒内完成', time.monotonic() - begin < 1.0)
check('退出时中止播放', ('abort', 'status/search_start.wav') in events)

# ---- 10. 无shell、无声调试播放器可用 ----
for name in ('playback_queue.py', 'task_state.py', 'yolo_frame.py',
             'target_announcer.py', 'publish_task_event.py'):
    source = (ROOT / 'tools' / name).read_text(encoding='utf-8')
    check('%s 不使用shell=True' % name, 'shell=True' not in source)
    check('%s 不使用os.system' % name, 'os.system' not in source)
check('事件工具不启动子进程',
      'Popen' not in (ROOT / 'tools' / 'publish_task_event.py').read_text(encoding='utf-8'))
silent = silence_player(0.02)
silent(os.path.join(AUDIO_DIR, 'banana.wav'), lambda: False)
check('无声播放器可离线使用', True)

failures = [n for n, ok in checks if not ok]
print(('PASS: %d checks (playback queue, offline fake player)' % len(checks))
      if not failures else 'FAILED: %s' % failures)
raise SystemExit(1 if failures else 0)
