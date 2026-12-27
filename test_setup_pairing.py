import base64, hashlib, json, stat, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
from configure import select_camera, select_stream, hostname
from pair import pairing_data, private_write

class SetupTests(unittest.TestCase):
    def setUp(self):
        self.cert=b"synthetic test certificate"
        self.pem="-----BEGIN CERTIFICATE-----\n"+base64.b64encode(self.cert).decode()+"\n-----END CERTIFICATE-----\n"
        self.c={"remote_hostname":"example.invalid","app_token":"T"*43,"remote_port":9443,
                "api_key":"test-key","stream_url":"not for the phone","camera_ip":"192.0.2.1"}

    def test_select_one(self):
        cam={"id":"1"*24,"type":"G6 Pro Entry","name":"Example door"}
        self.assertEqual(select_camera([cam,{"id":"2"*24,"type":"Bullet"}]),cam)

    def test_choose_multiple(self):
        cams=[{"id":str(i)*24,"type":"Doorbell","name":str(i)} for i in (1,2)]
        with patch("builtins.input",return_value="2"):
            self.assertEqual(select_camera(cams),cams[1])

    def test_stream(self):
        self.assertEqual(select_stream({"medium":"rtsps://example.invalid:7441/test?enableSrtp"},"192.0.2.1"),"rtsps://192.0.2.1:7441/test")

    def test_pairing(self):
        d=pairing_data(self.c,self.pem)
        self.assertEqual(set(d),{"format","gateway_origin","app_token","certificate_sha256"})
        self.assertEqual(d["format"],"unidi-gateway-v1")
        self.assertEqual(d["gateway_origin"],"https://example.invalid:9443")
        self.assertEqual(d["certificate_sha256"],hashlib.sha256(self.cert).hexdigest())
        self.assertEqual(pairing_data(self.c,self.pem,443)["gateway_origin"],"https://example.invalid:443")

    def test_private_export(self):
        with tempfile.TemporaryDirectory() as d:
            f=Path(d)/"pair.json"
            data=json.dumps(pairing_data(self.c,self.pem)).encode()
            private_write(f,data);self.assertEqual(f.read_bytes(),data)
            self.assertEqual(stat.S_IMODE(f.stat().st_mode),0o600)
            with self.assertRaises(FileExistsError):private_write(f,data)
            link=Path(d)/"link";link.symlink_to(f)
            with self.assertRaises(FileExistsError):private_write(link,data)

    def test_invalid(self):
        for v in ("https://example.invalid","a..b","bad/name"):
            with self.assertRaises(ValueError):hostname(v)
        with self.assertRaises(ValueError):pairing_data(dict(self.c,app_token="short"),self.pem)

if __name__=="__main__":unittest.main()
