#!/usr/bin/env python3
"""DoorGlance single-doorbell HTTPS relay. No general proxy or browser sessions."""
import asyncio, contextlib, hashlib, hmac, ipaddress, json, logging, os, re, ssl, time
from pathlib import Path
from urllib.parse import urlsplit
from aiohttp import web, ClientSession, ClientTimeout, Fingerprint, WSMsgType, TraceConfig

LOG = logging.getLogger("doorglance")
PREFIX = "/proxy/protect/integration/v1"
PIN_RE = re.compile(r"[a-fA-F0-9]{64}")
TOKEN_RE = re.compile(r"[A-Za-z0-9_-]{43,128}")
CAMERA_RE = re.compile(r"[a-fA-F0-9]{24}")

def load_config(path):
    c = json.loads(Path(path).read_text())
    for name in ("controller", "camera_id", "api_key", "certificate_sha256", "stream_url", "remote_hostname", "app_token", "camera_ip"):
        if not isinstance(c.get(name), str) or not c[name]: raise ValueError(f"Missing {name}")
    u = urlsplit(c["controller"])
    r = urlsplit(c["stream_url"])
    if u.scheme != "https" or not u.hostname or u.path not in ("", "/") or u.username or u.password or u.query or u.fragment:
        raise ValueError("Invalid controller origin")
    ipaddress.IPv4Address(u.hostname)
    ipaddress.IPv4Address(c["camera_ip"])
    if not CAMERA_RE.fullmatch(c["camera_id"]) or not PIN_RE.fullmatch(c["certificate_sha256"]) or not TOKEN_RE.fullmatch(c["app_token"]):
        raise ValueError("Invalid camera, pin or app token")
    if r.scheme != "rtsps" or r.hostname != u.hostname or r.port != 7441 or r.username or r.password or r.query or r.fragment or not re.fullmatch(r"/[A-Za-z0-9._~-]+",r.path):
        raise ValueError("Invalid pinned stream URL")
    c["controller"] = c["controller"].rstrip("/")
    c["controller_ip"] = u.hostname
    c["stream_path"] = r.path
    return c

def ring_event(raw, camera, now=None):
    if not isinstance(raw,dict) or raw.get("type")!="add": return None
    item=raw.get("item")
    if not isinstance(item,dict) or item.get("type")!="ring" or item.get("device")!=camera: return None
    event_id=item.get("id")
    if not isinstance(event_id,str) or not 1<=len(event_id)<=128: return None
    start=item.get("start")
    if isinstance(start,(int,float)) and start>0 and abs((now or time.time()*1000)-start)>120000: return None
    return {"type":"add","item":{"type":"ring","device":camera,"id":event_id,"start":int(start) if isinstance(start,(int,float)) else 0}}

async def pinned_connection(host, port, pin):
    # The exact, administrator-verified leaf certificate is the trust anchor.
    # No application data is sent until the peer fingerprint matches.
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname=False
    ctx.verify_mode=ssl.CERT_NONE
    ctx.minimum_version=ssl.TLSVersion.TLSv1_2
    reader, writer = await asyncio.wait_for(asyncio.open_connection(host,port,ssl=ctx,server_hostname=host,ssl_handshake_timeout=6),8)
    cert = writer.get_extra_info("ssl_object").getpeercert(binary_form=True)
    if not cert or not hmac.compare_digest(hashlib.sha256(cert).digest(),bytes.fromhex(pin)):
        writer.close()
        with contextlib.suppress(Exception): await writer.wait_closed()
        raise ssl.SSLError("Protect certificate pin mismatch")
    return reader,writer

class Gateway:
    def __init__(self,c):
        self.c=c; self.session=None;self.event_task=None
        self.clients=set(); self.event_connected=False; self.video_busy=False;self.talk_busy=False
        self.seen={}; self.last_auth_log=0
        self.pin=Fingerprint(bytes.fromhex(c["certificate_sha256"]))
    def headers(self): return {"X-API-Key":self.c["api_key"],"Accept":"application/json"}
    async def api(self,method,path):
        async with self.session.request(method,self.c["controller"]+PREFIX+path,headers=self.headers(),ssl=self.pin,allow_redirects=False,timeout=ClientTimeout(total=10)) as r:
            if not 200<=r.status<300: raise RuntimeError(f"Protect HTTP {r.status}")
            data=bytearray()
            async for chunk in r.content.iter_chunked(16384):
                data.extend(chunk)
                if len(data)>262144: raise RuntimeError("Protect response too large")
            return json.loads(data)
    async def start(self,app):
        trace=TraceConfig()
        async def reject_redirect(session,context,params): raise RuntimeError("Upstream redirect refused")
        trace.on_request_redirect.append(reject_redirect)
        self.session=ClientSession(timeout=ClientTimeout(total=15),trust_env=False,trace_configs=[trace])
        self.event_task=asyncio.create_task(self.events_upstream())
    async def stop(self,app):
        if self.event_task:
            self.event_task.cancel()
            await asyncio.gather(self.event_task,return_exceptions=True)
        for ws in list(self.clients): await ws.close()
        if self.session: await self.session.close()
    async def events_upstream(self):
        delay=1
        while True:
            try:
                async with self.session.ws_connect(self.c["controller"]+PREFIX+"/subscribe/events",headers=self.headers(),ssl=self.pin,heartbeat=20,max_msg_size=262144,timeout=10) as ws:
                    self.event_connected=True;delay=1;LOG.info("Protect events connected")
                    async for msg in ws:
                        if msg.type!=WSMsgType.TEXT: continue
                        try: event=ring_event(json.loads(msg.data),self.c["camera_id"])
                        except (ValueError,TypeError,OverflowError): continue
                        if not event: continue
                        key=event["item"]["id"]
                        now=time.monotonic();self.seen={k:t for k,t in self.seen.items() if now-t<180}
                        if key in self.seen: continue
                        if len(self.seen)>=256: self.seen.pop(next(iter(self.seen)))
                        self.seen[key]=now
                        for client in list(self.clients):
                            try: await asyncio.wait_for(client.send_json(event),2)
                            except Exception: await client.close();self.clients.discard(client)
            except asyncio.CancelledError: raise
            except Exception as e: LOG.warning("Protect events disconnected (%s)",type(e).__name__)
            finally: self.event_connected=False
            await asyncio.sleep(delay);delay=min(30,delay*2)
    @web.middleware
    async def auth(self,request,handler):
        # Strictly fixed routes. Never log Authorization headers or query strings.
        if request.query_string or not hmac.compare_digest(request.headers.get("Authorization","").encode("utf-8"),("Bearer "+self.c["app_token"]).encode("ascii")):
            if time.monotonic()-self.last_auth_log>30:
                LOG.warning("Rejected unauthenticated request")
                self.last_auth_log=time.monotonic()
            raise web.HTTPUnauthorized(headers={"Cache-Control":"no-store"})
        return await handler(request)
    async def status(self,request):
        return web.json_response({"version":"1.1.0","camera_id":self.c["camera_id"],"camera_name":self.c.get("camera_name","Doorbell"),"events_connected":self.event_connected},headers={"Cache-Control":"no-store"})
    async def events(self,request):
        if len(self.clients)>=2: raise web.HTTPTooManyRequests()
        ws=web.WebSocketResponse(heartbeat=20,max_msg_size=1024)
        self.clients.add(ws)
        try:
            await ws.prepare(request)
            async for msg in ws:
                if msg.type in (WSMsgType.TEXT,WSMsgType.BINARY):
                    await ws.close(code=1008,message=b"Read only");break
        finally: self.clients.discard(ws)
        return ws
    async def video(self,request):
        if self.video_busy: raise web.HTTPTooManyRequests()
        self.video_busy=True
        server=None;proc=None;relay_tasks=set();used=False
        async def bridge(reader,writer):
            nonlocal used
            if used: writer.close();return
            used=True
            task=asyncio.current_task();relay_tasks.add(task)
            upstream=None
            async def pump(src,dst):
                while True:
                    data=await asyncio.wait_for(src.read(65536),20)
                    if not data: break
                    dst.write(data);await asyncio.wait_for(dst.drain(),10)
            async def requests(src,dst):
                # Translate only RTSP request targets; interleaved RTCP and bodies are untouched.
                local_origin=f"rtsp://127.0.0.1:{port}".encode()
                upstream_origin=f"rtsps://{self.c['controller_ip']}:7441".encode()
                while True:
                    first=await asyncio.wait_for(src.read(1),90)
                    if not first:break
                    if first==b"$":
                        hdr=await asyncio.wait_for(src.readexactly(3),10)
                        data=first+hdr+await asyncio.wait_for(src.readexactly(int.from_bytes(hdr[1:],"big")),10)
                    else:
                        head=first+await asyncio.wait_for(src.readuntil(b"\r\n\r\n"),10)
                        line,rest=head.split(b"\r\n",1)
                        # RTSP request URI (not arbitrary body/SDP data).
                        method,target,version=line.split(b" ",2)
                        if target.startswith(local_origin+b"/"):target=upstream_origin+target[len(local_origin):]
                        direct_plain=f"rtsp://{self.c['controller_ip']}:7441".encode()
                        if target.startswith(direct_plain+b"/"):target=upstream_origin+target[len(direct_plain):]
                        if target!=b"*" and not target.startswith(upstream_origin+b"/"):
                            raise RuntimeError("Unexpected RTSP request target")
                        match=re.search(br"(?im)^Content-Length:\s*(\d+)\r?$",rest)
                        length=int(match.group(1)) if match else 0
                        if length>65536:raise RuntimeError("RTSP request body too large")
                        body=await asyncio.wait_for(src.readexactly(length),10) if length else b""
                        data=b" ".join((method,target,version))+b"\r\n"+rest+body
                    dst.write(data);await asyncio.wait_for(dst.drain(),10)
            try:
                ur,upstream=await pinned_connection(self.c["controller_ip"],7441,self.c["certificate_sha256"])
                t1=asyncio.create_task(requests(reader,upstream));t2=asyncio.create_task(pump(ur,writer))
                try: await asyncio.wait([t1,t2],return_when=asyncio.FIRST_COMPLETED)
                finally:
                    t1.cancel();t2.cancel();await asyncio.gather(t1,t2,return_exceptions=True)
            except Exception as e: LOG.warning("RTSPS relay ended (%s)",type(e).__name__)
            finally:
                for w in (writer,upstream):
                    if w:
                        w.close()
                        with contextlib.suppress(Exception): await asyncio.wait_for(w.wait_closed(),2)
                relay_tasks.discard(task)
        try:
            server=await asyncio.start_server(bridge,"127.0.0.1",0)
            port=server.sockets[0].getsockname()[1]
            local=f"rtsp://127.0.0.1:{port}"+self.c["stream_path"]
            # Remux H.264 video without transcode; normalize source audio to AAC if present.
            # RTSP input is loopback-only, pinned TLS is used on the actual Protect link.
            proc=await asyncio.create_subprocess_exec("ffmpeg","-hide_banner","-nostdin","-loglevel","error",
                "-rtsp_transport","tcp","-timeout","8000000","-analyzeduration","500000","-probesize","65536",
                "-i",local,"-map","0:v:0","-map","0:a:0?","-c:v","copy","-c:a","aac","-b:a","64k",
                "-f","mpegts","-mpegts_flags","+resend_headers","-muxdelay","0","-muxpreload","0","-flush_packets","1","pipe:1",
                stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.DEVNULL)
            first=await asyncio.wait_for(proc.stdout.read(1316),15)
            if not first: raise web.HTTPBadGateway(text="Protect video relay did not produce media")
            response=web.StreamResponse(headers={"Content-Type":"video/mp2t","Cache-Control":"no-store","X-Content-Type-Options":"nosniff"})
            await response.prepare(request)
            await asyncio.wait_for(response.write(first),8)
            deadline=time.monotonic()+300
            while time.monotonic()<deadline:
                chunk=await asyncio.wait_for(proc.stdout.read(13160),12)
                if not chunk:break
                await asyncio.wait_for(response.write(chunk),8)
            return response
        except (ConnectionError,asyncio.TimeoutError):
            if not request.transport or request.transport.is_closing(): return web.Response(status=499)
            raise web.HTTPBadGateway(text="Protect video timeout")
        finally:
            if proc and proc.returncode is None:
                with contextlib.suppress(ProcessLookupError): proc.terminate()
                try: await asyncio.wait_for(proc.wait(),3)
                except asyncio.TimeoutError: proc.kill();await proc.wait()
            if server: server.close();await server.wait_closed()
            for t in list(relay_tasks): t.cancel()
            if relay_tasks: await asyncio.gather(*list(relay_tasks),return_exceptions=True)
            self.video_busy=False
    async def talkback(self,request):
        if self.talk_busy: raise web.HTTPTooManyRequests()
        self.talk_busy=True; transport=None
        try:
            j=await self.api("POST","/cameras/"+self.c["camera_id"]+"/talkback-session")
            u=urlsplit(j["url"]);codec=str(j["codec"]).lower();rate=int(j["samplingRate"]);bits=int(j.get("bitsPerSample",16))
            if u.hostname not in (self.c["camera_ip"],self.c["controller_ip"]) or u.scheme not in ("udp","rtp") or u.port is None or u.port!=int(self.c.get("talkback_port",7004)) or u.username or u.password:
                raise web.HTTPBadGateway(text="Unexpected talkback endpoint. Check the configured camera IP and port.")
            if codec not in ("aac","opus") or not 8000<=rate<=48000 or bits!=16 or (codec=="opus" and u.scheme!="rtp"):
                raise web.HTTPBadGateway(text="Unsupported talkback parameters")
            transport,_=await asyncio.get_running_loop().create_datagram_endpoint(asyncio.DatagramProtocol,remote_addr=(u.hostname,u.port))
            ws=web.WebSocketResponse(heartbeat=15,max_msg_size=8192)
            await ws.prepare(request)
            await ws.send_json({"codec":codec,"samplingRate":rate,"bitsPerSample":bits})
            deadline=time.monotonic()+300;start=time.monotonic();count=0
            async for msg in ws:
                if time.monotonic()>deadline: break
                if msg.type!=WSMsgType.BINARY or not 1<=len(msg.data)<=8192:break
                if time.monotonic()-start>=1:start=time.monotonic();count=0
                count+=1
                if count>100:break
                transport.sendto(msg.data)
            await ws.close();return ws
        except web.HTTPException:raise
        except Exception as e:
            LOG.warning("Talkback unavailable (%s)",type(e).__name__)
            raise web.HTTPBadGateway(text="Talkback unavailable")
        finally:
            if transport:transport.close()
            self.talk_busy=False
    def app(self):
        a=web.Application(middlewares=[self.auth],client_max_size=8192)
        a.on_startup.append(self.start);a.on_cleanup.append(self.stop)
        a.router.add_get("/v1/status",self.status,allow_head=False)
        a.router.add_get("/v1/events",self.events,allow_head=False)
        a.router.add_get("/v1/video",self.video,allow_head=False)
        a.router.add_get("/v1/talkback",self.talkback,allow_head=False)
        return a

if __name__=="__main__":
    logging.basicConfig(level=logging.INFO,format="%(levelname)s %(message)s")
    base = Path(os.environ.get("DOORGLANCE_DATA_DIR", os.environ.get("UNIDI_DATA_DIR", "/etc/doorglance")))
    c=load_config(base / "gateway.json")
    context=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version=ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(base / "gateway.crt", base / "gateway.key")
    web.run_app(Gateway(c).app(),host=c.get("bind_address","0.0.0.0"),port=int(c.get("listen_port",443)),ssl_context=context,access_log=None,print=None,handler_cancellation=True)
