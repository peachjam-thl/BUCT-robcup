"""电脑侧：命令行与接线检查（用桩模块替代ROS，不连接小车、不调声卡）。

覆盖 --mode detect|task 的参数互斥、演示房间必须显式确认、音频目录可换、
任务事件工具的白名单校验，以及两种模式的订阅差异（detect 不订阅 /task_event，
task 模式在未部署新模块时不应该被 detect 模式拖累）。
"""
import argparse
import contextlib
import io
import json
import os
import sys
import tempfile
import types
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[1] / 'tools'
sys.path.insert(0, str(TOOLS))

VERBOSE = os.environ.get('TASK_TEST_VERBOSE') == '1'
checks = []


def check(name, condition):
    checks.append((name, bool(condition)))
    if VERBOSE:
        print('%s %s' % ('ok  ' if condition else 'FAIL', name))
    if not condition:
        print('FAIL: %s' % name)


# ---- 安装 rclpy/std_msgs 桩，使 target_announcer 可在电脑侧导入 ----
class FakeLogger:
    def __init__(self, sink):
        self.sink = sink

    def _record(self, level, message):
        self.sink.append('%s %s' % (level, message))

    def info(self, message, *args):
        self._record('INFO', message % args if args else message)

    def warning(self, message, *args):
        self._record('WARN', message % args if args else message)

    def debug(self, message, *args):
        self._record('DEBUG', message % args if args else message)


class FakeNode:
    def __init__(self, name='node'):
        self.node_name = name
        self.subscriptions = []
        self.timers = []
        self.log_sink = []

    def create_subscription(self, msg_type, topic, callback, qos):
        self.subscriptions.append(topic)
        return object()

    def create_timer(self, period, callback):
        self.timers.append(period)
        return object()

    def get_logger(self):
        return FakeLogger(self.log_sink)

    def destroy_node(self):
        return True


def install_ros_stubs():
    rclpy = types.ModuleType('rclpy')
    rclpy.ok = lambda: True
    rclpy.init = lambda *a, **k: None
    rclpy.shutdown = lambda *a, **k: None
    rclpy.spin = lambda *a, **k: None
    node_module = types.ModuleType('rclpy.node')
    node_module.Node = FakeNode
    rclpy.node = node_module
    msg_module = types.ModuleType('std_msgs.msg')

    class String:
        def __init__(self, data=''):
            self.data = data

    msg_module.String = String
    std_msgs = types.ModuleType('std_msgs')
    std_msgs.msg = msg_module
    for name, module in (('rclpy', rclpy), ('rclpy.node', node_module),
                         ('std_msgs', std_msgs), ('std_msgs.msg', msg_module)):
        sys.modules[name] = module


install_ros_stubs()
import target_announcer as announcer  # noqa: E402


def parse_and_validate(argv):
    parser = announcer.build_parser()
    return announcer.validate_args(parser, parser.parse_args(argv))


def rejects(name, argv):
    parser = announcer.build_parser()
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            announcer.validate_args(parser, parser.parse_args(argv))
    except SystemExit as exc:
        check(name, exc.code == 2)
    else:
        check(name, False)


defaults = parse_and_validate([])
check('默认模式为detect（保留v3回归）', defaults.mode == 'detect')
check('detect默认不播房间', defaults.room == '')
check('默认最低分0.55', defaults.min_score == 0.55)
check('默认队列8', defaults.queue_size == 8)
check('默认事件话题/task_event', defaults.task_topic == '/task_event')
check('默认音频目录沿用原目录',
      defaults.audio_dir == os.path.expanduser('~/wheeltec_ros2/src/tts_make_ros2/audio'))
check('默认无搜索超时', defaults.search_timeout == 0.0)
check('默认无段间间隔', defaults.gap == 0.0)

ok = parse_and_validate(['--mode', 'detect', '--room', 'room3', '--device', 'plughw:0'])
check('detect模式仍可用--room', ok.mode == 'detect' and ok.room == 'room3')
ok = parse_and_validate(['--mode', 'task', '--demo-room', 'room2', '--demo-location'])
check('演示房间需显式确认后可用', ok.mode == 'task' and ok.demo_room == 'room2'
      and ok.demo_location is True)
ok = parse_and_validate(['--mode', 'task', '--gap', '0.3', '--queue-size', '3'])
check('段间隔0.3与最小队列3可用', ok.gap == 0.3 and ok.queue_size == 3)

rejects('task模式拒绝--room（防止把房间当物品位置）',
        ['--mode', 'task', '--room', 'room1'])
rejects('detect模式拒绝演示参数',
        ['--mode', 'detect', '--demo-room', 'room1', '--demo-location'])
rejects('演示房间缺--demo-location被拒绝',
        ['--mode', 'task', '--demo-room', 'room1'])
rejects('--demo-location缺房间被拒绝', ['--mode', 'task', '--demo-location'])
rejects('段间隔0.1不在0.2-0.5被拒绝', ['--mode', 'task', '--gap', '0.1'])
rejects('段间隔0.6超范围被拒绝', ['--mode', 'task', '--gap', '0.6'])
rejects('队列小于3被拒绝', ['--mode', 'task', '--queue-size', '2'])
rejects('最低分越界被拒绝', ['--mode', 'task', '--min-score', '1.2'])
rejects('负超时被拒绝', ['--mode', 'task', '--search-timeout', '-1'])
rejects('非法话题名被拒绝', ['--mode', 'task', '--task-topic', 'task_event'])
rejects('话题名带shell字符被拒绝',
        ['--mode', 'task', '--task-topic', '/task_event;rm -rf /'])
rejects('非法模式被拒绝', ['--mode', 'demo'])

# ---- detect 模式接线：与v3一致，且不依赖新模块 ----
detect_args = parse_and_validate([])
detect_node = announcer.Announcer(detect_args)
check('detect订阅与原v3一致',
      detect_node.subscriptions == ['/qr_result', '/yolo/detection', '/yolo_result'])
check('detect不订阅任务事件', '/task_event' not in detect_node.subscriptions)
check('detect不加载task模块', 'task_state' not in sys.modules
      and 'playback_queue' not in sys.modules)
check('detect未创建任务状态机', detect_node.tasks is None and detect_node.pb is None)
detect_node.stop.set()
detect_node.destroy_node()

# ---- task 模式接线 ----
bogus_audio = os.path.join(tempfile.gettempdir(), 'no-such-audio-dir-ltsros')
task_args = parse_and_validate(['--mode', 'task', '--audio-dir', bogus_audio])
task_node = announcer.Announcer(task_args)
check('task订阅任务事件', task_args.task_topic in task_node.subscriptions)
check('task仍订阅YOLO检测', '/yolo/detection' in task_node.subscriptions)
check('task创建了状态机与播放队列',
      task_node.tasks is not None and task_node.pb is not None)
check('缺音频时告警而不崩溃',
      any('[AUDIO_MISSING]' in line for line in task_node.log_sink))
task_node.destroy_node()

# ---- 事件发布工具：白名单与载荷 ----
import publish_task_event as publisher  # noqa: E402


def payload(**kwargs):
    base = dict(command='start', task_id='demo-001', target='banana')
    base.update(kwargs)
    return json.loads(publisher.build_payload(argparse.Namespace(**base)))


check('start载荷字段正确',
      payload() == {'event': 'start', 'task_id': 'demo-001', 'target_label': 'banana'})
check('search_finished载荷正确',
      payload(command='search_finished', reason='exhausted')
      == {'event': 'search_finished', 'task_id': 'demo-001', 'reason': 'exhausted'})
check('cancel载荷正确',
      payload(command='cancel') == {'event': 'cancel', 'task_id': 'demo-001'})

for name, overrides in [('非白名单目标被拒绝', dict(target='person')),
                        ('路径式目标被拒绝', dict(target='../../etc/passwd')),
                        ('空task_id被拒绝', dict(task_id='  ')),
                        ('超长task_id被拒绝', dict(task_id='x' * 65)),
                        ('非法reason被拒绝', dict(command='search_finished',
                                                  reason='done'))]:
    merged = dict(command='start', task_id='demo-001', target='banana')
    merged.update(overrides)
    try:
        publisher.build_payload(argparse.Namespace(**merged))
    except ValueError:
        check(name, True)
    else:
        check(name, False)

check('话题校验接受/task_event', publisher.validate_topic('/task_event') == '/task_event')
for bad in ('task_event', '/task event', '/a;b'):
    try:
        publisher.validate_topic(bad)
    except ValueError:
        check('话题校验拒绝 %r' % bad, True)
    else:
        check('话题校验拒绝 %r' % bad, False)

check('发布工具不吞掉ROS_DOMAIN_ID（模块级不导入rclpy）', not hasattr(publisher, 'rclpy'))
publisher_source = Path(TOOLS / 'publish_task_event.py').read_text(encoding='utf-8')
check('发布工具不写入环境变量',
      'os.environ[' not in publisher_source
      and 'putenv' not in publisher_source
      and 'environ.update' not in publisher_source)

failures = [n for n, ok in checks if not ok]
print(('PASS: %d checks (CLI + wiring, offline stubs)' % len(checks))
      if not failures else 'FAILED: %s' % failures)
raise SystemExit(1 if failures else 0)
