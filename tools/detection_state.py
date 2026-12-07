"""目标生命周期：不同图像时间戳确认、单次出现去重、单调时钟过期。"""
import math


class DetectionState:
    def __init__(self, timeout=0.5, confirmations=3, cooldown=10.0):
        self.timeout, self.confirmations, self.cooldown = timeout, confirmations, cooldown
        self.active, self.last_spoken = {}, {}
        self.generation = 0

    def clear(self, source):
        removed = [k for k in self.active if k.startswith(source + ':')]
        for key in removed: del self.active[key]
        return removed

    def expire(self, now):
        removed = [k for k,v in self.active.items() if now-v['rx'] > self.timeout]
        for key in removed: del self.active[key]
        return removed

    def observe(self, source, labels, stamp, now):
        self.expire(now)
        present = set(source + ':' + x for x in labels)
        for key in list(self.active):
            if key.startswith(source + ':') and key not in present: del self.active[key]
        ready = []
        for key in present:
            state = self.active.get(key)
            if state is None:
                self.generation += 1
                state = self.active[key] = dict(rx=now, stamp=None, count=0,
                                               spoken=False, generation=self.generation)
            if state['stamp'] is not None and stamp <= state['stamp']: continue
            state.update(rx=now, stamp=stamp, count=state['count']+1)
            if (state['count'] >= self.confirmations and not state['spoken']
                    and now-self.last_spoken.get(key, -math.inf) >= self.cooldown):
                state['spoken'] = True
                ready.append((key, state['generation']))
        return ready

    def valid(self, key, generation, now):
        state = self.active.get(key)
        return bool(state and state['generation'] == generation
                    and now-state['rx'] <= self.timeout)

    def played(self, key, now): self.last_spoken[key] = now


def json_stamp(payload, ros_now, max_age=0.5):
    sec, ns = payload['stamp']['sec'], payload['stamp']['nanosec']
    if type(sec) is not int or type(ns) is not int or sec < 0 or not 0 <= ns < 10**9:
        raise ValueError('invalid stamp')
    value = sec * 10**9 + ns
    age = ros_now - value/1e9
    if not math.isfinite(age) or age < -0.1 or age > max_age:
        raise ValueError('stale/future stamp')
    return value
