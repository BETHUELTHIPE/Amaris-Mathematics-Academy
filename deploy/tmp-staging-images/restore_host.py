"""Stream a local Docker image once, through an authenticated SSM loopback session."""

import gzip
import re
import shutil
import subprocess
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer

runtime, port, token = sys.argv[1:]
assert re.fullmatch(r"[a-f0-9]{64}", runtime)
image = subprocess.check_output(
    ["docker", "container", "inspect", "--format", "{{.Image}}", runtime], text=True,
).strip()
assert re.fullmatch(r"sha256:[a-f0-9]{64}", image)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_GET(self):
        if self.path == f"/{token}/ready":
            self.send_response(200)
            self.end_headers()
            self.wfile.write(image.encode("ascii"))
        elif self.path == f"/{token}/image":
            self.send_response(200)
            self.end_headers()
            with subprocess.Popen(["docker", "image", "save", image], stdout=subprocess.PIPE) as docker:
                with gzip.GzipFile(fileobj=self.wfile, mode="wb", compresslevel=1) as archive:
                    shutil.copyfileobj(docker.stdout, archive, length=1024 * 1024)
                assert docker.wait() == 0
        else:
            self.send_error(404)


with HTTPServer(("127.0.0.1", int(port)), Handler) as server:
    server.serve_forever()
