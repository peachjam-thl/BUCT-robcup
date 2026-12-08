#!/usr/bin/env python3
"""板端 task 模式静态联调探针：隔离域112注入模拟检测帧与任务事件。

只运行播报节点与本次注入，不启动相机/底盘/导航，不发运动命令。
会调用实际 aplay（设备由 --device 指定），因此需要现场听音才能声称“物理可听”；
本脚本只能证明播放调用成功、顺序正确、取消不残留。

退出规则（2026-12-08 修订）
  * /cmd_vel 发布者数只在运行期采样，退出阶段只读缓存，不再查图——避免
    context 已关闭时 count_publishers 抛 RCLError 把清理打断。
  * 子进程只根据自己的 PID 停止（SIGINT→SIGTERM），任何异常都不外抛。
  * 任何退出路径都会写 injected-events.json 与 task-summary.json；
    中断、未完成、子进程未退出、图查询未知一律记 pass=false，不当中断算通过。

产出（--output 目录）：
  task-announcer.log        播报节点原始日志（QUEUE/PLAY/SPOKEN/CANCELLED…）
  injected-events.json      本次注入的全部模拟事件与帧（明确标 simulated）
  task-summary.json         判据结果（含 interrupted / run_completed / child_exited）
"""
import argparse
import json
import os
import pathlib
import re
import signal
import subprocess
import sys
import time

DOMAIN = '112'


class PublisherCounter:
    """采样某个话题的发布者数量；退出阶段只用缓存，绝不查图。"""

    def __init__(self, node, topic='/cmd_vel'):
        self.node, self.topic = node, topic
        self.best = 0
        self.queried = False
        self.last_error = ''

    def poll(self):
        try:
            count = int(self.node.count_publishers(self.topic))
        except Exception as exc:  # 图查询失败不算错误，但也不当作0
            self.last_error = '%s: %s' % (type(exc).__name__, exc)
            return False
        self.queried = True
        self.best = max(self.best, count)
        return True

    def final(self):
        """返回运行期见过的最大发布者数；一次都没查成功则返回 None（未知）。"""
        return self.best if self.queried else None


def stop_child(proc, timeout=6.0, killpg=None):
    """只停止自己启动的子进程；任何异常都不外抛，返回 (stopped, how)。

    killpg 可注入（默认 os.killpg）；Windows 无 os.killpg，此时退化为不发进程组信号，
    但本探针只在板端 Linux 运行，电脑侧仅用于导入测试。
    """
    kill_group = killpg or getattr(os, 'killpg', None)
    if proc is None:
        return False, 'no-process'
    try:
        if proc.poll() is not None:
            return True, 'already-exited'
    except Exception:
        pass
    try:
        proc.send_signal(signal.SIGINT)
    except Exception:
        pass
    try:
        proc.wait(timeout=timeout)
        return True, 'sigint'
    except subprocess.TimeoutExpired:
        pass
    except Exception:
        pass
    if kill_group is not None:
        try:
            kill_group(proc.pid, signal.SIGTERM)
        except Exception:
            pass
    try:
        proc.wait(timeout=3.0)
        return True, 'sigterm'
    except Exception:
        return False, 'still-running'


def start_announcer(args, logpath):
    announcer = args.announcer or str(
        pathlib.Path.home() / 'tools' / 'target_announcer.py')
    command = ['python3', announcer, '--mode', 'task', '--device', args.device,
               '--task-topic', args.task_topic]
    if args.audio_dir:
        command += ['--audio-dir', args.audio_dir]
    env = dict(os.environ, ROS_DOMAIN_ID=DOMAIN, PYTHONUNBUFFERED='1')
    with logpath.open('w') as log:
        return subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT,
                                start_new_session=True, env=env)


def build_summary(checks, error='', interrupted=False, child_exited=True,
                  cmd_vel_publishers=None, domain=DOMAIN):
    """判据汇总：run_completed/child_exited 不满足时，即使逐条检查全绿也不许 pass。"""
    summary = {
        'domain': domain,
        'simulated': True,
        'run_completed': not error and not interrupted,
        'interrupted': bool(interrupted),
        'child_exited': bool(child_exited),
        'cmd_vel_publishers': cmd_vel_publishers,
        'error': error,
    }
    summary.update(checks)
    summary['pass'] = bool(summary['run_completed'] and summary['child_exited']
                           and all(checks.values()))
    return summary


def write_outputs(output_dir, injected, summary):
    """任何退出路径都尽力留证；写失败只返回 False，不抛异常打断收尾。"""
    ok = True
    try:
        (output_dir / 'injected-events.json').write_text(
            json.dumps(injected, ensure_ascii=False, indent=2), encoding='utf-8')
    except Exception as exc:
        ok = False
        print('WARN: 写入 injected-events.json 失败: %s' % exc, file=sys.stderr)
    try:
        (output_dir / 'task-summary.json').write_text(
            json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
    except Exception as exc:
        ok = False
        print('WARN: 写入 task-summary.json 失败: %s' % exc, file=sys.stderr)
    return ok


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--device', required=True)
    parser.add_argument('--output', type=pathlib.Path, required=True)
    parser.add_argument('--audio-dir', default='')
    parser.add_argument('--task-topic', default='/task_event')
    parser.add_argument('--announcer', default='')
    args = parser.parse_args()
    os.environ['ROS_DOMAIN_ID'] = DOMAIN  # 只允许隔离域，禁止指向生产域10

    import rclpy
    from rclpy.time import Duration
    from std_msgs.msg import String

    args.output.mkdir(parents=True, exist_ok=True)
    logpath = args.output / 'task-announcer.log'
    injected = {'simulated': True,
                'note': '模拟注入，不是真实物品识别，也不代表物理听音通过',
                'frames': [], 'events': []}
    finish_sent_at_not_found = None
    error = ''
    interrupted = False
    proc = None

    rclpy.init()
    node = rclpy.create_node('probe_task_announcer')
    det_pub = node.create_publisher(String, '/yolo/detection', 10)
    task_pub = node.create_publisher(String, args.task_topic, 10)
    counter = PublisherCounter(node)

    def spin(seconds):
        end = time.monotonic() + seconds
        next_poll = 0.0
        while time.monotonic() < end:
            rclpy.spin_once(node, timeout_sec=0.01)
            if time.monotonic() >= next_poll:   # 图查询限频5Hz，避免干扰播放时序
                counter.poll()
                next_poll = time.monotonic() + 0.2
            if proc is not None and proc.poll() is not None:
                raise RuntimeError('播报子进程提前退出，检查 task-announcer.log')

    def stamp_msg(age=0.0):
        now = node.get_clock().now() - Duration(seconds=age)
        return now.to_msg()

    def send_frame(labels, scores=None, stamp=None, detected=None,
                   status='ok', tag=''):
        scores = scores or [0.9] * len(labels)
        rows = [{'label': label, 'score': score, 'bbox_xyxy': [10, 20, 60, 90]}
                for label, score in zip(labels, scores)]
        message_stamp = stamp if stamp is not None else stamp_msg()
        payload = {'simulated': True, 'stamp': {'sec': message_stamp.sec,
                                                'nanosec': message_stamp.nanosec},
                   'detections': rows}
        if detected is not None:
            payload['detected'] = detected
        if status != 'ok':
            payload['status'] = status
        injected['frames'].append(dict(tag=tag, payload=payload))
        det_pub.publish(String(data=json.dumps(payload)))

    def send_event(payload):
        injected['events'].append(payload)
        task_pub.publish(String(data=json.dumps(payload)))

    try:
        proc = start_announcer(args, logpath)
        end = time.monotonic() + 10
        while (det_pub.get_subscription_count() == 0
               or task_pub.get_subscription_count() == 0):
            if time.monotonic() > end:
                raise SystemExit('播报节点未在10秒内就绪，检查启动日志')
            spin(0.1)
        spin(0.5)
        if task_pub.get_subscription_count() != 1:
            raise RuntimeError('隔离域存在重复任务订阅者；停止测试，不终止其他会话')

        # 1) start一次：开始提示＋物品各播一次，且不被0.5秒新鲜度截断
        send_event({'event': 'start', 'task_id': 'probe-1', 'target_label': 'banana'})
        spin(0.2)
        for _ in range(2):
            send_frame(['banana'], tag='probe-1-under-confirm')
            spin(0.1)
        spin(4.5)

        # 2) 重复start同ID：不重播
        send_event({'event': 'start', 'task_id': 'probe-1', 'target_label': 'banana'})
        spin(0.3)

        # 3) 错误类别：请求banana只发apple
        send_event({'event': 'start', 'task_id': 'probe-2', 'target_label': 'banana'})
        for _ in range(3):
            send_frame(['apple'], tag='probe-2-wrong-label')
            spin(0.12)
        spin(0.4)

        # 4) 重复stamp／过期帧／未来帧／低分：不能凑够3次确认
        send_event({'event': 'start', 'task_id': 'probe-3', 'target_label': 'banana'})
        same = stamp_msg()
        for _ in range(3):
            send_frame(['banana'], stamp=same, tag='probe-3-duplicate-stamp')
            spin(0.12)
        send_frame(['banana'], stamp=stamp_msg(1.0), tag='probe-3-stale-stamp')
        spin(0.12)
        send_frame(['banana'], stamp=stamp_msg(-1.0), tag='probe-3-future-stamp')
        spin(0.12)
        send_frame(['banana'], scores=[0.3], tag='probe-3-low-score')
        spin(0.5)

        # 5) 正确目标连续新帧：同任务只成功一次，顺序为找到→物品→位置未知
        send_event({'event': 'start', 'task_id': 'probe-4', 'target_label': 'cup'})
        spin(0.2)
        for _ in range(3):
            send_frame(['cup'], tag='probe-4-correct')
            spin(0.12)
        spin(8.0)
        send_frame([], detected=False, tag='probe-4-disappeared-after-found')
        send_event({'event': 'search_finished', 'task_id': 'probe-4',
                    'reason': 'exhausted'})
        spin(0.2)

        # 6) 单次detected=false 不自动播未找到；随后显式 search_finished 才播
        send_event({'event': 'start', 'task_id': 'probe-5', 'target_label': 'book'})
        spin(0.2)
        send_frame(['book'], tag='probe-5-frame-1')
        spin(0.12)
        send_frame(['book'], tag='probe-5-frame-2')
        spin(0.12)
        send_frame([], detected=False, tag='probe-5-no-detection')
        spin(0.5)
        finish_sent_at_not_found = not_found_count(logpath, 'probe-5')
        send_event({'event': 'search_finished', 'task_id': 'probe-5',
                    'reason': 'exhausted'})
        spin(4.0)

        # 7) 重复 search_finished 不重播
        send_event({'event': 'start', 'task_id': 'probe-6', 'target_label': 'orange'})
        spin(4.2)
        send_event({'event': 'search_finished', 'task_id': 'probe-6',
                    'reason': 'timeout'})
        send_event({'event': 'search_finished', 'task_id': 'probe-6',
                    'reason': 'exhausted'})
        spin(4.0)

        # 8) 取消期间正在播开始提示：旧播放退出，再播取消
        send_event({'event': 'start', 'task_id': 'probe-7', 'target_label': 'apple'})
        spin(0.6)
        send_event({'event': 'cancel', 'task_id': 'probe-7'})
        spin(3.0)

        # 9) 成功后再取消：停止结果句但保留已找到事实
        send_event({'event': 'start', 'task_id': 'probe-8', 'target_label': 'mouse'})
        spin(0.2)
        for _ in range(3):
            send_frame(['mouse'], tag='probe-8-correct')
            spin(0.12)
        spin(2.5)
        send_event({'event': 'cancel', 'task_id': 'probe-8'})
        spin(3.0)

        # 10) 新任务B替代A：A的排队音频与迟到事件不作用于B
        send_event({'event': 'start', 'task_id': 'probe-9', 'target_label': 'teacup'})
        spin(0.4)
        send_event({'event': 'start', 'task_id': 'probe-10', 'target_label': 'keyboard'})
        spin(0.8)
        send_event({'event': 'search_finished', 'task_id': 'probe-9',
                    'reason': 'exhausted'})
        send_frame(['teacup'], tag='probe-10-delayed-a-frame')
        spin(1.2)
        send_event({'event': 'cancel', 'task_id': 'probe-10'})
        spin(2.6)

        # 11) 非法事件与非法目标被拒绝
        for bad in ({'event': 'explode', 'task_id': 'probe-11'},
                    {'event': 'start', 'task_id': 'probe-11',
                     'target_label': 'person'},
                    {'event': 'start', 'task_id': 'x' * 65,
                     'target_label': 'banana'},
                    {'event': 'start', 'task_id': 'probe-11',
                     'target_label': '../../../etc/passwd'}):
            send_event(bad)
            spin(0.15)
        spin(0.4)

        send_event({'event': 'search_finished', 'task_id': 'probe-11',
                    'reason': 'exhausted'})
        spin(0.3)
    except KeyboardInterrupt:
        interrupted = True
        error = 'KeyboardInterrupt: 用户中断，本次不计通过'
    except (Exception, SystemExit) as exc:
        error = '%s: %s' % (type(exc).__name__, exc)
    finally:
        # 先取缓存计数，再停子进程；两步都不允许抛异常打断后续清理。
        cmd_vel_publishers = counter.final()
        stopped, stop_how = stop_child(proc)
        try:
            node.destroy_node()
        except Exception as exc:
            error = error or 'destroy_node 失败: %s' % exc
        try:
            if rclpy.ok():
                rclpy.shutdown()
        except Exception:
            pass

    text = logpath.read_text(errors='replace') if logpath.exists() else ''
    checks = evaluate_log(text, cmd_vel_publishers, finish_sent_at_not_found)
    child_exited = True if proc is None else proc.poll() is not None
    if not stopped:
        error = (error + '; ' if error else '') + '子进程未能停止(%s)' % stop_how
    summary = build_summary(checks, error=error, interrupted=interrupted,
                            child_exited=child_exited,
                            cmd_vel_publishers=cmd_vel_publishers)
    summary['child_stop'] = stop_how
    if not write_outputs(args.output, injected, summary):
        print('WARN: 证据文件未完整落盘，以下为完整汇总（请手工保存）', file=sys.stderr)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print('原始日志：%s' % logpath)
    return 0 if summary['pass'] else 1


def evaluate_log(text, cmd_vel_publishers, finish_sent_at_not_found):
    """解析产品实际日志；与ROS分离，便于回归验收判据本身。"""
    def plays(task, label=''):
        pattern = r'\[PLAY\] task=%s epoch=\d+ label=%s [^\n]*\bwav=(\S+)' % (
            re.escape(task), re.escape(label) if label else r'\w+')
        return re.findall(pattern, text)

    def queue_count(task, label):
        return len(re.findall(r'\[QUEUE\] task=%s epoch=\d+ label=%s ' % (
            re.escape(task), re.escape(label)), text))

    def spoken(task, label):
        return len(re.findall(r'\[SPOKEN\] task=%s epoch=\d+ label=%s ' % (
            re.escape(task), re.escape(label)), text))

    def cancelled(task):
        return len(re.findall(r'\[CANCELLED_AUDIO\] task=%s ' % re.escape(task), text))

    start_names = ['status/target_found.wav', 'cup.wav', 'status/position_unknown.wav']
    return {
        'start_queued_once': queue_count('probe-1', 'start') == 1,
        'start_played_in_full': spoken('probe-1', 'start') == 1
                                and cancelled('probe-1') == 0,
        'duplicate_start_ignored': 'TASK_SKIP duplicate_start task=probe-1' in text,
        'wrong_label_no_result': queue_count('probe-2', 'result') == 0,
        'duplicate_stamp_no_result': queue_count('probe-3', 'result') == 0,
        'correct_result_order': plays('probe-4', 'result') == start_names,
        'correct_result_spoken_once': spoken('probe-4', 'result') == 1,
        'false_frame_no_auto_not_found': finish_sent_at_not_found == 0,
        'explicit_finish_plays_not_found': spoken('probe-5', 'not_found') == 1,
        'duplicate_finish_no_replay': queue_count('probe-6', 'not_found') == 1
                                    and spoken('probe-6', 'not_found') == 1,
        'found_never_reports_not_found': queue_count('probe-4', 'not_found') == 0
                                        and 'TASK_SKIP search_finished_after_found task=probe-4' in text,
        'cancel_interrupts_start': cancelled('probe-7') >= 1 and spoken('probe-7', 'cancel') == 1,
        'cancel_after_found_keeps_result': spoken('probe-8', 'cancel') == 1
                                          and cancelled('probe-8') >= 1,
        'found_fact_kept_after_cancel': 'TASK_RESULT_AUDIO_CANCELLED task=probe-8' in text,
        'new_task_revokes_previous': '[REVOKE] task=probe-9' in text,
        'late_event_ignored': queue_count('probe-9', 'not_found') == 0
                              and 'TASK_SKIP search_finished_other_task task=probe-9' in text,
        'invalid_events_rejected': text.count('[TASK_REJECT]') >= 4,
        'no_cmd_vel_publisher': cmd_vel_publishers == 0,
        'no_audio_missing': '[AUDIO_MISSING]' not in text,
        'no_play_failed': '[PLAY_FAILED]' not in text,
    }


def not_found_count(logpath, task):
    """在注入 search_finished 之前检查是否已经自动播了未找到。"""
    if not logpath.exists():
        return 0
    text = logpath.read_text(errors='replace')
    return len(re.findall(r'\[QUEUE\] task=%s .*label=not_found' % re.escape(task), text))


if __name__ == '__main__':
    raise SystemExit(main())
