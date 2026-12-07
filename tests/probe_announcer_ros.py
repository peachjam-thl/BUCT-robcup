#!/usr/bin/env python3
"""板端ROS集成试验，域111隔离注入JSON，不连接检测相机、不发运动。

会调用实际aplay（设备由参数指定），结果不等于现场听清中文的物理验收。
"""
import argparse,json,os,pathlib,signal,subprocess,time


def main():
    p=argparse.ArgumentParser()
    p.add_argument('--device',required=True)
    p.add_argument('--output',type=pathlib.Path,required=True)
    a=p.parse_args();os.environ['ROS_DOMAIN_ID']='111'
    import rclpy
    from std_msgs.msg import String
    a.output.mkdir(parents=True,exist_ok=True)
    logpath=a.output/'announcer-expiry.log'
    with logpath.open('w') as log:
        proc=subprocess.Popen(['python3',str(pathlib.Path.home()/'tools/target_announcer.py'),
                               '--device',a.device],stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
        rclpy.init();n=rclpy.create_node('announcer_fault_probe')
        pub=n.create_publisher(String,'/yolo/detection',10)
        def spin(seconds):
            end=time.monotonic()+seconds
            while time.monotonic()<end:rclpy.spin_once(n,timeout_sec=.01)
        def send(labels,stamp=None):
            s=stamp or n.get_clock().now().to_msg()
            rows=[dict(label=x,score=.9,bbox_xyxy=[1,2,30,40]) for x in labels]
            pub.publish(String(data=json.dumps(dict(stamp=dict(sec=s.sec,nanosec=s.nanosec),
                            detected=bool(rows),detections=rows))))
        try:
            end=time.monotonic()+10
            while pub.get_subscription_count()==0 and time.monotonic()<end:spin(.1)
            assert pub.get_subscription_count()>0,'announcer not ready'
            # 25秒持续出现，超过10秒冷却仍应只播一次。
            end=time.monotonic()+25
            while time.monotonic()<end:send(['banana']);spin(.08)
            send([]);spin(.3)
            # 不同目标各3帧，产生队列；突然断流，应取消播放并丢弃排队项。
            for _ in range(3):send(['apple','book','cup']);spin(.1)
            spin(1.3)
            # 同一图像stamp连续发送不能累计3次，也不能刷新过期时间。
            s=n.get_clock().now().to_msg()
            for _ in range(12):send(['bottle'],s);spin(.08)
            spin(.7)
        finally:
            os.killpg(proc.pid,signal.SIGINT)
            try:proc.wait(timeout=4)
            except subprocess.TimeoutExpired:os.killpg(proc.pid,signal.SIGTERM);proc.wait(timeout=2)
            n.destroy_node();rclpy.shutdown()
    text=logpath.read_text()
    result={'banana_spoken':text.count('[SPOKEN] yolo:banana'),
            'expiry_observed':'[EXPIRED]' in text,
            'queued_drop_observed':'[DROP] stale queued' in text,
            'playing_cancel_observed':'[CANCELLED_AUDIO]' in text,
            'duplicate_stamp_queued':'[QUEUE] yolo:bottle' in text}
    result['pass']=(result['banana_spoken']==1 and result['expiry_observed']
                    and result['queued_drop_observed'] and result['playing_cancel_observed']
                    and not result['duplicate_stamp_queued'])
    (a.output/'announcer-expiry-summary.json').write_text(json.dumps(result,indent=2))
    print(json.dumps(result,indent=2));return 0 if result['pass'] else 1


if __name__=='__main__':raise SystemExit(main())
