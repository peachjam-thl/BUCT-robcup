#!/usr/bin/env python3
"""用实际状态机/队列日志验证板端探针解析与退出清理，不需要ROS或声卡。

分三组：
  A. evaluate_log 在真实 TaskManager/PlaybackQueue 日志上的判据（含反例）；
  B. build_summary 的通过门控（中断/未完成/子进程未退出/图查询未知都不许 PASS）；
  C. stop_child 与 PublisherCounter 的“退出不抛异常、不查已关闭的图”行为。
"""
import contextlib
import io
import os
import pathlib
import signal
import subprocess
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / 'tools'))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / 'tests'))
from playback_queue import Job, PlaybackQueue, silence_player
from task_state import TaskManager
from probe_task_announcer_ros import (PublisherCounter, build_summary,
                                      evaluate_log, stop_child, write_outputs)

VERBOSE = os.environ.get('TASK_TEST_VERBOSE') == '1'
checks = []


def check(name, condition):
    checks.append((name, bool(condition)))
    if VERBOSE:
        print('%s %s' % ('ok  ' if condition else 'FAIL', name))
    if not condition:
        print('FAIL: %s' % name)


class FakeProc:
    """假子进程：记录收到的信号，可让 wait 按顺序抛异常。"""

    def __init__(self, running=True, wait_raises=()):
        self.pid = 424242
        self.running = running
        self.signals = []
        self.wait_raises = list(wait_raises)
        self.wait_calls = 0

    def poll(self):
        return None if self.running else 0

    def send_signal(self, sig):
        self.signals.append(sig)

    def wait(self, timeout=None):
        self.wait_calls += 1
        if self.wait_raises:
            raise self.wait_raises.pop(0)
        self.running = False
        return 0


class FakeNode:
    """假节点：count_publishers 可返回值、抛异常或计数调用次数。"""

    def __init__(self, values=(), error=None):
        self.values = list(values)
        self.error = error
        self.calls = 0

    def count_publishers(self, topic):
        self.calls += 1
        if self.error is not None:
            raise self.error
        if not self.values:
            raise AssertionError('没有更多预设值')
        return self.values.pop(0)


class MissingGraph(Exception):
    """模拟 context 已关闭时的图查询失败。"""


def build_real_logs():
    import json
    lines = []
    manager = TaskManager(log=lines.append)
    queue = PlaybackQueue(silence_player(), '.', log=lines.append)
    queue.validator = lambda job: manager.job_valid(job.task_id, job.epoch, job.label)

    def event(payload):
        return manager.on_event(json.dumps(payload))

    def play(actions):
        for action in actions:
            if action['op'] == 'play':
                job = Job(action['wavs'], action['priority'], action['task_id'],
                          action['epoch'], action['label'], time.monotonic())
                queue.put(job)
                queue._play_job(job)

    play(event(dict(event='start', task_id='probe-1', target_label='banana')))
    event(dict(event='start', task_id='probe-1', target_label='banana'))
    play(event(dict(event='start', task_id='probe-4', target_label='cup')))
    for stamp in (1, 2, 3):
        actions = manager.observe(['cup'], stamp)
    play(actions)
    event(dict(event='search_finished', task_id='probe-4', reason='exhausted'))
    return '\n'.join(lines)


def main():
    text = build_real_logs()
    result = evaluate_log(text, 0, 0)
    check('开始提示只入队一次', result['start_queued_once'])
    check('开始提示完整播完', result['start_played_in_full'])
    check('重复start被忽略', result['duplicate_start_ignored'])
    check('结果顺序正确', result['correct_result_order'])
    check('结果只报一次SPOKEN', result['correct_result_spoken_once'])
    check('成功后不报未找到', result['found_never_reports_not_found'])
    check('无detected=false也不自动未找到', result['false_frame_no_auto_not_found'])
    check('未找到计数为1时判据失败',
          not evaluate_log(text, 0, 1)['false_frame_no_auto_not_found'])
    check('未找到计数未知(None)时判据失败',
          not evaluate_log(text, 0, None)['false_frame_no_auto_not_found'])
    check('存在cmd_vel发布者时判据失败',
          not evaluate_log(text, 1, 0)['no_cmd_vel_publisher'])
    wrong_order = text.replace('wav=cup.wav', 'wav=wrong.wav')
    check('结果片段错位时判据失败', not evaluate_log(wrong_order, 0, 0)['correct_result_order'])
    bad = text + '\n[QUEUE] task=probe-2 epoch=1 label=result prio=2 wavs=apple.wav'
    check('错误类别一旦入队就不能通过', not evaluate_log(bad, 0, 0)['wrong_label_no_result'])
    check('evaluate_log只返回判据键', len(result) == 20
          and not {'simulated', 'domain', 'pass'} & set(result))

    # ---- B. 通过门控 ----
    green = {key: True for key in result}
    ok = build_summary(dict(green), cmd_vel_publishers=0)
    check('全部判据通过时PASS', ok['pass'] is True and ok['run_completed'] is True)
    check('有error时不许PASS',
          build_summary(dict(green), error='boom', cmd_vel_publishers=0)['pass'] is False)
    interrupted = build_summary(dict(green), interrupted=True, cmd_vel_publishers=0)
    check('被中断时不许PASS', interrupted['pass'] is False
          and interrupted['interrupted'] is True)
    hung = build_summary(dict(green), child_exited=False, cmd_vel_publishers=0)
    check('子进程未退出不许PASS', hung['pass'] is False)
    unknown = build_summary(dict(green), cmd_vel_publishers=None)
    check('图查询未知时PASS仍取决于判据',
          unknown['cmd_vel_publishers'] is None and unknown['pass'] is True)
    one_red = dict(green)
    one_red['no_play_failed'] = False
    check('任一判据失败即不许PASS',
          build_summary(one_red, cmd_vel_publishers=0)['pass'] is False)
    check('summary保留模拟标记', build_summary(dict(green))['simulated'] is True
          and build_summary(dict(green))['domain'] == '112')

    # ---- C. 退出清理 ----
    check('无子进程时返回no-process', stop_child(None) == (False, 'no-process'))
    exited = FakeProc(running=False)
    check('已退出子进程不再发信号', stop_child(exited) == (True, 'already-exited')
          and exited.signals == [])
    normal = FakeProc()
    check('正常子进程用SIGINT停止', stop_child(normal) == (True, 'sigint'))
    check('SIGINT确实发出', normal.signals == [signal.SIGINT])
    stuck_group = []
    late = FakeProc(wait_raises=[subprocess.TimeoutExpired('x', 1)])
    check('SIGINT超时后升级SIGTERM',
          stop_child(late, killpg=lambda pid, sig: stuck_group.append((pid, sig)))
          == (True, 'sigterm'))
    check('SIGTERM发给自己的进程组', stuck_group == [(late.pid, signal.SIGTERM)])
    hopeless = FakeProc(wait_raises=[subprocess.TimeoutExpired('x', 1),
                                     subprocess.TimeoutExpired('x', 1)])
    check('两次wait都超时不外抛',
          stop_child(hopeless, killpg=lambda pid, sig: None) == (False, 'still-running'))

    cached = PublisherCounter(FakeNode(values=[2]))
    check('首轮采样拿到发布者数', cached.poll() is True and cached.final() == 2)
    cached.node.error = MissingGraph('context is not valid')
    check('图查询失败返回False', cached.poll() is False)
    check('图查询失败后仍用缓存值', cached.final() == 2)
    check('图查询失败不改变已采样最大值', cached.best == 2)
    never = PublisherCounter(FakeNode(error=MissingGraph('context is not valid')))
    never.poll()
    calls_before = never.node.calls
    check('从未采到值时为未知(None)', never.final() is None)
    check('final不再查图', never.node.calls == calls_before)
    check('错误原因被记录', 'context is not valid' in never.last_error)

    # 落盘失败只返回False：用“一个已存在的文件”当输出目录，必然 NotADirectoryError。
    broken_target = pathlib.Path(__file__).resolve().parents[1] / 'tools' / 'yolo_frame.py'
    with contextlib.redirect_stderr(io.StringIO()):
        tolerated = write_outputs(broken_target, {'simulated': True}, {'pass': False})
    check('输出目录不可写时不抛异常', tolerated is False)

    failures = [n for n, ok in checks if not ok]
    print(('PASS: %d probe checks (log parsing + exit gating + cleanup; no ROS/audio)'
           % len(checks)) if not failures else 'FAILED: %s' % failures)
    raise SystemExit(1 if failures else 0)


if __name__ == '__main__':
    main()
