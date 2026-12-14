"""Loopback-only SMTP inbox for browser acceptance. Never forwards messages."""

from email import policy
from email.parser import BytesParser
from socketserver import StreamRequestHandler, ThreadingTCPServer
from threading import Lock, Thread


class _SMTP(StreamRequestHandler):
    def reply(self, text):
        self.wfile.write(text + b"\r\n")

    def handle(self):
        self.request.settimeout(6)
        self.reply(b"220 fixture.example.test SMTP")
        recipients = []
        while line := self.rfile.readline(16385):
            if len(line) > 16384:
                self.reply(b"500 Command too long")
                return
            command, _, argument = line.strip().partition(b" ")
            match command.upper():
                case b"EHLO" | b"HELO":
                    self.reply(b"250 fixture.example.test")
                case b"MAIL" | b"RSET":
                    recipients.clear()
                    self.reply(b"250 OK")
                case b"RCPT":
                    arg = argument.decode("ascii", "replace")
                    address = arg[4:].strip().strip("<>") if arg.upper().startswith("TO:") else ""
                    if not address.endswith("@example.test") or any(c.isspace() for c in address):
                        self.reply(b"550 Only reserved test recipients are accepted")
                        continue
                    recipients.append(address)
                    self.reply(b"250 Accepted")
                case b"DATA":
                    if not recipients:
                        self.reply(b"503 No accepted recipient")
                        continue
                    self.reply(b"354 End with a single dot")
                    payload = bytearray()
                    while True:
                        data = self.rfile.readline(131073)
                        if not data or len(payload) + len(data) > 131072:
                            self.reply(b"552 Test message too large")
                            return
                        if data == b".\r\n":
                            break
                        payload.extend(data[1:] if data.startswith(b"..") else data)
                    message = BytesParser(policy=policy.default).parsebytes(payload)
                    with self.server.lock:
                        self.server.deliveries.append((tuple(recipients), message))
                    recipients.clear()
                    self.reply(b"250 Stored in test inbox")
                case b"NOOP":
                    self.reply(b"250 OK")
                case b"QUIT":
                    self.reply(b"221 Bye")
                    return
                case _:
                    self.reply(b"502 Command not supported")


class TestMailbox:
    """Store SMTP envelope recipients and full message contents in memory."""

    def __init__(self):
        self.server = ThreadingTCPServer(("127.0.0.1", 0), _SMTP)
        self.server.daemon_threads = True
        self.server.lock = Lock()
        self.server.deliveries = []
        self.thread = Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self.thread.start()

    @property
    def port(self):
        return self.server.server_address[1]

    def messages(self, subject):
        with self.server.lock:
            delivered = list(self.server.deliveries)
        return [(recipients, msg) for recipients, msg in delivered if subject in (msg["Subject"] or "")]

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)
