"""A local-only browser bridge to the authenticated SSM tunnel."""
from contextlib import contextmanager
import base64
import hashlib
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import select
import socket
import ssl
import subprocess
import threading


DROP = {"connection","keep-alive","proxy-connection","proxy-authorization",
        "te","trailer","transfer-encoding","upgrade","content-length"}
ORIGINS = {"16.171.164.5","51.20.206.175"}


@contextmanager
def browser_transport(origin, tunnel_port, tempdir):
    assert origin in ORIGINS and 1024<tunnel_port<65536
    cert,key=(str(Path(tempdir)/p) for p in ("browser.pem","browser.key"))
    subprocess.run(["openssl","req","-x509","-nodes","-days","1","-newkey","rsa:2048",
                    "-subj","/CN=Amaris private release acceptance","-addext","subjectAltName=IP:"+origin,
                    "-keyout",key,"-out",cert],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=True)
    pub=subprocess.check_output(["openssl","x509","-in",cert,"-pubkey","-noout"],stderr=subprocess.DEVNULL)
    spki=subprocess.check_output(["openssl","pkey","-pubin","-outform","DER"],input=pub,stderr=subprocess.DEVNULL)
    pin=base64.b64encode(hashlib.sha256(spki).digest()).decode()
    class TLSReverse(BaseHTTPRequestHandler):
        def log_message(self,*_):
            pass
        def serve(self):
            if self.headers.get("Host")!=origin or not self.path.startswith("/") or self.path.startswith("//"):
                self.send_error(421)
                return
            try:
                length=int(self.headers.get("Content-Length","0"))
            except ValueError:
                self.send_error(400)
                return
            if length<0 or length>500_000 or self.headers.get("Transfer-Encoding"):
                self.send_error(413)
                return
            body=self.rfile.read(length) if length else None
            reqheaders={k:v for k,v in self.headers.items() if k.lower() not in DROP and not k.lower().startswith("x-forwarded-")}
            reqheaders.update({"X-Forwarded-Proto":"https","X-Forwarded-Host":origin,"X-Forwarded-Port":"443"})
            target=HTTPConnection("127.0.0.1",tunnel_port,timeout=14)
            try:
                target.request(self.command,self.path,body=body,headers=reqheaders)
                response=target.getresponse()
                data=response.read(24_000_001)
            except OSError:
                self.send_error(502)
                return
            finally:
                target.close()
            if len(data)>24_000_000:
                self.send_error(502)
                return
            self.send_response(response.status)
            for k,v in response.getheaders():
                if k.lower() not in DROP:
                    self.send_header(k,v)
            self.send_header("Content-Length",str(len(data)))
            self.end_headers()
            if self.command!="HEAD":
                try:self.wfile.write(data)
                except (BrokenPipeError, ConnectionResetError, ssl.SSLEOFError):self.close_connection=True
        do_GET=do_POST=do_HEAD=serve
    edge=ThreadingHTTPServer(("127.0.0.1",0),TLSReverse)
    context=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert,key)
    edge.socket=context.wrap_socket(edge.socket,server_side=True)

    class CONNECTProxy(BaseHTTPRequestHandler):
        protocol_version="HTTP/1.1"
        def log_message(self,*_):
            pass
        def do_CONNECT(self):
            if self.path!=origin+":443":
                self.send_error(403)
                return
            with socket.create_connection(edge.server_address,timeout=5) as dst:
                self.send_response(200,"Connection Established")
                self.end_headers()
                left,right=self.connection,dst
                while True:
                    ready,_,_=select.select([left,right],[],[],25)
                    if not ready:break
                    for source in ready:
                        data=source.recv(65536)
                        if not data:return
                        try:(right if source is left else left).sendall(data)
                        except (BrokenPipeError, ConnectionResetError):return
            self.close_connection=True
    proxy=ThreadingHTTPServer(("127.0.0.1",0),CONNECTProxy)
    for server in (edge,proxy):
        threading.Thread(target=server.serve_forever,daemon=True).start()
    try:
        yield f"http://127.0.0.1:{proxy.server_port}",pin
    finally:
        for server in (proxy,edge):
            server.shutdown()
            server.server_close()
