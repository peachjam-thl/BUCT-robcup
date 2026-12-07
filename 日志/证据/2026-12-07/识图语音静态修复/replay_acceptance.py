"""板端隔离回放验收；没有运动话题或底盘入口。不是物理移动目标实测。"""
import os,sys,time,json,signal,subprocess,pathlib,cv2
import rclpy
from cv_bridge import CvBridge
from sensor_msgs.msg import Image
from std_msgs.msg import String
from rclpy.qos import qos_profile_sensor_data
out=pathlib.Path('/home/wheeltec/ros_field_logs/vision_voice_20261207')
os.environ['ROS_DOMAIN_ID']='110'
processes=[]; files=[]
for filename,command in [('replay-yolo.log',['python3','/home/wheeltec/tools/yolo_bpu_detector_rgb.py']),
 ('replay-announcer.log',['python3','/home/wheeltec/tools/target_announcer.py','--device','plughw:CARD=duplexaudio,DEV=0'])]:
 f=open(out/filename,'w');files.append(f)
 processes.append(subprocess.Popen(command,stdout=f,stderr=subprocess.STDOUT,start_new_session=True))
rclpy.init(); n=rclpy.create_node('isolated_replay_test'); bridge=CvBridge()
pub=n.create_publisher(Image,'/camera/color/image_raw',qos_profile_sensor_data)
json_pub=n.create_publisher(String,'/yolo/detection',10)
records=[]; phase='setup'
def result(msg):
 d=json.loads(msg.data); records.append({'phase':phase,'data':d})
n.create_subscription(String,'/yolo/detection',result,10)
banana=cv2.imread(str(out/'replay-banana.jpg')); blank=banana.copy();blank[:]=0
def spin(seconds):
 end=time.monotonic()+seconds
 while time.monotonic()<end:rclpy.spin_once(n,timeout_sec=.02)
def stream(name,image,seconds,offset=0):
 global phase
 phase=name; end=time.monotonic()+seconds
 while time.monotonic()<end:
  msg=bridge.cv2_to_imgmsg(image,'bgr8');msg.header.frame_id='replay_camera'
  msg.header.stamp=(n.get_clock().now()+rclpy.duration.Duration(seconds=offset)).to_msg()
  pub.publish(msg);spin(.08)
try:
 end=time.monotonic()+12
 while pub.get_subscription_count()==0 and time.monotonic()<end:spin(.1)
 if pub.get_subscription_count()==0:raise RuntimeError('detector not ready')
 stream('banana_present',banana,8)
 stream('blank',blank,2)
 # Replay a stale positive JSON directly to test downstream validation as well.
 phase='stale_json'
 for _ in range(15):
  stamp=(n.get_clock().now()-rclpy.duration.Duration(seconds=2)).to_msg()
  json_pub.publish(String(data=json.dumps({'stamp':{'sec':stamp.sec,'nanosec':stamp.nanosec},
    'label':'banana','score':.9,'bbox_xyxy':[1,1,30,30]})));spin(.08)
 stream('stale_images',banana,1.5,-2)
 stream('future_images',banana,1.5,2)
 phase='silence';spin(1)
 stream('banana_return',banana,4)
 phase='camera_stopped';spin(1.2)
except Exception as exc:
 print('TEST ERROR',str(exc));raise
finally:
 for p in processes:
  os.killpg(p.pid,signal.SIGINT)
 for p in processes:
  try:p.wait(timeout=4)
  except subprocess.TimeoutExpired:os.killpg(p.pid,signal.SIGTERM);p.wait(timeout=3)
 for f in files:f.close()
 (out/'replay-json.jsonl').write_text(''.join(json.dumps(x)+'\n' for x in records))
 summary={}
 for name in sorted({x['phase'] for x in records}):
  rows=[x['data'] for x in records if x['phase']==name]
  summary[name]={'messages':len(rows),'positives':sum(x.get('detected',False) for x in rows),
   'labels':sorted({str(x.get('label')) for x in rows}),'statuses':sorted({x.get('status','injected') for x in rows})}
 summary['announcer_log']=(out/'replay-announcer.log').read_text()
 print(json.dumps(summary,ensure_ascii=False,indent=2))
 (out/'replay-summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2))
 n.destroy_node();rclpy.shutdown()
