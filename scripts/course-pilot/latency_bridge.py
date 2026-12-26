"""Offline Docker internal-network bridge. Fixed targets only, no external egress."""
import os
import socketserver
import subprocess
import threading

REMOTE = r'''
import os,socket,sys,threading
s=socket.create_connection((sys.argv[1],int(sys.argv[2])),timeout=10)
s.settimeout(None)
def send():
 try:
  while b:=os.read(0,65536): s.sendall(b)
 finally:
  try:s.shutdown(socket.SHUT_WR)
  except OSError:pass
threading.Thread(target=send,daemon=True).start()
try:
 while b:=s.recv(65536):
  v=memoryview(b)
  while v:v=v[os.write(1,v):]
finally:s.close()
'''


class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


class Relay(socketserver.BaseRequestHandler):
    def handle(self):
        target, port = self.server.target
        proc = subprocess.Popen(
            ["docker", "exec", "-i", "persea-latency5-dry-hs",
             "/app/api/.venv/bin/python", "-u", "-c", REMOTE, target, str(port)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        )
        def send():
            try:
                while b := self.request.recv(65536):
                    proc.stdin.write(b)
                    proc.stdin.flush()
            except (OSError, ValueError):
                pass
            finally:
                try: proc.stdin.close()
                except OSError: pass
        threading.Thread(target=send, daemon=True).start()
        try:
            while b := os.read(proc.stdout.fileno(), 65536):
                self.request.sendall(b)
        except OSError:
            pass
        finally:
            proc.terminate()
            proc.wait()


if __name__ == "__main__":
    # PostgreSQL and Hindsight are both inside the same internal Docker network.
    servers = []
    for local, dest in [(19939, ("persea-latency5-dry-pg", 5432)), (19941, ("127.0.0.1", 8888))]:
        server = Server(("127.0.0.1", local), Relay)
        server.target = dest
        servers.append(server)
        threading.Thread(target=server.serve_forever, daemon=True).start()
    threading.Event().wait()
