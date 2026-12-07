#!/usr/bin/env python3
"""QR/YOLO JSON播报：0.5秒过期、3个不同stamp确认、有界队列。

旧YOLO文本无图像时间戳，仅接收其负例。房间默认不播，需显式配置。
"""
import argparse
import json
import math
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
from detection_state import DetectionState, json_stamp

AUDIO_DIR = os.path.expanduser('~/wheeltec_ros2/src/tts_make_ros2/audio')
ITEM_AUDIO = {x: x+'.wav' for x in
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
        self.create_subscription(String, '/qr_result', self.on_qr, 10)
        self.create_subscription(String, '/yolo/detection', self.on_json, 10)
        self.create_subscription(String, '/yolo_result', self.on_legacy, 10)
        self.create_timer(0.05, self.tick)
        self.worker = threading.Thread(target=self.run_audio, daemon=True)
        self.worker.start()
        self.get_logger().info('v3 JSON freshness=0.5s confirm=3 queue=4 room=%s' % args.room)

    def clear(self, source, reason):
        with self.lock: removed = self.state.clear(source)
        if removed: self.get_logger().info('[CLEAR] %s %s' % (reason, removed))

    def tick(self):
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

    def on_json(self, msg):
        try:
            data = json.loads(msg.data)
            stamp = json_stamp(data, self.get_clock().now().nanoseconds/1e9)
            if data.get('detected') is False or data.get('status','ok') != 'ok':
                self.clear('yolo','no_detection'); return
            rows = data.get('detections')
            if rows is None: rows = [data]
            labels = []
            for row in rows:
                score, box = float(row['score']), row['bbox_xyxy']
                if (not math.isfinite(score) or not 0 <= score <= 1 or len(box) != 4
                        or not all(math.isfinite(float(x)) for x in box)
                        or box[2] <= box[0] or box[3] <= box[1]):
                    raise ValueError('invalid detection')
                if row['label'] in ITEM_AUDIO and score >= self.args.min_score:
                    labels.append(row['label'])
            self.observe('yolo', labels, stamp)
        except (ValueError, KeyError, TypeError, OverflowError):
            self.clear('yolo','invalid_or_stale_json')

    def on_qr(self, msg):
        match = re.fullmatch(r'qr=([01])(?:,text=(.*))?',msg.data.strip())
        if not match: return
        label = match.group(2)
        self.seq += 1
        self.observe('qr', [label] if match.group(1)=='1' and label in QR_TEXT_MAP else [], self.seq)

    def on_legacy(self, msg):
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
                    path = os.path.join(AUDIO_DIR,name)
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

    def destroy_node(self):
        self.stop.set(); self.worker.join(timeout=2)
        return super().destroy_node()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--room',default='',choices=['','room1','room2','room3','room4'])
    parser.add_argument('--device',default='')
    parser.add_argument('--min-score',type=float,default=0.55)
    args = parser.parse_args()
    if not 0 <= args.min_score <= 1: parser.error('min-score must be within [0,1]')
    rclpy.init(); node = Announcer(args)
    try: rclpy.spin(node)
    except KeyboardInterrupt: pass
    finally:
        node.destroy_node()
        if rclpy.ok(): rclpy.shutdown()


if __name__ == '__main__': main()
