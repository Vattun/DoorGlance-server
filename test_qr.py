"""Exercise real QR generation; output is synthetic and never leaves memory."""
import base64, json, unittest, shutil
from pair import pairing_data, make_qr

class QrTests(unittest.TestCase):
    def test_terminal_and_png(self):
        if not shutil.which('qrencode'):
            self.fail('qrencode not installed')
        cert = '-----BEGIN CERTIFICATE-----\n' + base64.b64encode(b'test-only-certificate').decode() + '\n-----END CERTIFICATE-----\n'
        d = pairing_data({'remote_hostname':'example.invalid','app_token':'A'*43,'remote_port':8443},cert)
        payload=json.dumps(d,separators=(',',':')).encode()
        png=make_qr(payload,'PNG');self.assertTrue(png.startswith(b'\x89PNG\r\n\x1a\n'))
        qr=make_qr(payload,'UTF8').decode();self.assertIn('█',qr);self.assertGreater(len(qr.splitlines()),10)

if __name__=='__main__':unittest.main()
