"""串行播放队列：有界、单工作线程、可抢占、可离线用假播放器测试。

要点（对应执行单5.4）
  * 任务状态提示（开始/未找到/取消）按 task_id+epoch 校验，不依赖图像持续出现，
    因此不会被0.5秒新鲜度截断；
  * 找到结果组合由更高优先级抢占正在播的开始提示，且开播后允许播完整句话；
  * 取消/新任务通过 revoke 让 epoch 失效，正在播的 aplay 在50ms内被终止，
    终止确认完成后才轮到下一条（取消提示），不会残留尾音；
  * 结果组合入队超过 stale_delay 仍未开播则丢弃候选并回调重新确认；
  * 只用参数列表调用 aplay，不使用 shell；所有路径都来自 audio_dir + 白名单文件名。
"""
import os
import subprocess
import threading
import time
import wave


class PlaybackAborted(Exception):
    """播放被主动停止（取消/抢占/节点退出），不是失败。"""


class Job:
    __slots__ = ('wavs', 'priority', 'task_id', 'epoch', 'label', 'created_at',
                 'demo_location', 'seq')

    def __init__(self, wavs, priority, task_id, epoch, label, created_at,
                 demo_location=False):
        self.wavs = list(wavs)
        self.priority = int(priority)
        self.task_id = task_id
        self.epoch = int(epoch)
        self.label = label
        self.created_at = created_at
        self.demo_location = bool(demo_location)
        self.seq = -1


def describe(job):
    return 'task=%s epoch=%d label=%s prio=%d wavs=%s' % (
        job.task_id, job.epoch, job.label, job.priority, ','.join(job.wavs))


class PlaybackQueue:
    """单线程串行播放；validator/回调由调用方注入，便于脱离ROS测试。"""

    def __init__(self, player, audio_dir, log=None, warn=None, maxsize=8,
                 stale_delay=0.5, gap=0.0, clock=time.monotonic):
        self.player = player
        self.audio_dir = audio_dir
        self.log = log or (lambda message: None)
        self.warn = warn or (lambda message: None)
        self.maxsize = int(maxsize)
        self.stale_delay = float(stale_delay)
        self.gap = float(gap)
        self.clock = clock
        self.validator = None      # callable(job) -> bool
        self.on_start = None       # callable(job) -> None
        self.on_played = None      # callable(job) -> None
        self.on_stale = None       # callable(job) -> None
        self._cv = threading.Condition(threading.RLock())
        self._pending = []
        self._seq = 0
        self._closed = False
        self._thread = None

    # ---------- 生命周期 ----------

    def start(self):
        self._thread = threading.Thread(target=self._run, name='audio-player',
                                        daemon=True)
        self._thread.start()

    def close(self, timeout=3.0):
        with self._cv:
            self._closed = True
            self._pending.clear()
            self._cv.notify_all()
        if self._thread:
            self._thread.join(timeout=timeout)

    # ---------- 入队/撤销 ----------

    def put(self, job):
        with self._cv:
            if self._closed:
                return False
            if len(self._pending) >= self.maxsize:
                victim = min(self._pending, key=lambda j: (j.priority, j.seq))
                if job.priority > victim.priority:
                    self._pending.remove(victim)
                    self.warn('[DROP] queue full, evicted %s' % describe(victim))
                else:
                    self.warn('[DROP] queue full, rejected %s' % describe(job))
                    return False
            job.seq = self._seq
            self._seq += 1
            self._pending.append(job)
            self.log('[QUEUE] %s' % describe(job))
            self._cv.notify_all()
            return True

    def revoke(self, task_id):
        """丢弃该任务所有排队作业；正在播的作业由 epoch 失效在播放器内终止。"""
        with self._cv:
            before = len(self._pending)
            self._pending = [j for j in self._pending if j.task_id != task_id]
            dropped = before - len(self._pending)
            self._cv.notify_all()
        return dropped

    # ---------- 内部 ----------

    def _valid(self, job):
        return True if self.validator is None else bool(self.validator(job))

    def _higher_priority_pending(self, priority):
        with self._cv:
            return any(j.priority > priority and self._valid(j) for j in self._pending)

    def _stop_requested(self, job):
        if self._closed:
            return True
        if not self._valid(job):
            return True
        return self._higher_priority_pending(job.priority)

    def _take(self):
        # 调用方已持有锁
        valid = [j for j in self._pending if self._valid(j)]
        for job in [j for j in self._pending if j not in valid]:
            self.warn('[DROP] stale queued %s' % describe(job))
            self._pending.remove(job)
        if not valid:
            return None
        job = max(valid, key=lambda j: (j.priority, -j.seq))
        self._pending.remove(job)
        return job

    def _run(self):
        while True:
            with self._cv:
                while not self._closed and not self._pending:
                    self._cv.wait(0.1)
                if self._closed:
                    return
                job = self._take()
            if job is not None:
                self._play_job(job)

    def _play_job(self, job):
        now = self.clock()
        if job.label == 'result' and now - job.created_at > self.stale_delay:
            self.log('[DROP] late result candidate %s late=%.3fs'
                     % (describe(job), now - job.created_at))
            if self.on_stale:
                self.on_stale(job)
            return
        if self.on_start:
            self.on_start(job)
        for name in job.wavs:
            if self._stop_requested(job):
                self.log('[CANCELLED_AUDIO] %s at=%s' % (describe(job), name))
                return
            path = os.path.join(self.audio_dir, name)
            self.log('[PLAY] %s wav=%s' % (describe(job), name))
            try:
                self.player(path, lambda: self._stop_requested(job))
            except PlaybackAborted:
                self.log('[CANCELLED_AUDIO] %s at=%s' % (describe(job), name))
                return
            except Exception as exc:  # 设备不存在/文件缺失/非零退出
                self.warn('[PLAY_FAILED] %s wav=%s err=%s' % (describe(job), name, exc))
                return
            if self.gap and not self._sleep(job):
                self.log('[CANCELLED_AUDIO] %s at=g%.2fs' % (describe(job), self.gap))
                return
        self.log('[SPOKEN] %s (aplay exit=0 per file; audibility unverified)'
                 % describe(job))
        if self.on_played:
            self.on_played(job)

    def _sleep(self, job):
        end = self.clock() + self.gap
        while self.clock() < end:
            if self._stop_requested(job):
                return False
            time.sleep(0.02)
        return True


def aplay_player(device='', timeout=15.0):
    """返回真正调用 aplay 的播放函数；参数列表调用，不用 shell。"""
    def play(path, should_stop):
        with wave.open(path) as handle:
            if handle.getnframes() <= 0:
                raise ValueError('empty WAV')
        command = ['aplay', '-q']
        if device:
            command += ['-D', device]
        command.append(path)
        with subprocess.Popen(command, stderr=subprocess.PIPE) as proc:
            deadline = time.monotonic() + timeout
            while proc.poll() is None:
                if should_stop() or time.monotonic() > deadline:
                    proc.terminate()
                    try:
                        proc.wait(timeout=1)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait()
                    if time.monotonic() > deadline:
                        raise RuntimeError('aplay timeout')
                    raise PlaybackAborted('stopped')
                time.sleep(0.05)
            err = proc.communicate()[1].decode(errors='replace')
        if proc.returncode != 0:
            raise RuntimeError(err or 'aplay exit=%s' % proc.returncode)
    return play


def silence_player(delay=0.0):
    """离线测试/无声调试用播放器：不调用声卡，只消耗时间。"""
    def play(path, should_stop):
        end = time.monotonic() + delay
        while time.monotonic() < end:
            if should_stop():
                raise PlaybackAborted('stopped')
            time.sleep(0.01)
    return play
