#!/usr/bin/env python3
"""离线路径可通行性仿真（不连接机器人）。

输入：map_server 的 PGM/YAML + 规划器输出的路点 CSV（x,y 每行一个）。
做两件事：
  1. 沿路径逐点计算机身中心到最近障碍的距离（膨胀/未知区域按障碍算）；
  2. 用纯跟踪（pure pursuit）模拟一个圆盘机器人沿路径走，检查是否碰撞、能否接近终点。

机器人按外接圆半径近似（footprint 0.27 x 0.222 m -> 外接半径约 0.174 m）。
这是几何仿真，不含动力学、打滑、控制延迟和动态障碍。

用法：
    python3 path_sim.py --map map.yaml --path path.csv
"""
import argparse
import heapq
import math
import os
import sys

import numpy as np


def read_pgm(path):
    with open(path, 'rb') as f:
        data = f.read()
    if not data.startswith(b'P5'):
        raise ValueError('不是 P5 PGM')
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


def distance_field(blocked, res):
    """到最近障碍的距离（米）。多源 Dijkstra，8 邻域。"""
    h, w = blocked.shape
    INF = float('inf')
    dist = np.full((h, w), INF, dtype=np.float32)
    heap = []
    ys, xs = np.nonzero(blocked)
    for y, x in zip(ys.tolist(), xs.tolist()):
        dist[y, x] = 0.0
        heap.append((0.0, y, x))
    heapq.heapify(heap)
    steps = [(1, 0, 1.0), (-1, 0, 1.0), (0, 1, 1.0), (0, -1, 1.0),
             (1, 1, 1.4142), (1, -1, 1.4142), (-1, 1, 1.4142), (-1, -1, 1.4142)]
    while heap:
        d, y, x = heapq.heappop(heap)
        if d > dist[y, x]:
            continue
        for dy, dx, c in steps:
            ny, nx = y + dy, x + dx
            if 0 <= ny < h and 0 <= nx < w:
                nd = d + c
                if nd < dist[ny, nx]:
                    dist[ny, nx] = nd
                    heapq.heappush(heap, (nd, ny, nx))
    return dist * res


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--map', required=True)
    ap.add_argument('--path', required=True)
    ap.add_argument('--robot-radius', type=float, default=0.174,
                    help='外接圆半径，默认 0.27x0.222 的外接圆')
    ap.add_argument('--safety', type=float, default=0.05, help='额外安全余量')
    ap.add_argument('--lookahead', type=float, default=0.35)
    ap.add_argument('--step', type=float, default=0.6, help='仿真步长（米）')
    args = ap.parse_args(argv)

    # 只解析 map_server yaml 需要的三个字段，避免依赖 PyYAML
    meta = {}
    for line in open(args.map, encoding='utf-8'):
        if ':' in line:
            k, v = line.split(':', 1)
            meta[k.strip()] = v.strip()
    img = meta['image'].strip('"\'')
    if not os.path.isabs(img):
        img = os.path.join(os.path.dirname(os.path.abspath(args.map)), img)
    res = float(meta['resolution'])
    origin = meta['origin'].strip('[]')
    ox, oy = [float(v) for v in origin.split(',')[:2]]
    w, h, grid = read_pgm(img)

    # 只有已知空闲（254）算可通行；占用和未知都按障碍处理，保守
    blocked = grid != 254
    dist = distance_field(blocked, res)
    need = args.robot_radius + args.safety
    print('地图 %dx%d res=%.3f  障碍处理: 非254(占用+未知)  需求间隙 %.3f m' % (w, h, res, need))

    pts = []
    for line in open(args.path):
        if line.strip():
            x, y = [float(v) for v in line.split(',')]
            pts.append((x, y))
    if len(pts) < 2:
        print('路点太少')
        return 2
    print('路点 %d 个，路径长度 %.2f m' % (len(pts), sum(
        math.hypot(pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1])
        for i in range(len(pts) - 1))))

    def clearance(x, y):
        cx = int((x - ox) / res)
        cy = int((y - oy) / res)
        row = h - 1 - cy
        if not (0 <= cx < w and 0 <= row < h):
            return -1.0
        return float(dist[row, cx])

    clearances = [clearance(x, y) for x, y in pts]
    worst = min(clearances)
    bad = [i for i, c in enumerate(clearances) if c < need]
    print('沿路径最小间隙 %.3f m（第 %d 点，坐标 %.2f,%.2f）'
          % (worst, clearances.index(worst), pts[clearances.index(worst)][0],
             pts[clearances.index(worst)][1]))
    print('低于需求间隙的点: %d 个' % len(bad))
    for i in bad[:10]:
        print('   #%d  (%.2f, %.2f)  间隙 %.3f' % (i, pts[i][0], pts[i][1], clearances[i]))

    # 纯跟踪仿真
    x, y = pts[0]
    idx = 0
    travelled = 0.0
    collisions = 0
    min_seen = float('inf')
    steps = 0
    while idx < len(pts) - 1 and steps < 5000:
        # 找前视点
        target = pts[-1]
        for j in range(idx, len(pts)):
            if math.hypot(pts[j][0] - x, pts[j][1] - y) >= args.lookahead:
                target = pts[j]
                idx = j
                break
        dx, dy = target[0] - x, target[1] - y
        d = math.hypot(dx, dy)
        if d < 1e-6:
            break
        step = min(args.step, d)
        x += dx / d * step
        y += dy / d * step
        travelled += step
        steps += 1
        c = clearance(x, y)
        min_seen = min(min_seen, c)
        if c < args.robot_radius:
            collisions += 1
            break
    reach = math.hypot(pts[-1][0] - x, pts[-1][1] - y)
    print('--- 纯跟踪仿真')
    print('步数 %d，仿真行进 %.2f m，终点剩余 %.2f m，最小间隙 %.3f m，碰撞 %d 次'
          % (steps, travelled, reach, min_seen, collisions))
    ok = (not bad) and collisions == 0 and reach <= 0.6
    print('结论: %s' % ('几何上可通行（静态地图近似）' if ok else '存在不可通行风险，需要人工核对'))
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
