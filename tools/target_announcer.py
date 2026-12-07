#!/usr/bin/env python3
"""任务播报节点：把识别结果变成中文语音（异步队列、稳定确认、去重、过期清理）。

订阅：
    /qr_result    std_msgs/String   "qr=1,text=..." / "qr=0"
    /yolo_result  std_msgs/String   "detected=1, label=..., score=..., distance=..."

播报规则（v2，修掉 v1 的两个问题）：
    - **稳定确认**：同一目标连续出现 >= CONFIRM 次才播，避免画面抖动导致重复播报；
    - **按目标去重**：每个目标用自己的时间戳，COOLDOWN 秒内不重复；
    - **清空不等于重置计时**：收到 qr=0 / detected=0 只清零"连续出现"计数，
      保留去重时间戳，避免 1/0 闪烁时反复播报；
    - 播放用预生成的讯飞中文 wav（车上已有），不依赖在线 TTS。

用法（车上）：
    python3 ~/tools/target_announcer.py [--room room1]
"""
import argparse
import os
import queue
import re
import subprocess
import threading
import time

import rclpy
from rclpy.node import Node
from std_msgs.msg import String

AUDIO_DIR = os.path.expanduser('~/wheeltec_ros2/src/tts_make_ros2/audio')
COOLDOWN = 10.0   # 同一目标最短重复间隔（秒）
CONFIRM = 3       # 连续出现多少次才播（qr 约 2 Hz -> 约 1.5 s）

QR_TEXT_MAP = {
    'BUCT-ROBOT-TARGET-1': ['banana.wav'],
    'BUCT-TARGET-1': ['banana.wav'],
    'BUCT-ROBOT-TARGET-2': ['cup.wav'],
    'BUCT-ROBOT-TARGET-3': ['bottle.wav'],
}
ITEM_AUDIO = {name: '%s.wav' % name for name in
              ('apple', 'banana', 'book', 'bottle', 'cup', 'keyboard', 'mouse', 'orange', 'teacup')}


class Announcer(Node):
    def __init__(self, room_audio):
        super().__init__('target_announcer')
        if room_audio and not room_audio.endswith('.wav'):
            room_audio += '.wav'
        self.room_audio = room_audio
        self.q = queue.Queue()
        self.count = {}      # key -> 连续出现次数
        self.last_ann = {}   # key -> 上次播报时间
        self.spoken = set()  # 本轮出现里已经播过的目标（目标移走后清空）
        threading.Thread(target=self._run, daemon=True).start()
        self.create_subscription(String, '/qr_result', self.on_qr, 10)
        self.create_subscription(String, '/yolo_result', self.on_yolo, 10)
        self.get_logger().info('target_announcer v2 启动，房间音频=%s，确认=%d 次，冷却=%.0fs'
                               % (room_audio, CONFIRM, COOLDOWN))

    # ---------- 回调 ----------
    def on_qr(self, msg):
        text = msg.data.strip()
        m = re.search(r'qr=(\d+)(?:,text=(.*))?', text)
        if not m:
            return
        if m.group(1) != '1':
            self.reset_count('qr')
            return
        content = (m.group(2) or '').strip()
        wavs = list(QR_TEXT_MAP.get(content, []))
        if not wavs:
            return
        self.confirm('qr:' + content, wavs, 'QR 命中 %s' % content)

    def on_yolo(self, msg):
        text = msg.data.strip()
        det = re.search(r'detected\s*=\s*([01])', text)
        if det and det.group(1) != '1':
            self.reset_count('yolo')
            return
        lab = re.search(r'label\s*=\s*([A-Za-z0-9_]+)', text)
        if not lab:
            return
        label = lab.group(1)
        wav = ITEM_AUDIO.get(label)
        if wav:
            self.confirm('yolo:' + label, [wav], 'YOLO 命中 %s' % label)

    # ---------- 判定 ----------
    def reset_count(self, prefix):
        for k in list(self.count):
            if k.startswith(prefix + ':'):
                self.count[k] = 0
        # 目标离开画面：下一轮出现可以再播一次
        for k in list(self.spoken):
            if k.startswith(prefix + ':'):
                self.spoken.discard(k)

    def confirm(self, key, wavs, reason):
        n = self.count.get(key, 0) + 1
        self.count[key] = n
        if n < CONFIRM:
            return
        if key in self.spoken:
            return
        now = time.time()
        if now - self.last_ann.get(key, 0) < COOLDOWN:
            return
        self.spoken.add(key)
        self.last_ann[key] = now
        self.count[key] = 0
        self.q.put((key, wavs, reason))
        self.get_logger().info('[QUEUE] %s -> %s' % (reason, wavs))

    def _run(self):
        while True:
            key, wavs, reason = self.q.get()
            for w in wavs + ([self.room_audio] if self.room_audio else []):
                path = os.path.join(AUDIO_DIR, w)
                if not os.path.isfile(path):
                    self.get_logger().warn('缺少音频 %s' % path)
                    continue
                try:
                    subprocess.run(['aplay', '-q', path], timeout=15, check=False)
                except Exception as exc:  # noqa: BLE001
                    self.get_logger().warn('播放失败 %s: %s' % (w, exc))
            self.get_logger().info('[SPOKEN] %s' % reason)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--room', default='room1')
    args = ap.parse_args()
    rclpy.init()
    node = Announcer(args.room)
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        rclpy.shutdown()


if __name__ == '__main__':
    main()
