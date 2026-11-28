"""Role-authenticated JSON control plane; input services never open the catalog."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import ssl
import threading
import traceback
from . import cluster, compute, templates, rules


def serve(rank):
    cfg = cluster.config()
    shares = {}
    compute_lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            try:
                role = cluster.peer_rank(self.connection)
                length = int(self.headers.get("Content-Length", -1))
                if not 0 <= length <= 131072:
                    raise ValueError("消息长度无效")
                body = json.loads(self.rfile.read(length))
                action = self.path[1:]
                if action == "health":
                    result = {"rank": rank}
                elif action == "put" and role in (0, 1):
                    cols = body["shares"]
                    if len(cols) != 3:
                        raise ValueError("输入列数错误")
                    shares[role, body["version"]] = (
                        body["batch"],
                        body["digest"],
                        cols,
                    )
                    result = True
                elif action == "drop" and role in (0, 1):
                    shares.pop((role, body["version"]), None)
                    result = True
                elif action in ("prepare", "check") and role == 2:
                    with compute_lock:
                        left, right = shares[0, body["a"]], shares[1, body["b"]]
                        if (
                            left[:2] != right[:2]
                            or left[1] != body["template"]["digest"]
                        ):
                            raise ValueError("输入份额的批次或模板版本不一致")
                        rules.validate(body["rule"], templates.check(body["template"]))
                        result = (
                            True
                            if action == "prepare"
                            else compute.isolated_check(rank, body, left[2] + right[2])
                        )
                elif rank == 2 and role in (0, 1) and action in ("claim", "receipt"):
                    from .server import update_upload

                    result = update_upload(role, action, body)
                else:
                    raise ValueError("此身份无权执行操作")
                self.reply(200, result)
            except (KeyError, ValueError, TypeError):
                self.reply(400, {"detail": "凭证、输入版本或请求无效，请重新上传"})
            except Exception:
                traceback.print_exc()
                self.reply(503, {"detail": "检验未完成，请检查节点后重试"})

        def reply(self, status, body):
            data = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(data)

    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(cluster.cert("node.crt"), cluster.cert("node.key"))
    ctx.load_verify_locations(cluster.cert("ca.crt"))
    ctx.verify_mode = ssl.CERT_REQUIRED

    class ControlServer(ThreadingHTTPServer):
        def get_request(self):
            sock, address = super().get_request()
            sock.settimeout(10)
            try:
                return ctx.wrap_socket(
                    sock, server_side=True, do_handshake_on_connect=False
                ), address
            except Exception:
                sock.close()
                raise

    with ControlServer((cfg["hosts"][rank], cfg["rpc_ports"][rank]), Handler) as server:
        server.serve_forever()
