#!/usr/bin/env python3
"""调用车上现有MSC离线库。失败不保留伪WAV、不打印AppID，不修改授权。

本工具可在补充合法有效资源后重复验证任意中文；11212需更新有效授权资源。
"""
import argparse
import ctypes as c
import json
import os
from pathlib import Path
import tempfile
import wave
import yaml


def synthesize(text, output, source):
    config = yaml.safe_load((source/'config/tts_params.yaml').read_text())
    values = next(v['ros__parameters'] for v in config.values() if 'ros__parameters' in v)
    voice = values.get('voice_name','xiaoyan')
    if voice not in ('xiaoyan','xiaofeng'): raise ValueError('unsupported ordinary voice')
    resources = source/'config/bin/msc/res/tts'
    for name in ('common.jet',voice+'.jet'):
        if not (resources/name).is_file(): raise FileNotFoundError(name)
    lib = c.CDLL(str(source/'libs/arm64/libmsc.so'))
    lib.MSPLogin.argtypes = [c.c_char_p,c.c_char_p,c.c_char_p]
    lib.MSPLogin.restype = c.c_int
    lib.QTTSSessionBegin.argtypes = [c.c_char_p,c.POINTER(c.c_int)]
    lib.QTTSSessionBegin.restype = c.c_char_p
    lib.QTTSTextPut.argtypes = [c.c_char_p,c.c_char_p,c.c_uint,c.c_char_p]
    lib.QTTSTextPut.restype = c.c_int
    lib.QTTSAudioGet.argtypes = [c.c_char_p,c.POINTER(c.c_uint),c.POINTER(c.c_int),c.POINTER(c.c_int)]
    lib.QTTSAudioGet.restype = c.c_void_p
    lib.QTTSSessionEnd.argtypes = [c.c_char_p,c.c_char_p]
    lib.QTTSSessionEnd.restype = c.c_int
    lib.MSPLogout.restype = c.c_int
    def check(code, stage):
        if code: raise RuntimeError('%s code=%d%s' % (stage,code,
                     ' MSP_ERROR_AUTH_TRIAL_EXPIRED' if code==11212 else ''))
    check(lib.MSPLogin(None,None,('appid = %s, work_dir = %s' %
          (values['appid'],Path.home())).encode()),'MSPLogin')
    session = None
    tmp = None
    try:
        params = ('engine_type=local,voice_name=%s,text_encoding=UTF8,tts_res_path=fo|%s;fo|%s,'
                  'sample_rate=16000,volume=70,pitch=50,speed=50,rdn=0' %
                  (voice,resources/(voice+'.jet'),resources/'common.jet'))
        ret = c.c_int()
        session = lib.QTTSSessionBegin(params.encode(),c.byref(ret))
        check(ret.value,'QTTSSessionBegin')
        if not session: raise RuntimeError('empty session')
        raw = text.encode('utf-8')
        check(lib.QTTSTextPut(session,raw,len(raw),None),'QTTSTextPut')
        output.parent.mkdir(parents=True,exist_ok=True)
        fd,tmp = tempfile.mkstemp(prefix=output.name+'.',dir=output.parent)
        os.close(fd)
        total = 0
        with wave.open(tmp,'wb') as wav:
            wav.setnchannels(1); wav.setsampwidth(2); wav.setframerate(16000)
            for _ in range(10000):
                length,status = c.c_uint(),c.c_int()
                ptr = lib.QTTSAudioGet(session,c.byref(length),c.byref(status),c.byref(ret))
                check(ret.value,'QTTSAudioGet')
                if ptr and length.value:
                    wav.writeframesraw(c.string_at(ptr,length.value)); total+=length.value
                if status.value == 2: break
            else: raise RuntimeError('audio polling limit')
        if total == 0: raise RuntimeError('empty audio')
        os.replace(tmp,output); tmp=None
        return {'success':True,'output':str(output),'pcm_bytes':total,'seconds':total/32000}
    finally:
        if session: lib.QTTSSessionEnd(session,b'probe_end')
        lib.MSPLogout()
        if tmp: Path(tmp).unlink(missing_ok=True)


def main():
    p=argparse.ArgumentParser()
    p.add_argument('--text',required=True); p.add_argument('--output',type=Path,required=True)
    p.add_argument('--source',type=Path,default=Path.home()/'wheeltec_ros2/src/tts_make_ros2')
    a=p.parse_args()
    try: result=synthesize(a.text,a.output,a.source)
    except Exception as exc:
        print(json.dumps({'success':False,'error':str(exc)},ensure_ascii=False)); return 1
    print(json.dumps(result,ensure_ascii=False)); return 0


if __name__=='__main__': raise SystemExit(main())
