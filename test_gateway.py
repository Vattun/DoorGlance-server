"""Loopback tests: real TLS, mock Protect event and RTSP servers, real FFmpeg remux."""
import asyncio, contextlib, hashlib, json, os, re, socket, ssl, subprocess, tempfile
from pathlib import Path
from aiohttp import web, ClientSession, Fingerprint, WSMsgType
from aiohttp.test_utils import TestServer
from gateway import Gateway, ring_event, pinned_connection

CAM="000000000000000000000001"
TOKEN="a"*43

async def main():
    with tempfile.TemporaryDirectory() as d:
        cert=Path(d)/"cert.pem";key=Path(d)/"key.pem";sdp=Path(d)/"stream.sdp"
        subprocess.run(["openssl","req","-x509","-newkey","rsa:2048","-nodes","-days","1","-subj","/CN=localhost","-keyout",str(key),"-out",str(cert)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=True)
        pin=hashlib.sha256(ssl.PEM_cert_to_DER_cert(cert.read_text())).hexdigest()
        tls=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);tls.load_cert_chain(cert,key)
        # Mock authenticated HTTPS/WSS Protect API.
        event_clients=set()
        async def events(request):
            assert request.headers.get("X-API-Key")=="mock-protect"
            ws=web.WebSocketResponse();await ws.prepare(request);event_clients.add(ws)
            try:
                async for _ in ws:pass
            finally:event_clients.discard(ws)
            return ws
        async def talk(request):
            assert request.headers.get("X-API-Key")=="mock-protect"
            return web.json_response({"url":"udp://127.0.0.1:7004","codec":"aac","samplingRate":48000,"bitsPerSample":16})
        api=web.Application()
        api.router.add_get("/proxy/protect/integration/v1/subscribe/events",events)
        api.router.add_post("/proxy/protect/integration/v1/cameras/"+CAM+"/talkback-session",talk)
        upstream=TestServer(api,scheme="https")
        await upstream.start_server(ssl=tls)
        # RTP producer and minimal RTSP-over-TLS server.
        class RTP(asyncio.DatagramProtocol):
            def __init__(self):self.writer=None
            def datagram_received(self,data,addr):
                if self.writer and not self.writer.is_closing():
                    self.writer.write(b"$\x00"+len(data).to_bytes(2,"big")+data)
        loop=asyncio.get_running_loop()
        transport,rtp=await loop.create_datagram_endpoint(RTP,local_addr=("127.0.0.1",0))
        port=transport.get_extra_info("sockname")[1]
        producer=await asyncio.create_subprocess_exec("ffmpeg","-hide_banner","-loglevel","error","-re","-f","lavfi","-i","testsrc2=size=320x240:rate=10","-c:v","libx264","-preset","ultrafast","-tune","zerolatency","-g","10","-payload_type","96","-f","rtp","-sdp_file",str(sdp),f"rtp://127.0.0.1:{port}?pkt_size=1200",stdout=asyncio.subprocess.DEVNULL,stderr=asyncio.subprocess.DEVNULL)
        for _ in range(60):
            if sdp.exists() and sdp.stat().st_size>0:break
            await asyncio.sleep(.1)
        assert sdp.exists(),"FFmpeg RTP test generator failed"
        description=sdp.read_text().replace(f"m=video {port} ","m=video 0 ").replace("\r","")
        description+="a=control:trackID=0\n"
        description=description.replace("\n","\r\n").encode()
        async def rtsp(reader,writer):
            try:
                while True:
                    message=await reader.readuntil(b"\r\n\r\n")
                    lines=message.decode(errors="replace").split("\r\n")
                    method=lines[0].split()[0]
                    seq=next(x.split(":",1)[1].strip() for x in lines if x.lower().startswith("cseq:"))
                    headers=[f"CSeq: {seq}"];body=b""
                    if method=="OPTIONS":headers+=["Public: OPTIONS, DESCRIBE, SETUP, PLAY, TEARDOWN, GET_PARAMETER"]
                    elif method=="DESCRIBE":headers+=["Content-Type: application/sdp",f"Content-Length: {len(description)}"];body=description
                    elif method=="SETUP":headers+=["Session: 123456;timeout=60","Transport: RTP/AVP/TCP;unicast;interleaved=0-1"]
                    elif method=="PLAY":headers+=["Session: 123456","Range: npt=0.000-"];rtp.writer=writer
                    elif method=="TEARDOWN":break
                    else:headers+=["Session: 123456"]
                    writer.write(("RTSP/1.0 200 OK\r\n"+"\r\n".join(headers)+"\r\n\r\n").encode()+body)
                    await writer.drain()
            except (asyncio.IncompleteReadError,ConnectionError):pass
            finally:
                if rtp.writer is writer:rtp.writer=None
                writer.close()
                with contextlib.suppress(Exception):await writer.wait_closed()
        rtsp_srv=await asyncio.start_server(rtsp,"127.0.0.1",7441,ssl=tls)
        c={"controller":str(upstream.make_url("")).rstrip("/"),"controller_ip":"127.0.0.1","camera_id":CAM,"camera_name":"Test",
           "camera_ip":"127.0.0.1","api_key":"mock-protect","certificate_sha256":pin,"app_token":TOKEN,"stream_path":"/mock-stream"}
        g=Gateway(c)
        server=TestServer(g.app(),scheme="https")
        await server.start_server(ssl=tls)
        headers={"Authorization":"Bearer "+TOKEN}
        try:
            async with ClientSession() as client:
                for _ in range(50):
                    if g.event_connected:break
                    await asyncio.sleep(.1)
                assert g.event_connected,"upstream event connection failed"
                async with client.get(server.make_url("/v1/status"),ssl=Fingerprint(bytes.fromhex(pin))) as r:assert r.status==401
                async with client.get(server.make_url("/v1/status"),ssl=Fingerprint(bytes.fromhex(pin)),headers=headers) as r:
                    assert r.status==200 and (await r.json())["events_connected"]
                print("PASS authenticated HTTPS / unauthenticated rejected")
                async with client.ws_connect(server.make_url("/v1/events"),ssl=Fingerprint(bytes.fromhex(pin)),headers=headers) as ws:
                    for peer in list(event_clients):
                        await peer.send_json({"type":"add","item":{"type":"ring","device":"other","id":"ignore"}})
                        await peer.send_json({"type":"add","item":{"type":"ring","device":CAM,"id":"actual","private_info":"not forwarded"}})
                    event=await asyncio.wait_for(ws.receive_json(),4)
                    assert event["item"]["id"]=="actual" and "private_info" not in event["item"]
                print("PASS selected camera event relay and field filtering")
                assert ring_event({"type":"add","item":{"type":"motion","device":CAM,"id":"motion"}},CAM) is None
                try:await pinned_connection("127.0.0.1",7441,"0"*64)
                except ssl.SSLError:pass
                else:raise AssertionError("incorrect RTSPS pin accepted")
                print("PASS incorrect upstream TLS pin rejected")
                # Test actual HTTPS video byte flow from fake RTSP camera via real FFmpeg.
                async with client.get(server.make_url("/v1/video"),ssl=Fingerprint(bytes.fromhex(pin)),headers=headers) as response:
                    assert response.status==200, f"video HTTP {response.status}: {await response.text()}"
                    data=await asyncio.wait_for(response.content.readexactly(188*100),15)
                    assert all(data[i]==0x47 for i in range(0,len(data),188)), "MPEG-TS sync missing"
                print("PASS encrypted RTSP -> FFmpeg -> authenticated HTTPS MPEG-TS")
                # Talkback sends only to the API's fixed, validated UDP peer.
                data_future=loop.create_future()
                class Mic(asyncio.DatagramProtocol):
                    def datagram_received(self,data,addr):
                        if not data_future.done():data_future.set_result(data)
                mic_transport,_=await loop.create_datagram_endpoint(Mic,local_addr=("127.0.0.1",7004))
                try:
                    async with client.ws_connect(server.make_url("/v1/talkback"),ssl=Fingerprint(bytes.fromhex(pin)),headers=headers) as talk_ws:
                        assert (await talk_ws.receive_json())["codec"]=="aac"
                        await talk_ws.send_bytes(b"test-packet")
                        assert await asyncio.wait_for(data_future,3)==b"test-packet"
                    print("PASS authenticated WSS talkback -> fixed UDP peer")
                finally:mic_transport.close()
        finally:
            await server.close();await upstream.close();rtsp_srv.close();await rtsp_srv.wait_closed()
            transport.close()
            if producer.returncode is None:producer.terminate();await producer.wait()
asyncio.run(main())
