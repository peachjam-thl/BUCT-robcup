#!/usr/bin/env python3
"""QR/YOLO JSON播报：0.5秒过期、3个不同stamp确认、有界队列。

--mode detect（默认）：播报v3行为保持不变，订阅YOLO JSON与QR。
--mode task：只接受 /task_event 指定的单一目标；找到后播
             “找到＋物品＋位置未知”，支持未找到与取消。
             与底盘/导航无关，不发任何运动命令。

旧YOLO文本无图像时间戳，仅接收其负例。房间默认不播，需显式配置。
task 模式的房间分支必须同时给 --demo-room 与 --demo-location，日志标 demo_location。
"""
import argparse
import os
import queue
import re
import subprocess
import threading
import time
import wave

import rclpy
from rclpy.node import Node
from std_msgs.msg import String

from detection_state import DetectionState
from yolo_frame import FrameError, parse_yolo_frame

AUDIO_DIR = os.path.expanduser('~/wheeltec_ros2/src/tts_make_ros2/audio')
ITEM_AUDIO = {x: x + '.wav' for x in
              ('apple','banana','book','bottle','cup','keyboard','mouse','orange','teacup')}
QR_TEXT_MAP = {'BUCT-ROBOT-TARGET-1': ['banana.wav'], 'BUCT-TARGET-1': ['banana.wav'],
               'BUCT-ROBOT-TARGET-2': ['cup.wav'], 'BUCT-ROBOT-TARGET-3': ['bottle.wav']}


class Announcer(Node):
    def __init__(self, args):
        super().__init__('target_announcer')
        self.args, self.state = args, DetectionState()
        self.lock = threading.RLock()
        self.q, self.stop = queue.Queue(maxsize=4), threading.Event()
        self.seq = 0
        self.item_audio = ITEM_AUDIO
        self.tasks = self.pb = None
        if args.mode == 'task':
            # task 依赖延迟导入：detect 模式即使没部署新模块也照常工作。
            from task_state import ITEM_AUDIO as TASK_ITEM_AUDIO, TaskManager
            from playback_queue import PlaybackQueue, aplay_player
            if set(TASK_ITEM_AUDIO) != set(ITEM_AUDIO):
                raise RuntimeError('九类白名单在 target_announcer 与 task_state 之间不一致')
            self.item_audio = TASK_ITEM_AUDIO
            self.tasks = TaskManager(
                demo_room=args.demo_room if args.demo_location else '',
                search_timeout=args.search_timeout, log=self.task_log)
            self.pb = PlaybackQueue(aplay_player(args.device), args.audio_dir,
                                    log=self.get_logger().info,
                                    warn=self.get_logger().warning,
                                    maxsize=args.queue_size, gap=args.gap)
            self.pb.validator = lambda job: self.tasks.job_valid(
                job.task_id, job.epoch, job.label)
            self.pb.on_start = self.on_job_start
            self.pb.on_stale = self.on_job_stale
            self.check_status_audio()
            self.pb.start()
        self.create_subscription(String, '/qr_result', self.on_qr, 10)
        self.create_subscription(String, '/yolo/detection', self.on_json, 10)
        self.create_subscription(String, '/yolo_result', self.on_legacy, 10)
        if args.mode == 'task':
            self.create_subscription(String, args.task_topic, self.on_task_event, 10)
        self.create_timer(0.05, self.tick)
        if args.mode == 'detect':
            self.worker = threading.Thread(target=self.run_audio, daemon=True)
            self.worker.start()
            self.get_logger().info('v3 JSON freshness=0.5s confirm=3 queue=4 room=%s'
                                   % args.room)
        else:
            self.get_logger().info(
                'task mode topic=%s queue=%d gap=%.1f demo_location=%s search_timeout=%.1f'
                % (args.task_topic, args.queue_size, args.gap,
                   'true' if args.demo_location else 'false', args.search_timeout))

    # ---------- detect 模式（v3，行为不变） ----------

    def clear(self, source, reason):
        with self.lock: removed = self.state.clear(source)
        if removed: self.get_logger().info('[CLEAR] %s %s' % (reason, removed))

    def tick(self):
        if self.args.mode == 'task':
            self.apply(self.tasks.search_timeout_event(time.monotonic()))
            return
        with self.lock: removed = self.state.expire(time.monotonic())
        if removed: self.get_logger().info('[EXPIRED] 清空 %s' % removed)

    def observe(self, source, labels, stamp):
        with self.lock:
            ready = self.state.observe(source, labels, stamp, time.monotonic())
            for key, generation in ready:
                wavs = (QR_TEXT_MAP.get(key.split(':',1)[1], []) if source == 'qr'
                        else [ITEM_AUDIO[key.split(':',1)[1]]])
                try:
                    self.q.put_nowait((key, generation, wavs))
                    self.get_logger().info('[QUEUE] %s generation=%d' % (key,generation))
                except queue.Full: self.get_logger().warning('[DROP] audio queue full')

    def on_legacy(self, msg):
        if self.args.mode == 'task': return
        if re.search(r'detected\s*=\s*0',msg.data): self.clear('yolo','legacy_negative')

    def valid(self, key, generation):
        with self.lock: return self.state.valid(key,generation,time.monotonic())

    def run_audio(self):
        while not self.stop.is_set():
            try: key, generation, wavs = self.q.get(timeout=0.1)
            except queue.Empty: continue
            if not self.valid(key,generation):
                self.get_logger().info('[DROP] stale queued %s' % key); continue
            if self.args.room: wavs = wavs + [self.args.room+'.wav']
            success = True
            for name in wavs:
                if not self.valid(key,generation): success=False; break
                try:
                    path = os.path.join(self.args.audio_dir,name)
                    with wave.open(path) as w:
                        if w.getnframes() <= 0: raise ValueError('empty WAV')
                    command = ['aplay','-q']
                    if self.args.device: command += ['-D',self.args.device]
                    with subprocess.Popen(command+[path], stderr=subprocess.PIPE) as proc:
                        deadline = time.monotonic()+15
                        while proc.poll() is None:
                            if (self.stop.wait(0.05) or not self.valid(key,generation)
                                    or time.monotonic() > deadline):
                                proc.terminate()
                                try: proc.wait(timeout=1)
                                except subprocess.TimeoutExpired: proc.kill(); proc.wait()
                                success=False; break
                        err = proc.communicate()[1].decode(errors='replace')
                        if proc.returncode != 0: raise RuntimeError(err or 'aplay failed')
                except Exception as exc:
                    success=False
                    self.get_logger().warning('[PLAY_FAILED] %s %s' % (key,exc)); break
            if success:
                with self.lock: self.state.played(key,time.monotonic())
                self.get_logger().info('[SPOKEN] %s (aplay exit=0; audibility unverified)' % key)
            else: self.get_logger().info('[CANCELLED_AUDIO] %s' % key)

    # ---------- 共用输入 ----------

    def on_json(self, msg):
        task = self.args.mode == 'task'
        try:
            labels, stamp = parse_yolo_frame(
                msg.data, self.get_clock().now().nanoseconds/1e9,
                self.args.min_score, self.item_audio)
        except (FrameError, OverflowError) as exc:
            if task:
                self.get_logger().debug('[FRAME_REJECT] %s' % exc)
                self.apply(self.tasks.no_target(time.monotonic()))
            else:
                self.clear('yolo','invalid_or_stale_json')
            return
        if labels is None:
            if task: self.apply(self.tasks.no_target(time.monotonic()))
            else: self.clear('yolo','no_detection')
            return
        if task: self.apply(self.tasks.observe(labels, stamp, time.monotonic()))
        else: self.observe('yolo', labels, stamp)

    def on_qr(self, msg):
        if self.args.mode == 'task': return  # QR无图像stamp，不参与task确认
        match = re.fullmatch(r'qr=([01])(?:,text=(.*))?',msg.data.strip())
        if not match: return
        label = match.group(2)
        self.seq += 1
        self.observe('qr', [label] if match.group(1)=='1' and label in QR_TEXT_MAP else [], self.seq)

    # ---------- task 模式 ----------

    def task_log(self, message):
        self.get_logger().info(message)

    def check_status_audio(self):
        missing = []
        for name in self.status_audio_names():
            path = os.path.join(self.args.audio_dir, name)
            try:
                with wave.open(path) as handle:
                    if handle.getnframes() <= 0: missing.append(name + '(empty)')
            except Exception: missing.append(name)
        if missing:
            self.get_logger().warning('[AUDIO_MISSING] %s' % ','.join(sorted(set(missing))))

    def status_audio_names(self):
        from task_state import ITEM_AUDIO as TASK_ITEM_AUDIO, STATUS_AUDIO
        names = list(STATUS_AUDIO.values()) + list(TASK_ITEM_AUDIO.values())
        if self.args.demo_room: names.append(self.args.demo_room + '.wav')
        return names

    def on_task_event(self, msg):
        try:
            actions = self.tasks.on_event(msg.data, time.monotonic())
        except ValueError as exc:  # TaskEventError
            self.get_logger().warning('[TASK_REJECT] %s payload=%r'
                                      % (exc, msg.data[:200]))
            return
        self.apply(actions)

    def apply(self, actions):
        from playback_queue import Job
        for act in actions or ():
            if act['op'] == 'revoke':
                dropped = self.pb.revoke(act['task_id'])
                self.get_logger().info('[REVOKE] task=%s dropped_pending=%d'
                                       % (act['task_id'], dropped))
            elif act['op'] == 'play':
                self.pb.put(Job(act['wavs'], act['priority'], act['task_id'],
                                act['epoch'], act['label'], act['created_at'],
                                act['demo_location']))
            else:
                self.get_logger().warning('[TASK_ACTION] unknown op %r' % (act['op'],))

    def on_job_start(self, job):
        if job.label == 'result':
            self.tasks.mark_result_started(job.task_id, job.epoch)
            if job.demo_location:
                self.get_logger().info('[DEMO_LOCATION] task=%s demo_location=true '
                                       '房间片段仅静态演示，不是物品位置验收' % job.task_id)

    def on_job_stale(self, job):
        self.tasks.discard_result(job.task_id, job.epoch, time.monotonic())

    def destroy_node(self):
        self.stop.set()
        if self.pb is not None: self.pb.close()
        if self.args.mode == 'detect': self.worker.join(timeout=2)
        return super().destroy_node()


def build_parser():
    parser = argparse.ArgumentParser()
    parser.add_argument('--mode',default='detect',choices=['detect','task'])
    parser.add_argument('--room',default='',choices=['','room1','room2','room3','room4'])
    parser.add_argument('--demo-room',default='',choices=['','room1','room2','room3','room4'])
    parser.add_argument('--demo-location',action='store_true')
    parser.add_argument('--device',default='')
    parser.add_argument('--audio-dir',default=AUDIO_DIR)
    parser.add_argument('--min-score',type=float,default=0.55)
    parser.add_argument('--task-topic',default='/task_event')
    parser.add_argument('--queue-size',type=int,default=8)
    parser.add_argument('--gap',type=float,default=0.0)
    parser.add_argument('--search-timeout',type=float,default=0.0)
    return parser


def validate_args(parser, args):
    """参数互斥与范围检查；错误时 parser.error 以2退出，不带病启动。"""
    if not 0 <= args.min_score <= 1: parser.error('min-score must be within [0,1]')
    if args.queue_size < 3: parser.error('queue-size must be >= 3')
    if args.gap and not 0.2 <= args.gap <= 0.5: parser.error('gap must be 0 or within [0.2,0.5]')
    if args.search_timeout < 0: parser.error('search-timeout must be >= 0')
    if not re.fullmatch(r'/[A-Za-z0-9_/]+', args.task_topic):
        parser.error('task-topic must look like /name')
    if args.mode == 'task':
        if args.room: parser.error('task 模式不接受 --room；演示房间请用 --demo-room 并加 --demo-location')
        if bool(args.demo_room) != bool(args.demo_location):
            parser.error('--demo-room 与 --demo-location 必须同时给出')
    elif args.demo_room or args.demo_location:
        parser.error('demo 参数只在 --mode task 下使用')
    return args


def main():
    parser = build_parser()
    args = validate_args(parser, parser.parse_args())
    rclpy.init(); node = Announcer(args)
    try: rclpy.spin(node)
    except KeyboardInterrupt: pass
    finally:
        node.destroy_node()
        if rclpy.ok(): rclpy.shutdown()


if __name__ == '__main__': main()
