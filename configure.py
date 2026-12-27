#!/usr/bin/env python3
"""Interactive DoorGlance setup; credentials stay on this server."""
import argparse, getpass, hashlib, hmac, http.client, ipaddress, json, os, re, secrets, ssl, subprocess, warnings
from pathlib import Path
from urllib.parse import urlsplit
from gateway import load_config

def ipv4(value):
    return str(ipaddress.IPv4Address(value))

def hostname(value):
    if len(value)>253 or not all(re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?",label) for label in value.split(".")):
        raise ValueError("Invalid gateway hostname")
    return value.lower()

def ask(label, default=""):
    return input(label+(" ["+str(default)+"]" if default else "")+": ").strip() or str(default)

def doorbell(cam):
    flags=cam.get("featureFlags")
    return cam.get("isDoorbell") is True or (isinstance(flags,dict) and flags.get("isDoorbell") is True) or bool(re.search(r"\bdoorbell\b|\bg[0-9]+(?:\s+pro)?\s+entry\b",f"{cam.get('type','')} {cam.get('modelKey','')}",re.I))

def label(cam):
    return re.sub(r"[\x00-\x1f\x7f-\x9f]", "", str(cam.get("name") or "Doorbell"))[:100] or "Doorbell"

def select_camera(cameras):
    if not isinstance(cameras,list):
        raise ValueError("Unexpected camera response")
    usable=[c for c in cameras if isinstance(c,dict) and re.fullmatch(r"[a-fA-F0-9]{24}",str(c.get("id","")))]
    matches=[c for c in usable if doorbell(c)]
    if len(matches)==1:
        print("Automatically selected:",label(matches[0]))
        return matches[0]
    choices=matches or usable
    if not choices: raise ValueError("No usable cameras found")
    if not matches: print("No recognized doorbell model; select the camera manually.")
    for i,c in enumerate(choices,1): print(f"{i}. {label(c)}")
    n=int(ask("Select camera number"))
    if not 1<=n<=len(choices): raise ValueError("Invalid selection")
    return choices[n-1]

def select_stream(data, host):
    if not isinstance(data,dict): raise ValueError("Unexpected stream response")
    for quality in ("medium","low","high"):
        val=data.get(quality)
        if not isinstance(val,str): continue
        u=urlsplit(val)
        if u.scheme=="rtsps" and u.port==7441 and not u.username and not u.password and not u.fragment and u.query in ("","enableSrtp") and re.fullmatch(r"/[A-Za-z0-9._~-]+",u.path):
            print("Selected stream quality:",quality)
            return f"rtsps://{host}:7441{u.path}"
    raise ValueError("No usable RTSPS stream. Enable RTSPS in Protect first.")

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bind",default="0.0.0.0")
    parser.add_argument("--listen-port",type=int,default=443)
    parser.add_argument("--replace",action="store_true",help="Reconfigure an existing installation; stop the gateway first")
    args=parser.parse_args()
    base=Path(os.environ.get("DOORGLANCE_DATA_DIR", os.environ.get("UNIDI_DATA_DIR", "/etc/doorglance")))
    os.umask(0o077)
    base.mkdir(mode=0o700,parents=True,exist_ok=True)
    p=base/"gateway.json"
    old=json.loads(p.read_text()) if p.is_file() else {}
    if old and not args.replace:
        raise ValueError("Already configured; stop the gateway and use setup --replace to reconfigure")
    host=ipv4(ask("Protect controller IPv4 (reachable from this container)",urlsplit(old.get("controller","")).hostname or ""))
    remote=hostname(ask("Phone-facing gateway DNS hostname",old.get("remote_hostname","")))
    public_port=int(ask("Phone-facing HTTPS port",old.get("remote_port",8443)))
    bind=ipv4(args.bind)
    if not (1<=public_port<=65535 and 1<=args.listen_port<=65535): raise ValueError("Invalid port")
    ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT);ctx.check_hostname=False;ctx.verify_mode=ssl.CERT_NONE;ctx.minimum_version=ssl.TLSVersion.TLSv1_2
    # Display observed public certificate only as a comparison aid, never automatically trust it.
    def connection(port,pin=None):
        c=http.client.HTTPSConnection(host,port,context=ctx,timeout=8)
        c.connect()
        got=hashlib.sha256(c.sock.getpeercert(binary_form=True)).hexdigest()
        if pin is not None and not hmac.compare_digest(got.lower(),pin.lower()):
            c.close();raise ValueError(f"Protect certificate mismatch on port {port}; no API data sent")
        return c,got
    for port in (443,7441):
        conn,digest=connection(port);conn.close()
        print(f"Observed Protect SHA-256 on port {port}: {digest.upper()}")
    print("Independently verify these fingerprints using the trusted Protect console/admin.")
    pin=ask("Enter independently verified Protect SHA-256").replace(":","").replace(" ","")
    if not re.fullmatch(r"[a-fA-F0-9]{64}",pin):raise ValueError("Verified SHA-256 required")
    for port in (443,7441): c,_=connection(port,pin); c.close()
    # Never allow getpass to fall back to echoing a private API key.
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            key=getpass.getpass("Protect API key"+(" (Enter to keep existing)" if old else "")+": ").strip() or old.get("api_key","")
    except getpass.GetPassWarning:
        raise ValueError("Private terminal required for API key input") from None
    if not key:raise ValueError("API key required")
    def api_get(path):
        c,_=connection(443,pin)
        try:
            c.request("GET","/proxy/protect/integration/v1"+path,headers={"X-API-Key":key,"Accept":"application/json"})
            r=c.getresponse()
            if r.status!=200:raise ValueError(f"Protect API returned HTTP {r.status}")
            content=r.read(262145)
            if len(content)>262144:raise ValueError("Protect response too large")
            return json.loads(content)
        finally:c.close()
    chosen=select_camera(api_get("/cameras"))
    camera=chosen["id"]
    suggested=old.get("camera_ip","") if old.get("camera_id")==camera else ""
    if not suggested:
        for field in ("host","ipAddress","ip"):
            try: suggested=ipv4(str(chosen.get(field,"")));break
            except ValueError: pass
    camera_ip=ipv4(ask("Verify selected doorbell IPv4 for talkback",suggested))
    talkback_port=int(ask("Expected doorbell UDP talkback port",old.get("talkback_port",7004)))
    if not 1<=talkback_port<=65535:raise ValueError("Invalid talkback port")
    stream=select_stream(api_get(f"/cameras/{camera}/rtsps-stream"),host)
    c={"controller":"https://"+host,"camera_id":camera,"camera_name":label(chosen),"camera_ip":camera_ip,"talkback_port":talkback_port,
       "api_key":key,"certificate_sha256":pin.lower(),"stream_url":stream,"remote_hostname":remote,"remote_port":public_port,
       "app_token":old.get("app_token") or secrets.token_urlsafe(32),"bind_address":bind,"listen_port":args.listen_port}
    # Initial install only generates a local key; reuse on reconfiguration unless hostname changes.
    cert=base/"gateway.crt";priv=base/"gateway.key"
    if not cert.exists() or not priv.exists() or old.get("remote_hostname")!=remote:
        san=("IP:" if re.fullmatch(r"\d+\.\d+\.\d+\.\d+",remote) else "DNS:")+remote
        subprocess.run(["openssl","req","-x509","-newkey","rsa:3072","-sha256","-nodes","-days","365","-subj","/CN="+remote,
                        "-addext","subjectAltName="+san,"-keyout",str(priv),"-out",str(cert)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=True)
    tmp=base/"gateway.json.new"
    with tmp.open("w") as f:json.dump(c,f,indent=2);f.write("\n")
    load_config(tmp)
    os.replace(tmp,p)
    for f in (p,cert,priv):os.chmod(f,0o640)
    print("Setup complete. Gateway token generated privately. Start service and run check before exposing WAN.")

if __name__=="__main__":
    try:main()
    except (ValueError,OSError,EOFError,KeyboardInterrupt,subprocess.CalledProcessError) as e:
        # Only known validation messages exposed; do not dump arbitrary config or API output.
        if isinstance(e,ValueError) and not isinstance(e,json.JSONDecodeError):
            print("Setup stopped:",str(e) if not isinstance(e,ipaddress.AddressValueError) else "Invalid IPv4 address")
        else:print("Setup stopped. Check local configuration, network, and permissions.")
        raise SystemExit(1)
