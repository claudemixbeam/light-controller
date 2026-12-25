import json
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from pathlib import Path

from tools import soak_monitor as monitor


class MonitorTests(unittest.TestCase):
    def test_only_selected_report_and_safe_fields_are_public(self):
        with tempfile.TemporaryDirectory() as tmp, monitor.ThreadingHTTPServer(
                ("127.0.0.1", 0), monitor.Handler) as server:
            server.folder = Path(tmp)
            path = server.folder / "status.json"
            path.write_text('{"status":"running","error":"private","pid":123}')
            worker = threading.Thread(target=server.serve_forever)
            worker.start()
            try:
                def get(url, **headers):
                    client = HTTPConnection(*server.server_address, timeout=3)
                    try:
                        client.request("GET", url, headers=headers)
                        response = client.getresponse()
                        return response.status, response.read()
                    finally:
                        client.close()
                self.assertEqual(get("/")[0], 200)
                self.assertEqual(json.loads(get("/status")[1]), {"status": "running"})
                self.assertEqual(get("/status", Host="example.org")[0], 403)
                self.assertEqual(get("/engine.log")[0], 404)
                path.write_text("partial")
                self.assertEqual(get("/status")[0], 503)
                path.write_text('{"status":"finished"}')
                self.assertEqual(json.loads(get("/status")[1])["status"], "finished")
            finally:
                server.shutdown()
                worker.join()
