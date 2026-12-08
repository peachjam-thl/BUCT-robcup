#!/usr/bin/env python3
"""只发布 /task_event（std_msgs/String，JSON）：不启动其他节点、不发运动/导航命令。

用法
    python3 publish_task_event.py start --task-id demo-001 --target banana
    python3 publish_task_event.py search_finished --task-id demo-001 --reason exhausted
    python3 publish_task_event.py cancel --task-id demo-001

沿用调用者环境的 ROS_DOMAIN_ID（显式继承，不改写）；无订阅者时等待最多5秒后失败退出。
target/topic/task_id 全部走白名单校验，不拼接shell命令。
"""
import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from task_state import (FINISH_REASONS, TARGET_LABELS, TaskEventError,  # noqa: E402
                        parse_task_event)

TOPIC_PATTERN = re.compile(r'/[A-Za-z0-9_/]+')


def validate_topic(topic):
    if not TOPIC_PATTERN.fullmatch(topic or ''):
        raise TaskEventError('topic must look like /task_event')
    return topic


def build_payload(args):
    if args.command == 'start':
        payload = {'event': 'start', 'task_id': args.task_id,
                   'target_label': args.target}
    elif args.command == 'search_finished':
        payload = {'event': 'search_finished', 'task_id': args.task_id,
                   'reason': args.reason}
    else:
        payload = {'event': 'cancel', 'task_id': args.task_id}
    text = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    parse_task_event(text)  # 与订阅端同一套白名单校验，避免两边定义漂移
    return text


def main():
    parser = argparse.ArgumentParser(description='发布任务事件，仅静态联调用')
    parser.add_argument('--topic', default='/task_event')
    parser.add_argument('--wait-timeout', type=float, default=5.0)
    sub = parser.add_subparsers(dest='command', required=True)
    start = sub.add_parser('start')
    start.add_argument('--task-id', required=True)
    start.add_argument('--target', required=True)
    finish = sub.add_parser('search_finished')
    finish.add_argument('--task-id', required=True)
    finish.add_argument('--reason', required=True, choices=list(FINISH_REASONS))
    cancel = sub.add_parser('cancel')
    cancel.add_argument('--task-id', required=True)
    args = parser.parse_args()

    if not TOPIC_PATTERN.fullmatch(args.topic or ''):
        print('FAIL: topic must look like /task_event', file=sys.stderr)
        return 2
    try:
        validate_topic(args.topic)
        text = build_payload(args)
    except TaskEventError as exc:
        print('FAIL: %s (target must be one of %s)'
              % (exc, ','.join(TARGET_LABELS)), file=sys.stderr)
        return 2

    domain = os.environ.get('ROS_DOMAIN_ID')
    print('ROS_DOMAIN_ID=%s topic=%s' %
          (domain if domain is not None else '<unset: 默认0，生产环境通常为10>',
           args.topic), file=sys.stderr)

    import rclpy
    from std_msgs.msg import String

    rclpy.init()
    node = rclpy.create_node('publish_task_event')
    try:
        publisher = node.create_publisher(String, args.topic, 10)
        deadline = time.monotonic() + max(0.0, args.wait_timeout)
        while publisher.get_subscription_count() == 0 and time.monotonic() < deadline:
            rclpy.spin_once(node, timeout_sec=0.05)
        count = publisher.get_subscription_count()
        if count == 0:
            print('FAIL: no subscriber on %s within %.1fs; 未发布'
                  % (args.topic, args.wait_timeout), file=sys.stderr)
            return 1
        message = String(data=text)
        publisher.publish(message)
        end = time.monotonic() + 0.5  # 短暂spin让消息送达
        while time.monotonic() < end:
            rclpy.spin_once(node, timeout_sec=0.05)
        print('PUBLISHED subscribers=%d %s' % (count, text))
        return 0
    finally:
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == '__main__':
    raise SystemExit(main())
