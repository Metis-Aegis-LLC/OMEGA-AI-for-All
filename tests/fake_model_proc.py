"""A fake model server process for omega-swap tests: fake_model_proc.py PORT NAME [crash_after]."""
import json
import os
import socketserver
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT, NAME = int(sys.argv[1]), sys.argv[2]
CRASH_AFTER = int(sys.argv[3]) if len(sys.argv) > 3 else 0
served = 0


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        self.send_response(200 if self.path == "/health" else 404)
        self.end_headers()
        self.wfile.write(b'{"status":"ok"}')

    def do_POST(self):
        global served
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        served += 1
        if CRASH_AFTER and served > CRASH_AFTER:
            os._exit(9)
        text = f"hello from {NAME}"
        if self.path == "/v1/images/generations":
            png = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGP4z8DwHwAFAAH/iZk9HQAAAABJRU5ErkJggg=="
            out = json.dumps({"created": 1, "output_format": "png", "data": [{"b64_json": png}],
                              "prompt": body.get("prompt"), "size": body.get("size")}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)
            return
        if body.get("stream"):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for part in (text[:5], text[5:]):
                chunk = {"object": "chat.completion.chunk", "choices": [{"delta": {"content": part}}]}
                self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
            self.wfile.write(b"data: [DONE]\n\n")
        else:
            out = json.dumps({"choices": [{"message": {"role": "assistant", "content": text}}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)


class Server(ThreadingHTTPServer):
    def server_bind(self):
        # Skip HTTPServer's reverse-DNS lookup (socket.getfqdn), which can hang for many seconds on macOS.
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = "127.0.0.1", self.server_address[1]


srv = Server(("127.0.0.1", PORT), H)
print(f"fake {NAME} listening on 127.0.0.1:{PORT}", flush=True)
srv.serve_forever()
