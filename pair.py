#!/usr/bin/env python3
"""Print a private terminal QR or export the same setup as JSON or PNG."""
import argparse,hashlib,json,os,re,ssl,subprocess,sys
from pathlib import Path
def hostname(value):
    if not isinstance(value,str) or len(value)>253 or not all(re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?",label) for label in value.split(".")):
        raise ValueError("Invalid gateway hostname")
    return value.lower()

def pairing_data(config, cert, port=None):
    host=hostname(config["remote_hostname"])
    token=config["app_token"]
    port=int(port if port is not None else config.get("remote_port",8443))
    if not re.fullmatch(r"[A-Za-z0-9_-]{43,128}", token) or not 1<=port<=65535:raise ValueError("Invalid gateway setup")
    return {"format":"unidi-gateway-v1","gateway_origin":f"https://{host}:{port}","app_token":token,
            "certificate_sha256":hashlib.sha256(ssl.PEM_cert_to_DER_cert(cert)).hexdigest()}

def private_write(path, data):
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|getattr(os,"O_NOFOLLOW",0),0o600)
    with os.fdopen(fd,"wb") as f:f.write(data)

def make_qr(payload,kind):
    # Credentials supplied via stdin, never command-line arguments, logs or URLs.
    return subprocess.run(["qrencode","-l","M","-m","4","-s","8","-t",kind,"-o","-"],
                          input=payload,stdout=subprocess.PIPE,stderr=subprocess.PIPE,check=True).stdout

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--port",type=int,help="Override the configured public HTTPS port")
    p.add_argument("--qr",action="store_true",help="Show terminal QR (default without outputs)")
    p.add_argument("--json",type=Path,help="Write a new private JSON file")
    p.add_argument("--png",type=Path,help="Write a new private QR picture")
    p.add_argument("--json-stdout",action="store_true",help="Stream private JSON into a protected file; do not print publicly")
    p.add_argument("--png-stdout",action="store_true",help="Stream private PNG bytes into a protected file")
    a=p.parse_args()
    if a.json_stdout and a.png_stdout or (a.json_stdout or a.png_stdout) and (a.qr or a.json or a.png):p.error("Use a single stdout export by itself")
    os.umask(0o077)
    base=Path(os.environ.get("DOORGLANCE_DATA_DIR", os.environ.get("UNIDI_DATA_DIR", "/etc/doorglance")))
    try:
        data=pairing_data(json.loads((base/"gateway.json").read_text()),(base/"gateway.crt").read_text(),a.port)
        payload=json.dumps(data,separators=(",",":"),ensure_ascii=True).encode()
        if a.json_stdout:sys.stdout.buffer.write(payload+b"\n");return
        if a.png_stdout:sys.stdout.buffer.write(make_qr(payload,"PNG"));return
        if a.json:private_write(a.json,payload+b"\n");print("Private JSON created:",a.json)
        if a.png:private_write(a.png,make_qr(payload,"PNG"));print("Private PNG created:",a.png)
        if a.qr or not (a.json or a.png):
            print("PRIVATE pairing QR — contains the gateway token. Do not share or screenshot publicly.",flush=True)
            sys.stdout.buffer.write(make_qr(payload,"UTF8"));sys.stdout.flush()
            print("External gateway pairing requires a compatible Android release. The current public app is Wi-Fi-only.")
    except (OSError,ValueError,TypeError,KeyError,subprocess.CalledProcessError):p.exit(1,"Could not export pairing. Check setup, qrencode and output path; existing files are not overwritten.\n")

if __name__=="__main__":main()
