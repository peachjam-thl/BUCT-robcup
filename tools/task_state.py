"""任务模式状态机：纯Python，不依赖ROS，可离线测试。

职责
  * 校验 /task_event JSON（事件白名单、九类白名单、task_id长度与控制字符）；
  * 重复start/cancel/search_finished幂等，旧task_id在本进程内不复活；
  * “找到”只来自当前任务指定类别的3个不同且新鲜的图像stamp（复用
    detection_state.DetectionState 的0.5秒新鲜度与3帧确认）；
  * 确认瞬间锁存“已找到”事实，业务结论与音频播放状态分开保存；
  * 取消/新任务通过递增代次(epoch)作废旧音频，播放器据此立刻中断。

本模块只产出 action 字典，不碰音频、不碰ROS，便于离线断言：
  {'op':'revoke','task_id':...}
  {'op':'play','label':'start|result|not_found|cancel','task_id':...,
   'epoch':...,'priority':1|2|3,'wavs':[...],'created_at':...,'demo_location':bool}
"""
import json
import threading
import time

from detection_state import DetectionState

TARGET_LABELS = ('apple', 'banana', 'book', 'bottle', 'cup',
                 'keyboard', 'mouse', 'orange', 'teacup')
ITEM_AUDIO = {x: x + '.wav' for x in TARGET_LABELS}
STATUS_AUDIO = {
    'search_start': 'status/search_start.wav',
    'target_found': 'status/target_found.wav',
    'search_not_found': 'status/search_not_found.wav',
    'task_cancelled': 'status/task_cancelled.wav',
    'position_unknown': 'status/position_unknown.wav',
}
DEMO_ROOMS = ('room1', 'room2', 'room3', 'room4')
EVENTS = ('start', 'search_finished', 'cancel')
FINISH_REASONS = ('exhausted', 'timeout')
MAX_TASK_ID = 64
MAX_EVENT_BYTES = 4096

SEARCHING, FOUND, NOT_FOUND, CANCELLED = 'searching', 'found', 'not_found', 'cancelled'
PRIO_STATUS, PRIO_RESULT, PRIO_CANCEL = 1, 2, 3
REQUIRED_PHASE = {'start': SEARCHING, 'result': FOUND,
                  'not_found': NOT_FOUND, 'cancel': CANCELLED}


class TaskEventError(ValueError):
    """任务事件不可用：非法JSON、未知事件、非白名单目标、非法task_id。"""


def parse_task_event(text, max_task_id=MAX_TASK_ID):
    """严格校验并归一化任务事件；任何越界内容抛 TaskEventError。"""
    if not isinstance(text, str):
        raise TaskEventError('payload not text')
    if len(text) > MAX_EVENT_BYTES:
        raise TaskEventError('payload too long')
    try:
        payload = json.loads(text)
    except ValueError:
        raise TaskEventError('invalid json')
    if not isinstance(payload, dict):
        raise TaskEventError('payload not object')
    event = payload.get('event')
    if event not in EVENTS:
        raise TaskEventError('unknown event %r' % (event,))
    task_id = payload.get('task_id')
    if not isinstance(task_id, str):
        raise TaskEventError('task_id missing or not text')
    task_id = task_id.strip()
    if not task_id:
        raise TaskEventError('task_id empty')
    if len(task_id) > max_task_id:
        raise TaskEventError('task_id longer than %d' % max_task_id)
    if any(ord(c) < 0x21 and c != ' ' or ord(c) == 0x7f for c in task_id):
        raise TaskEventError('task_id control char')
    if event == 'start':
        target = payload.get('target_label')
        if target not in TARGET_LABELS:
            raise TaskEventError('target_label not whitelisted')
        return {'event': 'start', 'task_id': task_id, 'target_label': target}
    if event == 'search_finished':
        reason = payload.get('reason')
        if reason not in FINISH_REASONS:
            raise TaskEventError('reason must be exhausted or timeout')
        return {'event': 'search_finished', 'task_id': task_id, 'reason': reason}
    return {'event': 'cancel', 'task_id': task_id}


class TaskManager:
    """单进程内“一次一个搜索任务”的状态机；线程安全。"""

    def __init__(self, demo_room='', confirm_timeout=0.5, confirmations=3,
                 search_timeout=0.0, stale_result_delay=0.5,
                 clock=time.monotonic, log=None):
        if demo_room and demo_room not in DEMO_ROOMS:
            raise ValueError('demo_room must be empty or room1-room4')
        if search_timeout < 0:
            raise ValueError('search_timeout must be >= 0')
        self.lock = threading.RLock()
        self.demo_room = demo_room
        self.search_timeout = search_timeout
        self.stale_result_delay = stale_result_delay
        self.clock = clock
        self.log = log or (lambda message: None)
        self.confirm_timeout, self.confirmations = confirm_timeout, confirmations
        # retired 只保存 task_id 字符串，单项开销极小；进程存活期间不复活旧ID。
        self.retired = set()
        self.current = None
        self.epoch = 0
        self._reset_detection()

    def _reset_detection(self):
        self.det = DetectionState(timeout=self.confirm_timeout,
                                  confirmations=self.confirmations, cooldown=0.0)

    # ---------- 查询 ----------

    @property
    def phase(self):
        with self.lock:
            return self.current['phase'] if self.current else None

    @property
    def task_id(self):
        with self.lock:
            return self.current['task_id'] if self.current else None

    def job_valid(self, task_id, epoch, label):
        """播放作业是否仍属于当前任务且未过期（音频线程每50ms调用）。"""
        with self.lock:
            cur = self.current
            if not cur or cur['task_id'] != task_id or cur['epoch'] != epoch:
                return False
            return cur['phase'] == REQUIRED_PHASE.get(label)

    # ---------- 事件 ----------

    def on_event(self, text, now=None):
        now = self.clock() if now is None else now
        event = parse_task_event(text)
        with self.lock:
            if event['event'] == 'start':
                return self._start(event, now)
            if event['event'] == 'search_finished':
                return self._finish(event, now)
            return self._cancel(event, now)

    def search_timeout_event(self, now=None):
        """节点侧可选超时：单调时钟计时，与“遍历全场”区分。"""
        now = self.clock() if now is None else now
        with self.lock:
            cur = self.current
            if not self.search_timeout or not cur or cur['phase'] != SEARCHING:
                return []
            if now - cur['started_at'] < self.search_timeout:
                return []
            self.log('TASK_TIMEOUT task=%s window=%.3fs (搜索窗口超时，非全场遍历)'
                     % (cur['task_id'], self.search_timeout))
            return self._finish({'event': 'search_finished',
                                 'task_id': cur['task_id'], 'reason': 'timeout'}, now)

    def _start(self, event, now):
        task_id, target = event['task_id'], event['target_label']
        cur = self.current
        if cur and cur['task_id'] == task_id:
            return self._skip('duplicate_start', task_id)
        if task_id in self.retired:
            return self._skip('retired_task_id', task_id)
        actions = []
        if cur:
            actions.extend(self._revoke(cur['task_id'], 'superseded'))
            self.retired.add(cur['task_id'])
        self.epoch += 1
        self._reset_detection()
        self.current = {'task_id': task_id, 'target': target, 'phase': SEARCHING,
                        'epoch': self.epoch, 'started_at': now, 'found_at': None,
                        'found_stamp': None, 'result_started': False,
                        'finish_reason': None}
        self.log('TASK_START task=%s target=%s epoch=%d' % (task_id, target, self.epoch))
        actions.append(self._play('start', self.current, PRIO_STATUS,
                                  [STATUS_AUDIO['search_start'], ITEM_AUDIO[target]], now))
        return actions

    def _finish(self, event, now):
        task_id = event['task_id']
        cur = self.current
        if not cur or cur['task_id'] != task_id:
            return self._skip('search_finished_other_task', task_id)
        if cur['phase'] != SEARCHING:
            return self._skip('search_finished_after_%s' % cur['phase'], task_id)
        cur['phase'] = NOT_FOUND
        cur['finish_reason'] = event['reason']
        cur['finished_at'] = now
        self.retired.add(task_id)
        self.log('TASK_FINISHED task=%s reason=%s' % (task_id, event['reason']))
        return [self._play('not_found', cur, PRIO_STATUS,
                           [STATUS_AUDIO['search_not_found']], now)]

    def _cancel(self, event, now):
        task_id = event['task_id']
        cur = self.current
        if not cur or cur['task_id'] != task_id:
            return self._skip('cancel_other_task', task_id)
        if cur['phase'] == CANCELLED:
            return self._skip('duplicate_cancel', task_id)
        if cur['phase'] == NOT_FOUND:
            # 搜索已结束：不播“任务已取消”（避免与“未找到”矛盾），只清掉残留音频。
            self.retired.add(task_id)
            return self._revoke(task_id, 'cancel_after_not_found')
        actions = self._revoke(task_id, 'cancel')
        if cur['phase'] == FOUND:
            cur['result_audio_cancelled'] = True
            self.log('TASK_RESULT_AUDIO_CANCELLED task=%s (已找到事实保留)' % task_id)
        cur['phase'] = CANCELLED
        cur['cancelled_at'] = now
        self.retired.add(task_id)
        self.log('TASK_CANCEL task=%s' % task_id)
        actions.append(self._play('cancel', cur, PRIO_CANCEL,
                                  [STATUS_AUDIO['task_cancelled']], now))
        return actions

    def _revoke(self, task_id, why):
        self.epoch += 1
        cur = self.current
        if cur and cur['task_id'] == task_id:
            cur['epoch'] = self.epoch
        self.log('TASK_REVOKE task=%s why=%s epoch=%d' % (task_id, why, self.epoch))
        return [{'op': 'revoke', 'task_id': task_id}]

    def _skip(self, why, task_id):
        self.log('TASK_SKIP %s task=%s' % (why, task_id))
        return []

    def _play(self, label, task, priority, wavs, now, demo=False):
        return {'op': 'play', 'label': label, 'task_id': task['task_id'],
                'epoch': task['epoch'], 'priority': priority, 'wavs': list(wavs),
                'created_at': now, 'demo_location': bool(demo)}

    # ---------- 检测 ----------

    def observe(self, labels, stamp, now=None):
        """喂入一帧已校验的检测结果；仅在 searching 阶段为指定类别计数。"""
        now = self.clock() if now is None else now
        with self.lock:
            cur = self.current
            if not cur or cur['phase'] != SEARCHING:
                return []
            ready = self.det.observe('yolo', [x for x in labels if x == cur['target']],
                                     stamp, now)
            if not ready:
                return []
            cur['phase'] = FOUND
            cur['found_at'] = now
            cur['found_stamp'] = stamp
            cur['result_started'] = False
            wavs = [STATUS_AUDIO['target_found'], ITEM_AUDIO[cur['target']]]
            if self.demo_room:
                wavs.append(self.demo_room + '.wav')
                self.log('TASK_FOUND task=%s target=%s stamp=%d demo_location=true'
                         % (cur['task_id'], cur['target'], stamp))
            else:
                wavs.append(STATUS_AUDIO['position_unknown'])
                self.log('TASK_FOUND task=%s target=%s stamp=%d position=unknown'
                         % (cur['task_id'], cur['target'], stamp))
            return [self._play('result', cur, PRIO_RESULT, wavs, now,
                               demo=bool(self.demo_room))]

    def no_target(self, now=None):
        """detected=false / 非法帧 / 断流：只清候选，绝不自动播“未找到”。"""
        with self.lock:
            cur = self.current
            if cur and cur['phase'] == SEARCHING:
                self.det.clear('yolo')
            return []

    # ---------- 播放回调 ----------

    def mark_result_started(self, task_id, epoch):
        with self.lock:
            cur = self.current
            if cur and cur['task_id'] == task_id and cur['epoch'] == epoch:
                cur['result_started'] = True

    def discard_result(self, task_id, epoch, now=None):
        """结果组合入队超过0.5秒仍未开播：丢弃候选，回到 searching 重新确认。"""
        now = self.clock() if now is None else now
        with self.lock:
            cur = self.current
            if not cur or cur['task_id'] != task_id or cur['epoch'] != epoch:
                return False
            if cur['phase'] != FOUND or cur['result_started']:
                return False
            late = None if cur['found_at'] is None else now - cur['found_at']
            cur['phase'] = SEARCHING
            cur['found_at'] = None
            cur['found_stamp'] = None
            self._reset_detection()
            self.log('TASK_RESULT_DISCARDED task=%s late=%s (重新确认)' %
                     (task_id, 'n/a' if late is None else '%.3fs' % late))
            return True
