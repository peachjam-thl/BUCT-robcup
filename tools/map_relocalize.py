#!/usr/bin/env python3
"""只读全局重定位：用一帧 /scan 在地图上做粗搜索，找最可能的 (x, y, yaw)。

不发布运动指令；只打印候选位姿。用于"车被搬动/重启后不知道在哪"的情况，
比在 RViz 里手动拖 2D Pose Estimate 更可复核。

前提：base_footprint -> laser 的外参已知（本车 0.03163, 0.00009, yaw=0），
地图为 map_server 的 PGM/YAML 格式。

用法（车上，先 source 环境并 export ROS_DOMAIN_ID=10）：
    python3 map_relocalize.py --map ~/maps/2026-11-23/map_20261123_1617.yaml
"""
import argparse
import math
import sys
import time

import numpy as np
import rclpy
from sensor_msgs.msg import LaserScan


def read_pgm(path):
    with open(path, 'rb') as f:
        data = f.read()
    if not data.startswith(b'P5'):
        raise ValueError('不是 P5 PGM: %s' % path)
    pos, fields = 2, []
    while len(fields) < 3:
        while pos < len(data) and data[pos:pos + 1].isspace():
            pos += 1
        if data[pos:pos + 1] == b'#':
            while pos < len(data) and data[pos:pos + 1] != b'\n':
                pos += 1
            continue
        start = pos
        while pos < len(data) and not data[pos:pos + 1].isspace():
            pos += 1
        fields.append(int(data[start:pos]))
    pos += 1
    w, h, _ = fields
    return w, h, np.frombuffer(data[pos:pos + w * h], dtype=np.uint8).reshape(h, w)


def arguments(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--map', required=True, help='地图 yaml 路径')
    ap.add_argument('--radius', type=float, default=0.15, help='命中容差（米）')
    ap.add_argument('--max-range', type=float, default=10.0, help='只统计该距离内的点')
    ap.add_argument('--xy-step', type=float, default=0.25, help='候选位置间隔（米）')
    ap.add_argument('--yaw-step', type=float, default=10.0, help='候选朝向间隔（度）')
    ap.add_argument('--top', type=int, default=10)
    return ap.parse_args(argv)


def main(argv=None):
    args = arguments(argv)

    import yaml
    meta = yaml.safe_load(open(args.map))
    img = meta['image']
    if not img.startswith('/'):
        img = args.map.rsplit('/', 1)[0] + '/' + img
    res = float(meta['resolution'])
    ox, oy = float(meta['origin'][0]), float(meta['origin'][1])
    h, w = None, None
    grid = read_pgm(img)[2]        # [h, w]，第 0 行是地图最上方
    h, w = grid.shape

    occupied = grid < 60
    free = grid >= 250
    # 命中掩码：占用栅格膨胀 radius 个格子
    rc = max(1, int(round(args.radius / res)))
    hit = np.zeros_like(occupied)
    for dy in range(-rc, rc + 1):
        for dx in range(-rc, rc + 1):
            if dx * dx + dy * dy > rc * rc + 1:
                continue
            hit |= np.roll(np.roll(occupied, dy, axis=0), dx, axis=1)

    # 候选位置：已知空闲栅格，按 stride 抽稀
    stride = max(1, int(round(args.xy_step / res)))
    ys, xs = np.nonzero(free)
    keep = (ys % stride == 0) & (xs % stride == 0)
    ys, xs = ys[keep], xs[keep]
    print('地图 %dx%d res=%.3f 空闲候选 %d 个，朝向步长 %.0f°' % (w, h, res, len(xs), args.yaw_step))

    # 取一帧扫描
    rclpy.init()
    node = rclpy.create_node('map_relocalize')
    box = {}

    def on_scan(msg):
        box['m'] = msg

    node.create_subscription(LaserScan, '/scan', on_scan, 10)
    t0 = time.time()
    while 'm' not in box and time.time() - t0 < 8:
        rclpy.spin_once(node, timeout_sec=0.1)
    if 'm' not in box:
        print('没有收到 /scan')
        return 2
    scan = box['m']
    node.destroy_node()
    rclpy.shutdown()

    # 扫描点转到 base_footprint（本车外参）
    dx_b, dy_b = 0.0316310367407428, 0.0000905810809802502
    angles, ranges = [], []
    for i, r in enumerate(scan.ranges):
        if not (math.isfinite(r) and 0.1 < r < args.max_range):
            continue
        a = scan.angle_min + i * scan.angle_increment
        angles.append(a)
        ranges.append(r)
        if len(ranges) >= 360:
            break
    if len(ranges) < 30:
        print('有效扫描点太少: %d' % len(ranges))
        return 2
    a = np.asarray(angles)
    r = np.asarray(ranges)
    bx = dx_b + r * np.cos(a)
    by = dy_b + r * np.sin(a)
    print('使用扫描点 %d 个（frame=%s）' % (len(a), scan.header.frame_id))

    best = []
    # 候选栅格 -> 世界坐标（PGM 第 0 行是地图最上方，所以行要翻转）
    wx = ox + (xs + 0.5) * res
    wy = oy + ((h - 1 - ys) + 0.5) * res
    for yaw_deg in range(0, 360, int(args.yaw_step)):
        th = math.radians(yaw_deg)
        c, s = math.cos(th), math.sin(th)
        px_world = wx[:, None] + (c * bx - s * by)[None, :]
        py_world = wy[:, None] + (s * bx + c * by)[None, :]
        cx = np.floor((px_world - ox) / res).astype(np.int32)
        cy = np.floor((py_world - oy) / res).astype(np.int32)
        row = h - 1 - cy
        ok = (cx >= 0) & (cx < w) & (row >= 0) & (row < h)
        cx = np.clip(cx, 0, w - 1)
        row = np.clip(row, 0, h - 1)
        hits = hit[row, cx] & ok
        score = hits.sum(axis=1) / float(len(a))
        for i in np.argsort(score)[-3:]:
            best.append((float(score[i]), float(wx[i]), float(wy[i]), float(yaw_deg)))

    best.sort(reverse=True)
    print('--- 候选位姿（score / x / y / yaw_deg）')
    seen = []
    for score, x, y, yaw in best:
        if any(abs(x - sx) < 0.3 and abs(y - sy) < 0.3 and abs(yaw - syaw) < 15
               for _, sx, sy, syaw in seen):
            continue
        seen.append((score, x, y, yaw))
        print('  %.3f  x=%.2f  y=%.2f  yaw=%.0f' % (score, x, y, yaw))
        if len(seen) >= args.top:
            break
    return 0


if __name__ == '__main__':
    sys.exit(main())
