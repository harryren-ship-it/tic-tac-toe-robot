"""WinMM input. Audio is delivered in 80 ms blocks, never written to disk."""
import ctypes as c
import math
import time
from contextlib import closing

import numpy as np

RATE = 16000
BLOCK = 1280
SILENCE = 2.4
LIMIT = 25
START_WAIT = 8


class Header(c.Structure):
    _fields_=[("data",c.c_void_p),("size",c.c_uint),("used",c.c_uint),
              ("user",c.c_size_t),("flags",c.c_uint),("loops",c.c_uint),
              ("next",c.c_void_p),("reserved",c.c_size_t)]


class Format(c.Structure):
    _pack_=2
    _fields_=[("tag",c.c_ushort),("channels",c.c_ushort),("rate",c.c_uint),
              ("bps",c.c_uint),("align",c.c_ushort),("bits",c.c_ushort),("extra",c.c_ushort)]


def chunks(finish,cancel):
    lib=c.windll.winmm
    dev=c.c_void_p()
    fmt=Format(1,1,RATE,RATE*2,2,16,0)
    buffers=[c.create_string_buffer(BLOCK*2) for _ in range(6)]
    headers=[Header(c.addressof(buf),len(buf)) for buf in buffers]
    def check(code):
        if code:
            msg=c.create_unicode_buffer(256)
            lib.waveInGetErrorTextW(code,msg,len(msg))
            raise RuntimeError(f"录音设备错误 {code}  {msg.value}")
    def submit(h):
        h.used=0
        check(lib.waveInAddBuffer(dev,c.byref(h),c.sizeof(h)))
    check(lib.waveInOpen(c.byref(dev),-1,c.byref(fmt),0,0,0))
    prepared=[]
    try:
        for h in headers:
            check(lib.waveInPrepareHeader(dev,c.byref(h),c.sizeof(h)))
            prepared.append(h)
            submit(h)
        check(lib.waveInStart(dev))
        index=0
        while not cancel.is_set():
            h=headers[index]
            deadline=time.monotonic()+2
            while not h.flags & 1:
                if cancel.is_set():
                    return
                if time.monotonic()>deadline:
                    raise RuntimeError("麦克风没有返回声音数据，请检查设备或权限。")
                time.sleep(.008)
            yield buffers[index].raw[:h.used]
            if finish.is_set():
                return
            submit(h)
            index=(index+1)%len(headers)
    finally:
        lib.waveInReset(dev)
        for h in prepared:
            lib.waveInUnprepareHeader(dev,c.byref(h),c.sizeof(h))
        lib.waveInClose(dev)


def db_level(data):
    x=np.frombuffer(data,dtype="<i2").astype(np.float32)
    if not len(x):
        return -100.
    return 10*math.log10(max(1e-10,float(np.mean(x*x))/(32768**2)))


def capture(finish,cancel,progress):
    audio=bytearray()
    voiced=0.
    last_voice=0.
    with closing(chunks(finish,cancel)) as parts:
        for block in parts:
            if cancel.is_set():
                return b""
            audio.extend(block)
            elapsed=len(audio)/(2*RATE)
            db=db_level(block)
            progress(elapsed,max(0,min(100,round((db+60)*100/60))))
            if db>=-48:
                voiced+=len(block)/(2*RATE)
                last_voice=elapsed
            if finish.is_set():
                break
            if voiced>=.16 and elapsed-last_voice>=SILENCE:
                break
            if voiced<.16 and elapsed>=START_WAIT:
                raise RuntimeError("未检测到清晰人声，请检查麦克风后重试。")
            if elapsed>=LIMIT:
                raise RuntimeError("达到 25 秒录音上限，未发送。请分句再说。")
    if cancel.is_set():
        return b""
    if voiced<.16 or len(audio)<RATE*2*.24:
        raise RuntimeError("录音太短或声音太小，未发送。")
    # Keep a little padding, skip decoding seconds of trailing silence.
    return bytes(audio[:int((last_voice+.45)*2*RATE)//2*2])
