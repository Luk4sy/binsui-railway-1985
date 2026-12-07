"""Serve the local pilot using TENCENT_MAP_KEY from the environment."""
import os
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlencode

class Preview(SimpleHTTPRequestHandler):
    def do_GET(self):
        if self.path != '/tencent-sdk.js':
            return super().do_GET()
        self.send_response(302)
        self.send_header('Cache-Control','no-store')
        self.send_header('Location','https://map.qq.com/api/gljs?' + urlencode({'v':'1.exp','key':os.environ['TENCENT_MAP_KEY']}))
        self.end_headers()

if __name__=='__main__':
    if not os.environ.get('TENCENT_MAP_KEY'):
        raise SystemExit('Set TENCENT_MAP_KEY before starting the preview.')
    folder=Path(__file__).resolve().parents[1]/'outputs/yabuli_zhishan'
    ThreadingHTTPServer(('127.0.0.1',8776),partial(Preview,directory=str(folder))).serve_forever()
