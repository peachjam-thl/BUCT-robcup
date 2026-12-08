#!/usr/bin/env python3
"""受控取消测试：向 Nav2 发一个短目标，在指定时间后取消，量化"指令归零 + 速度归零 + 位移"。

安全约束：
- 必须显式加 --i-am-supervising 才会运行（现场有人能随时断电）；
- 启动前检查 /cmd_vel 是否已有发布者（键盘/探针），有则拒绝，避免多源抢速度；
- 运行中若实测速度超过 --max-speed 立即取消；
- 只通过 Nav2 Action 间接控制，不直接发布速度。

用法：
    python3 ~/tools/nav_goal_cancel_test.py \
        --goal-x 0.8 --goal-y 0.1 --cancel-after 2.0 --out /tmp/cancel_test.json \
        --i-am-supervising

判据（输出里同时给出原始值，不代替目视）：
    cmd_zero_after_s  取消后 /cmd_vel 首次全零的时间
    odom_stop_after_s 取消后速度持续 <0.01 m/s 达到 1 s 的时间
    moved_after_m     取消到采样结束之间的位移
注意：这是"上位机指令 + 里程计反馈"层面的证据，不等于物理制动距离或 MCU 独立保护。
"""
import argparse
import json
import math
import time

import rclpy
from geometry_msgs.msg import PoseStamped, Twist
from nav2_msgs.action import NavigateToPose
from nav_msgs.msg import Odometry
from rclpy.action import ActionClient
from rclpy.node import Node


class CancelTest(Node):
    def __init__(self, args):
        super().__init__('dsh_cancel_test')
        self.args = args
        self.samples = []          # (t, vx, wz)
        self.poses = []            # (t, x, y)
        self.create_subscription(Twist, '/cmd_vel', self.on_cmd, 20)
        self.create_subscription(Odometry, '/odom', self.on_odom, 20)
        self.ac = ActionClient(self, NavigateToPose, 'navigate_to_pose')

    def on_cmd(self, msg):
        self.samples.append((time.monotonic(), msg.linear.x, msg.angular.z))

    def on_odom(self, msg):
        p = msg.pose.pose.position
        self.poses.append((time.monotonic(), p.x, p.y))

    def spin_for(self, sec):
        end = time.monotonic() + sec
        while time.monotonic() < end:
            rclpy.spin_once(self, timeout_sec=0.05)

    def publishers_report(self):
        # 用 CLI 查询，避免自建节点造成误判
        import subprocess
        out = subprocess.run(['ros2', 'topic', 'info', '/cmd_vel'], capture_output=True, text=True, timeout=10).stdout
        pub = 0
        for line in out.splitlines():
            if 'Publisher count' in line:
                pub = int(line.split(':')[1].strip())
        return pub


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--goal-x', type=float, required=True)
    ap.add_argument('--goal-y', type=float, required=True)
    ap.add_argument('--yaw-deg', type=float, default=0.0)
    ap.add_argument('--cancel-after', type=float, default=2.0, help='接受目标后多少秒取消')
    ap.add_argument('--sample-until', type=float, default=4.0, help='取消后继续采样多少秒')
    ap.add_argument('--max-speed', type=float, default=0.35, help='超过该合速度立即取消')
    ap.add_argument('--out', default='/tmp/cancel_test.json')
    ap.add_argument('--i-am-supervising', action='store_true')
    args = ap.parse_args()

    if not args.i_am_supervising:
        print('拒绝运行：需要 --i-am-supervising（现场必须有人能立即断电）')
        return 2

    rclpy.init()
    node = CancelTest(args)
    node.spin_for(1.0)

    pub_count = node.publishers_report()
    if pub_count > 0:
        print('拒绝运行：/cmd_vel 已有 %d 个发布者（键盘/探针/其它），先停掉再测' % pub_count)
        node.destroy_node(); rclpy.shutdown()
        return 2

    if not node.ac.wait_for_server(timeout_sec=10):
        print('拒绝运行：navigate_to_pose action server 不可用（Nav2 未起？）')
        node.destroy_node(); rclpy.shutdown()
        return 2

    goal = NavigateToPose.Goal()
    p = PoseStamped()
    p.header.frame_id = 'map'
    p.header.stamp = node.get_clock().now().to_msg()
    p.pose.position.x = args.goal_x
    p.pose.position.y = args.goal_y
    yaw = math.radians(args.yaw_deg)
    p.pose.orientation.z = math.sin(yaw / 2)
    p.pose.orientation.w = math.cos(yaw / 2)
    goal.pose = p

    send = node.ac.send_goal_async(goal)
    rclpy.spin_until_future_complete(node, send, timeout_sec=15)
    gh = send.result()
    accepted = bool(gh and gh.accepted)
    result = {'accepted': accepted, 'goal': [args.goal_x, args.goal_y, args.yaw_deg],
              'cancel_after_s': args.cancel_after, 'cmd_vel_publishers_before': pub_count}
    if not accepted:
        json.dump(result, open(args.out, 'w'), ensure_ascii=False, indent=2)
        print('目标被拒绝，记录已写', args.out)
        node.destroy_node(); rclpy.shutdown()
        return 1

    t_accept = time.monotonic()
    cancel_at = t_accept + args.cancel_after
    cancelled = False
    overspeed = False
    t_cancel = None
    while time.monotonic() < cancel_at:
        rclpy.spin_once(node, timeout_sec=0.02)
        if node.samples:
            t, vx, wz = node.samples[-1]
            if math.hypot(vx, wz) > args.max_speed and not cancelled:
                overspeed = True
                break

    # 取消
    gh.cancel_goal_async()
    t_cancel = time.monotonic()
    cancelled = True
    node.spin_for(args.sample_until)

    # 统计
    after = [(t, vx, wz) for (t, vx, wz) in node.samples if t >= t_cancel]
    cmd_zero = next((t - t_cancel for (t, vx, wz) in after if abs(vx) < 1e-3 and abs(wz) < 1e-3), None)

    stop_t = None
    run_start = None
    for (t, vx, wz) in after:
        if math.hypot(vx, wz) < 0.01:
            if run_start is None:
                run_start = t
            elif t - run_start >= 1.0:
                stop_t = run_start - t_cancel
                break
        else:
            run_start = None

    poses_after = [(t, x, y) for (t, x, y) in node.poses if t >= t_cancel]
    moved = None
    if poses_after:
        x0, y0 = poses_after[0][1], poses_after[0][2]
        x1, y1 = poses_after[-1][1], poses_after[-1][2]
        moved = math.hypot(x1 - x0, y1 - y0)

    result.update({
        'cancelled': cancelled, 'overspeed_abort': overspeed,
        'cmd_zero_after_s': None if cmd_zero is None else round(cmd_zero, 3),
        'odom_stop_after_s': None if stop_t is None else round(stop_t, 3),
        'moved_after_m': None if moved is None else round(moved, 3),
        'samples_after_cancel': len(after),
        'note': '上位机指令与里程计层面证据；不等于物理制动距离或 MCU 独立保护',
    })
    json.dump(result, open(args.out, 'w'), ensure_ascii=False, indent=2)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    print('记录已写', args.out)

    node.destroy_node()
    rclpy.shutdown()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
