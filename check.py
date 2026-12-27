#!/usr/bin/env python3
"""Local preflight: authenticate through the actual HTTPS listener, don't print credentials."""
import hashlib, hmac, http.client, json, os, ssl, subprocess, tempfile
from pathlib import Path
base=Path(os.environ.get("DOORGLANCE_DATA_DIR", os.environ.get("UNIDI_DATA_DIR", "/etc/doorglance")))
c=json.loads((base/"gateway.json").read_text())
pin=hashlib.sha256(ssl.PEM_cert_to_DER_cert((base/"gateway.crt").read_text())).digest()
ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT);ctx.check_hostname=False;ctx.verify_mode=ssl.CERT_NONE;ctx.minimum_version=ssl.TLSVersion.TLSv1_2
def connect():
    host=c["bind_address"] if c["bind_address"]!="0.0.0.0" else "127.0.0.1"
    conn=http.client.HTTPSConnection(host,int(c.get("listen_port",443)),context=ctx,timeout=20);conn.connect()
    got=hashlib.sha256(conn.sock.getpeercert(binary_form=True)).digest()
    if not hmac.compare_digest(pin,got):conn.close();raise RuntimeError("Gateway TLS pin mismatch")
    return conn
headers={"Authorization":"Bearer "+c["app_token"]}
conn=connect()
try:
    conn.request("GET","/v1/status")
    r=conn.getresponse();print("Unauthenticated HTTP:",r.status)
    if r.status!=401:raise RuntimeError("Unauthenticated access not rejected")
finally:conn.close()
conn=connect()
try:
    conn.request("GET","/v1/status",headers=headers)
    r=conn.getresponse();print("Authenticated HTTP:",r.status)
    if r.status!=200:raise RuntimeError("Gateway authentication failed")
    j=json.loads(r.read(16384))
    print("Protect events connected:",j.get("events_connected"))
    print("Camera ID verified:",j.get("camera_id")==c["camera_id"])
    if j.get("camera_id")!=c["camera_id"]:raise RuntimeError("Camera ID mismatch")
    event_ready=bool(j.get("events_connected"))
finally:conn.close()
conn=connect()
try:
    conn.request("GET","/v1/video",headers=headers)
    r=conn.getresponse();print("Video HTTP:",r.status)
    if r.status!=200:raise RuntimeError("Video relay failed; inspect journalctl -u doorglance-gateway")
    # Capture a bounded sample, then probe it locally; never print URLs or credentials.
    import time
    deadline=time.monotonic()+8
    data=bytearray()
    while len(data)<1048576 and time.monotonic()<deadline:
        chunk=r.read(188*50)
        if not chunk:break
        data.extend(chunk)
    print("Video sample bytes:",len(data))
    if len(data)<188*10 or not all(data[i]==0x47 for i in range(0,len(data)-188,188)):raise RuntimeError("No valid MPEG-TS sample")
    with tempfile.NamedTemporaryFile(suffix=".ts") as f:
        f.write(data);f.flush()
        result=subprocess.run(["ffprobe","-v","error","-select_streams","v:0","-show_entries","stream=codec_name,width,height","-of","json",f.name],capture_output=True,timeout=10)
        streams=json.loads(result.stdout or b"{}").get("streams",[])
        if not streams:raise RuntimeError("No video codec detected")
        print("Video:",streams[0].get("codec_name"),str(streams[0].get("width"))+"x"+str(streams[0].get("height")))
        if streams[0].get("codec_name")!="h264":print("NOTE: use H.264 in Protect if Android playback fails.")
finally:conn.close()
if not event_ready:raise SystemExit("PARTIAL: video passed, but Protect events are disconnected. Keep WAN forwarding disabled.")
print("PASS: Local gateway authentication, event connection and video relay. Test physical rings and talkback separately.")
