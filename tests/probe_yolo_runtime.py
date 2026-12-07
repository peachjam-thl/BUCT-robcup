#!/usr/bin/env python3
"""板端、独立进程对照黑/白/黑输入；不启动ROS或运动。"""
import argparse,hashlib,json
import cv2
import numpy as np


def main():
    p=argparse.ArgumentParser()
    p.add_argument('--backend',choices=['legacy','sync'],required=True)
    p.add_argument('--model',required=True)
    a=p.parse_args()
    if a.backend=='sync':
        from hobot_dnn import pyeasy_dnn
        engine=pyeasy_dnn.load(a.model)[0]
        def infer(image):return engine.forward(image)[0].buffer.copy()
    else:
        import bpu_infer_lib
        engine=bpu_infer_lib.Infer(False); engine.load_model(a.model)
        def infer(image):
            engine.read_input(image,0);engine.forward(False);engine.get_output()
            return engine.get_infer_res_np_float32(0).copy()
    rows=[]
    for value in [0,255,0]:
        image=np.full((640,640,3),value,np.uint8)
        planar=cv2.cvtColor(image,cv2.COLOR_BGR2YUV_I420).ravel();area=640*640
        nv12=np.r_[planar[:area],planar[area:].reshape(2,-1).T.ravel()]
        result=infer(nv12)
        rows.append({'input_gray':value,'shape':result.shape,
                     'input_hash':hashlib.sha256(nv12.tobytes()).hexdigest()[:16],
                     'output_hash':hashlib.sha256(result.tobytes()).hexdigest()[:16]})
    print(json.dumps({'backend':a.backend,'rows':rows,
       'changes_with_input':rows[0]['output_hash']!=rows[1]['output_hash'],
       'repeats_reproducibly':rows[0]['output_hash']==rows[2]['output_hash']},indent=2))


if __name__=='__main__':main()
