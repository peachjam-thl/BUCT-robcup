"""不连接小车：重复stamp、倒序、过期队列、重新出现与冷却的回归检查。"""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from detection_state import DetectionState, json_stamp

s=DetectionState()
assert s.observe('yolo',['banana'],1,0)==[]
assert s.observe('yolo',['banana'],1,.1)==[]
assert s.observe('yolo',['banana'],0,.2)==[]
assert s.active['yolo:banana']['count']==1
assert s.observe('yolo',['banana'],2,.2)==[]
ready=s.observe('yolo',['banana'],3,.4)
assert len(ready)==1
key,token=ready[0]
assert s.valid(key,token,.8)
assert s.observe('yolo',['banana'],4,.6)==[]
assert s.expire(1.11)==[key]
assert not s.valid(key,token,1.11)
for stamp,t in [(5,1.2),(6,1.3)]: assert s.observe('yolo',['banana'],stamp,t)==[]
again=s.observe('yolo',['banana'],7,1.4)
assert again and again[0][1]!=token
assert not s.valid(key,token,1.4)  # 旧队列不能复活
s.played(key,1.4)
s.clear('yolo')
for stamp,t in [(8,2),(9,2.1),(10,2.2)]: assert s.observe('yolo',['banana'],stamp,t)==[]
s.observe('yolo',[],11,2.3)
assert not s.active
assert json_stamp({'stamp':{'sec':100,'nanosec':100000000}},100.3)==100100000000
for payload,now in [({'stamp':{'sec':100,'nanosec':0}},101),
                    ({'stamp':{'sec':100,'nanosec':1000000000}},100),
                    ({'stamp':{'sec':101,'nanosec':0}},100)]:
    try: json_stamp(payload,now)
    except ValueError: pass
    else: raise AssertionError('stale/malformed/future stamp accepted')
print('PASS: duplicate, order, expiry, generation, cooldown, no-target, invalid stamps')
