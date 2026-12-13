import os
import sys
import json
import logging
import threading
import uuid
import hmac
import re
import signal
import argparse
import tempfile
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from datetime import datetime, timezone

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
_write_lock = threading.Lock()
TOKEN_VALID = False

def load_environment():
    """Lädt .env-Dateien fehlertolerant, bereinigt CRLF, Whitespaces und Quotes."""
    base_dir = os.path.dirname(os.path.abspath(__file__))
    project_dir = os.path.dirname(base_dir)
    env_paths = [
        os.path.join(base_dir, ".env"),
        os.path.join(project_dir, "RSI Bot", ".env")
    ]
    
    for path in env_paths:
        if os.path.isfile(path):
            with open(path, 'r', encoding='utf-8') as f:
                for line in f:
                    line = line.strip(' \r\n')
                    if not line or line.startswith('#'):
                        continue
                    if '=' in line:
                        k, v = line.split('=', 1)
                        k = k.strip()
                        v = v.strip().strip("'\"")
                        if k not in os.environ:
                            os.environ[k] = v

def _get_configured_token_map() -> dict[str, str]:
    token_map: dict[str, str] = {}

    default_token = os.environ.get("TELEMETRY_SECRET_TOKEN", "").strip()
    if len(default_token) >= 32:
        default_user = os.environ.get("TELEMETRY_TARGET_USER", "admin").strip().lower() or "admin"
        if re.match(r"^[a-z0-9_]{3,20}$", default_user):
            token_map[default_user] = default_token

    prefix = "TELEMETRY_SECRET_TOKEN_"
    for key, raw_val in sorted(os.environ.items()):
        if not key.startswith(prefix):
            continue
        cand_user = key[len(prefix):].lower()
        if "\n" in cand_user or not re.match(r"^[a-z0-9_]{3,20}$", cand_user):
            continue
        token_val = str(raw_val).strip()
        if len(token_val) >= 32 and cand_user not in token_map:
            token_map[cand_user] = token_val

    return token_map

def _has_valid_tokens() -> bool:
    return bool(_get_configured_token_map())

def _resolve_user_for_token(token: str) -> str | None:
    if not isinstance(token, str):
        return None
    clean_token = token.strip()
    if len(clean_token) < 32:
        return None

    matched_user: str | None = None
    for username, secret_val in _get_configured_token_map().items():
        if hmac.compare_digest(clean_token, secret_val) and matched_user is None:
            matched_user = username
    return matched_user

class TelemetryHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

class TelemetryRequestHandler(BaseHTTPRequestHandler):
    
    def log_message(self, format, *args):
        # Unterdrückt sensible Daten im Log (Standard-Log zeigt nur Request-Line)
        logging.info("%s - %s", self.client_address[0], format % args)

    def send_json(self, status, payload, extra_headers=None):
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(json.dumps(payload).encode('utf-8'))

    def do_GET(self):
        if self.path == '/health':
            self.send_json(200, {
                "status": "ok",
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "token_configured": TOKEN_VALID
            })
        else:
            self.send_json(404, {"error": "Not Found"})

    def do_POST(self):
        if self.path not in ('/api/telemetry/fleet', '/api/telemetry/journal'):
            return self.send_json(404, {"error": "Not Found"})

        # Stufe 1: Server-Token bereit
        if not TOKEN_VALID and not _has_valid_tokens():
            return self.send_json(503, {"error": "Service Unavailable - Server Token missing or invalid"})

        # Stufe 2: Bearer-Auth
        auth_header = self.headers.get('Authorization', '')
        if not auth_header.lower().startswith('bearer '):
            return self.send_json(401, {"error": "Unauthorized"}, {'WWW-Authenticate': 'Bearer'})
        
        token = auth_header[7:].strip()
        target_user = _resolve_user_for_token(token)
        if target_user is None:
            return self.send_json(401, {"error": "Unauthorized"}, {'WWW-Authenticate': 'Bearer'})

        # Stufe 3: Content-Type
        if 'application/json' not in self.headers.get('Content-Type', ''):
            return self.send_json(415, {"error": "Unsupported Media Type - Must be application/json"})

        # Stufe 4: Payload-Größenlimit (64 KB für Fleet, 2 MB für Journal)
        clength_str = self.headers.get('Content-Length')
        if not clength_str:
            return self.send_json(411, {"error": "Length Required"})
        try:
            clength = int(clength_str)
            if clength <= 0:
                raise ValueError()
        except ValueError:
            return self.send_json(400, {"error": "Bad Request - Invalid Content-Length"})
        
        max_bytes = 2097152 if self.path == '/api/telemetry/journal' else 65536
        if clength > max_bytes:
            limit_label = "2MB" if self.path == '/api/telemetry/journal' else "64KB"
            return self.send_json(413, {"error": f"Payload Too Large - Exceeds {limit_label}"})

        raw_data = self.rfile.read(clength)

        # Stufe 5: JSON-Syntax & Root-Dictionary
        try:
            payload = json.loads(raw_data.decode('utf-8'))
        except (json.JSONDecodeError, UnicodeDecodeError):
            return self.send_json(400, {"error": "Bad Request - Invalid JSON"})

        if not isinstance(payload, dict):
            return self.send_json(400, {"error": "Bad Request - JSON must be an object"})

        payload_keys = set(payload.keys())

        if self.path == '/api/telemetry/fleet':
            allowed_keys = {
                "schema_version", "updated_at", "accounts", "node_origin",
                "executor_mode", "kill_switch_active", "timestamp", "live_prices",
                "darwinex"
            }
            required_keys = {"schema_version", "updated_at", "accounts"}
            
            if not required_keys.issubset(payload_keys):
                return self.send_json(400, {"error": "Bad Request - Missing required keys"})
            if not payload_keys.issubset(allowed_keys):
                return self.send_json(400, {"error": "Bad Request - Unknown keys in payload"})

            # Stufe 6: Inhalts- & Zeitstempel-Plausibilität
            if type(payload["schema_version"]) is not int or payload["schema_version"] != 1:
                return self.send_json(400, {"error": "Bad Request - Invalid schema_version"})
            
            if "kill_switch_active" in payload and type(payload["kill_switch_active"]) is not bool:
                return self.send_json(400, {"error": "Bad Request - kill_switch_active must be bool"})

            accounts = payload["accounts"]
            if not isinstance(accounts, dict) or not accounts:
                return self.send_json(400, {"error": "Bad Request - accounts must be a non-empty object"})
            
            required_acc_keys = {"account_id", "currency", "equity", "daily_buffer", "max_dd_buffer"}
            for acc_k, acc_v in accounts.items():
                if not isinstance(acc_v, dict) or not required_acc_keys.issubset(set(acc_v.keys())):
                    return self.send_json(400, {"error": "Bad Request - invalid account structure"})

            if "darwinex" in payload and payload["darwinex"] is not None:
                dx = payload["darwinex"]
                if not isinstance(dx, dict) or not dx:
                    return self.send_json(400, {"error": "Bad Request - darwinex must be a non-empty object"})

                if "accounts" in dx:
                    dx_allowed_keys = {
                        "schema_version", "updated_at", "accounts", "node_origin",
                        "executor_mode", "kill_switch_active", "timestamp", "live_prices",
                        "stale"
                    }
                    if not set(dx.keys()).issubset(dx_allowed_keys):
                        return self.send_json(400, {"error": "Bad Request - Unknown keys in darwinex payload"})

                    dx_accounts = dx["accounts"]
                    if not isinstance(dx_accounts, dict) or not dx_accounts:
                        return self.send_json(400, {"error": "Bad Request - darwinex accounts must be a non-empty object"})
                    for dx_acc_k, dx_acc_v in dx_accounts.items():
                        if not isinstance(dx_acc_v, dict) or not required_acc_keys.issubset(set(dx_acc_v.keys())):
                            return self.send_json(400, {"error": "Bad Request - invalid darwinex account structure"})

                    if "updated_at" in dx and dx["updated_at"] is not None:
                        if not isinstance(dx["updated_at"], str):
                            return self.send_json(400, {"error": "Bad Request - Invalid darwinex ISO-8601 timestamp"})
                        try:
                            dx_ts_str = dx["updated_at"][:-1] + "+00:00" if dx["updated_at"].endswith("Z") else dx["updated_at"]
                            datetime.fromisoformat(dx_ts_str)
                        except ValueError:
                            return self.send_json(400, {"error": "Bad Request - Invalid darwinex ISO-8601 timestamp"})
                else:
                    if not required_acc_keys.issubset(set(dx.keys())):
                        return self.send_json(400, {"error": "Bad Request - invalid darwinex account structure"})

            if not isinstance(payload["updated_at"], str):
                return self.send_json(400, {"error": "Bad Request - Invalid ISO-8601 timestamp"})

            try:
                ts_str = payload["updated_at"].replace("Z", "+00:00")
                dt = datetime.fromisoformat(ts_str)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                
                delta_sec = (datetime.now(timezone.utc) - dt).total_seconds()
                if delta_sec > 300 or delta_sec < -60:
                    return self.send_json(422, {"error": "Unprocessable Entity - Timestamp out of valid range"})
            except ValueError:
                return self.send_json(400, {"error": "Bad Request - Invalid ISO-8601 timestamp"})

            # Speicherung
            if not self.save_snapshot(payload, target_user=target_user):
                return self.send_json(500, {"error": "Internal Server Error during write"})

            self.send_json(200, {"status": "ok"})

        elif self.path == '/api/telemetry/journal':
            required_keys = {"schema_version", "updated_at", "csv_content"}
            allowed_keys = {"schema_version", "updated_at", "csv_content", "node_origin", "row_count", "source"}

            if not required_keys.issubset(payload_keys):
                return self.send_json(400, {"error": "Bad Request - Missing required keys"})
            if not payload_keys.issubset(allowed_keys):
                return self.send_json(400, {"error": "Bad Request - Unknown keys in payload"})

            if type(payload["schema_version"]) is not int or payload["schema_version"] != 1:
                return self.send_json(400, {"error": "Bad Request - Invalid schema_version"})

            if not isinstance(payload["updated_at"], str):
                return self.send_json(400, {"error": "Bad Request - Invalid ISO-8601 timestamp"})

            try:
                ts_str = payload["updated_at"].replace("Z", "+00:00")
                dt = datetime.fromisoformat(ts_str)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)

                delta_sec = (datetime.now(timezone.utc) - dt).total_seconds()
                if delta_sec > 300 or delta_sec < -60:
                    return self.send_json(422, {"error": "Unprocessable Entity - Timestamp out of valid range"})
            except ValueError:
                return self.send_json(400, {"error": "Bad Request - Invalid ISO-8601 timestamp"})

            csv_content = payload["csv_content"]
            if not isinstance(csv_content, str):
                return self.send_json(400, {"error": "Bad Request - csv_content must be a string"})

            if csv_content.strip():
                first_line = next((line for line in csv_content.splitlines() if line.strip()), "")
                header_cols = [col.strip().strip('"').strip("'").lstrip('\ufeff') for col in first_line.split(",")]
                if "id" not in header_cols or "status" not in header_cols:
                    return self.send_json(400, {"error": "Invalid CSV header"})

            raw_source = payload.get("source")
            if raw_source is None:
                source = "primary"
            elif not isinstance(raw_source, str) or raw_source not in ("primary", "darwinex"):
                return self.send_json(400, {"error": "Bad Request - Invalid source"})
            else:
                source = raw_source

            target_filename = (
                "netcup_darwinex_trade_journal.csv"
                if source == "darwinex"
                else "netcup_trade_journal.csv"
            )

            if not self.save_journal(csv_content, target_filename=target_filename, target_user=target_user):
                return self.send_json(500, {"error": "Internal Server Error during write"})

            self.send_json(200, {"status": "ok"})

    def save_snapshot(self, payload, target_user: str = "admin"):
        clean_user = str(target_user or "admin").strip().lower()
        if not re.match(r"^[a-z0-9_]{3,20}$", clean_user):
            logging.error(f"Invalid target_user for snapshot: {target_user!r}")
            return False

        test_dir = os.environ.get("_TEST_TARGET_DIR")
        if test_dir:
            if clean_user == "admin":
                target_dir = test_dir
            else:
                target_dir = os.path.join(test_dir, clean_user)
                os.makedirs(target_dir, exist_ok=True)
        else:
            base_dir = os.path.dirname(os.path.abspath(__file__))
            users_root = os.path.abspath(os.path.join(base_dir, "users"))
            target_dir = os.path.abspath(os.path.join(users_root, clean_user))
            if os.path.commonpath([users_root, target_dir]) != users_root or target_dir == users_root:
                logging.error(f"Path traversal blocked for snapshot target_user: {clean_user!r}")
                return False
            os.makedirs(target_dir, exist_ok=True)
            
        target_path = os.path.join(target_dir, "fleet_snapshot.json")
        tid = threading.get_native_id()
        uid = uuid.uuid4().hex
        tmp_path = os.path.join(target_dir, f"fleet_snapshot.{tid}.{uid}.tmp")

        with _write_lock:
            try:
                with open(tmp_path, 'w', encoding='utf-8') as f:
                    json.dump(payload, f, ensure_ascii=False)
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(tmp_path, target_path)
                return True
            except Exception as e:
                logging.error(f"Error saving snapshot: {e}")
                return False
            finally:
                if os.path.exists(tmp_path):
                    try:
                        os.unlink(tmp_path)
                    except:
                        pass

    def save_journal(self, csv_content: str, target_filename: str = "netcup_trade_journal.csv", target_user: str = "admin") -> bool:
        clean_user = str(target_user or "admin").strip().lower()
        if not re.match(r"^[a-z0-9_]{3,20}$", clean_user):
            logging.error(f"Invalid target_user for journal: {target_user!r}")
            return False

        test_dir = os.environ.get("_TEST_TARGET_DIR")
        if test_dir:
            if clean_user == "admin":
                target_dir = test_dir
            else:
                target_dir = os.path.join(test_dir, clean_user)
                os.makedirs(target_dir, exist_ok=True)
        else:
            base_dir = os.path.dirname(os.path.abspath(__file__))
            users_root = os.path.abspath(os.path.join(base_dir, "users"))
            target_dir = os.path.abspath(os.path.join(users_root, clean_user))
            if os.path.commonpath([users_root, target_dir]) != users_root or target_dir == users_root:
                logging.error(f"Path traversal blocked for journal target_user: {clean_user!r}")
                return False
            os.makedirs(target_dir, exist_ok=True)

        target_path = os.path.join(target_dir, target_filename)
        tid = threading.get_native_id()
        uid = uuid.uuid4().hex
        tmp_prefix = target_filename[:-4] if target_filename.endswith(".csv") else target_filename
        tmp_path = os.path.join(target_dir, f"{tmp_prefix}.{tid}.{uid}.tmp")

        with _write_lock:
            try:
                with open(tmp_path, 'w', encoding='utf-8', newline='') as f:
                    f.write(csv_content)
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(tmp_path, target_path)
                return True
            except Exception as e:
                logging.error(f"Error saving journal: {e}")
                return False
            finally:
                if os.path.exists(tmp_path):
                    try:
                        os.unlink(tmp_path)
                    except:
                        pass

    def do_PUT(self): self.send_json(405, {"error": "Method Not Allowed"})
    def do_DELETE(self): self.send_json(405, {"error": "Method Not Allowed"})
    def do_PATCH(self): self.send_json(405, {"error": "Method Not Allowed"})

def run_self_test():
    import http.client
    import time
    
    logging.info("Starting self-test...")
    with tempfile.TemporaryDirectory() as temp_dir:
        os.environ["TELEMETRY_BIND_HOST"] = "127.0.0.1"
        os.environ["TELEMETRY_BIND_PORT"] = "0"
        os.environ["_TEST_TARGET_DIR"] = temp_dir
        
        # Vorhandene Token-/Target-Env-Variablen (z. B. aus .env) für deterministischen Selbsttest isolieren
        for env_key in list(os.environ.keys()):
            if env_key == "TELEMETRY_SECRET_TOKEN" or env_key.startswith("TELEMETRY_SECRET_TOKEN_") or env_key == "TELEMETRY_TARGET_USER":
                os.environ.pop(env_key, None)

        # Test 1: Fail Closed (Token missing)
        global TOKEN_VALID
        TOKEN_VALID = False
        
        server = TelemetryHTTPServer(("127.0.0.1", 0), TelemetryRequestHandler)
        port = server.server_address[1]
        t = threading.Thread(target=server.serve_forever)
        t.start()
        
        try:
            conn = http.client.HTTPConnection("127.0.0.1", port)
            valid_payload = json.dumps({
                "schema_version": 1,
                "updated_at": datetime.now(timezone.utc).isoformat(),
                "accounts": {"acc1": {"account_id": "a", "currency": "USD", "equity": 1, "daily_buffer": 1, "max_dd_buffer": 1}}
            })
            
            conn.request("POST", "/api/telemetry/fleet", valid_payload, {"Content-Type": "application/json", "Authorization": "Bearer VALIDTOKEN_12345678901234567890123"})
            r = conn.getresponse()
            assert r.status == 503, f"Fail-Closed test failed (got {r.status})"
            r.read()
            
            # Setup for rest of tests
            os.environ["TELEMETRY_SECRET_TOKEN"] = "VALIDTOKEN_12345678901234567890123"
            TOKEN_VALID = True
            
            # Test 2: Auth Reject
            conn.request("POST", "/api/telemetry/fleet", valid_payload, {"Content-Type": "application/json", "Authorization": "Bearer BAD"})
            r = conn.getresponse()
            assert r.status == 401, f"Auth test failed (got {r.status})"
            r.read()

            # Test 3: Size limit
            huge_payload = " " * 70000
            conn.request("POST", "/api/telemetry/fleet", huge_payload, {"Content-Type": "application/json", "Authorization": "Bearer VALIDTOKEN_12345678901234567890123"})
            r = conn.getresponse()
            assert r.status == 413, f"Size limit test failed (got {r.status})"
            r.read()

            # Test 4: Schema Whitelist
            bad_payload = json.dumps({"schema_version": 1, "updated_at": datetime.now(timezone.utc).isoformat(), "accounts": {}, "bad_key": True})
            conn.request("POST", "/api/telemetry/fleet", bad_payload, {"Content-Type": "application/json", "Authorization": "Bearer VALIDTOKEN_12345678901234567890123"})
            r = conn.getresponse()
            assert r.status == 400, f"Whitelist test failed (got {r.status})"
            r.read()

            # Test 5: Replay / Timestamp
            old_ts = (datetime.now(timezone.utc).timestamp() - 600)
            old_payload = json.dumps({"schema_version": 1, "updated_at": datetime.fromtimestamp(old_ts, tz=timezone.utc).isoformat(), "accounts": {"a": {"account_id": "a", "currency": "USD", "equity": 1, "daily_buffer": 1, "max_dd_buffer": 1}}})
            conn.request("POST", "/api/telemetry/fleet", old_payload, {"Content-Type": "application/json", "Authorization": "Bearer VALIDTOKEN_12345678901234567890123"})
            r = conn.getresponse()
            assert r.status == 422, f"Timestamp test failed (got {r.status})"
            r.read()

            # Test 6: Success
            conn.request("POST", "/api/telemetry/fleet", valid_payload, {"Content-Type": "application/json", "Authorization": "Bearer VALIDTOKEN_12345678901234567890123"})
            r = conn.getresponse()
            assert r.status == 200, f"Success test failed (got {r.status})"
            r.read()
            assert os.path.exists(os.path.join(temp_dir, "fleet_snapshot.json")), "File not saved"

            # Test 7: Journal Schema- & Header-Validierung
            bad_journal_payload = json.dumps({
                "schema_version": 1,
                "updated_at": datetime.now(timezone.utc).isoformat(),
                "csv_content": "foo,bar\n1,2"
            })
            conn.request("POST", "/api/telemetry/journal", bad_journal_payload, {"Content-Type": "application/json", "Authorization": "Bearer VALIDTOKEN_12345678901234567890123"})
            r = conn.getresponse()
            assert r.status == 400, f"Journal header validation test failed (got {r.status})"
            r.read()

            # Test 8: Journal Atomare Speicherung
            valid_csv_content = "id,account_name,symbol,status\nT1,FTMO,EURUSD=X,OPEN\n"
            valid_journal_payload = json.dumps({
                "schema_version": 1,
                "updated_at": datetime.now(timezone.utc).isoformat(),
                "csv_content": valid_csv_content
            })
            conn.request("POST", "/api/telemetry/journal", valid_journal_payload, {"Content-Type": "application/json", "Authorization": "Bearer VALIDTOKEN_12345678901234567890123"})
            r = conn.getresponse()
            assert r.status == 200, f"Journal save test failed (got {r.status})"
            r.read()
            journal_target_path = os.path.join(temp_dir, "netcup_trade_journal.csv")
            assert os.path.exists(journal_target_path), "Journal file not saved"
            with open(journal_target_path, 'r', encoding='utf-8', newline='') as jf:
                assert jf.read() == valid_csv_content, "Journal content mismatch"
            
            # Test 9: Darwinex-Schema-Validierung
            base_acc = {"acc1": {"account_id": "a", "currency": "USD", "equity": 1, "daily_buffer": 1, "max_dd_buffer": 1}}
            invalid_dx_cases = [
                ("non_dict", "invalid_darwinex"),
                ("empty_dict", {}),
                ("missing_acc_keys", {"accounts": {"dw1": {"account_id": "DW_1", "currency": "EUR"}}}),
                ("unknown_sub_key", {
                    "accounts": {"dw1": {"account_id": "DW_1", "currency": "EUR", "equity": 1000, "daily_buffer": 50, "max_dd_buffer": 100}},
                    "unknown_field": True
                }),
                ("invalid_dx_timestamp", {
                    "updated_at": "not-a-timestamp",
                    "accounts": {"dw1": {"account_id": "DW_1", "currency": "EUR", "equity": 1000, "daily_buffer": 50, "max_dd_buffer": 100}}
                }),
                ("direct_missing_keys", {"account_id": "DW_1", "currency": "EUR"}),
            ]
            for case_name, bad_dx in invalid_dx_cases:
                bad_dx_payload = json.dumps({
                    "schema_version": 1,
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                    "accounts": base_acc,
                    "darwinex": bad_dx
                })
                conn.request("POST", "/api/telemetry/fleet", bad_dx_payload, {"Content-Type": "application/json", "Authorization": "Bearer VALIDTOKEN_12345678901234567890123"})
                r = conn.getresponse()
                assert r.status == 400, f"Darwinex validation test ({case_name}) failed (got {r.status})"
                r.read()

            # Test 10: Darwinex-Huckepack-Persistenzerfolg
            dx_null_payload = json.dumps({
                "schema_version": 1,
                "updated_at": datetime.now(timezone.utc).isoformat(),
                "accounts": base_acc,
                "darwinex": None
            })
            conn.request("POST", "/api/telemetry/fleet", dx_null_payload, {"Content-Type": "application/json", "Authorization": "Bearer VALIDTOKEN_12345678901234567890123"})
            r = conn.getresponse()
            assert r.status == 200, f"Darwinex null test failed (got {r.status})"
            r.read()

            dx_old_ts = datetime.fromtimestamp(datetime.now(timezone.utc).timestamp() - 600, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            dx_sub_snapshot = {
                "schema_version": 1,
                "updated_at": dx_old_ts,
                "node_origin": "netcup-gleis2",
                "stale": True,
                "accounts": {
                    "dw_zero": {
                        "account_id": "DW_ZERO_01",
                        "currency": "EUR",
                        "equity": 100000.0,
                        "daily_buffer": 2500.0,
                        "max_dd_buffer": 5000.0
                    }
                }
            }
            dx_valid_payload = json.dumps({
                "schema_version": 1,
                "updated_at": datetime.now(timezone.utc).isoformat(),
                "accounts": base_acc,
                "darwinex": dx_sub_snapshot
            })
            conn.request("POST", "/api/telemetry/fleet", dx_valid_payload, {"Content-Type": "application/json", "Authorization": "Bearer VALIDTOKEN_12345678901234567890123"})
            r = conn.getresponse()
            assert r.status == 200, f"Darwinex persistence test failed (got {r.status})"
            r.read()
            snapshot_target_path = os.path.join(temp_dir, "fleet_snapshot.json")
            assert os.path.exists(snapshot_target_path), "Fleet snapshot file not saved"
            with open(snapshot_target_path, 'r', encoding='utf-8') as sf:
                saved_snapshot = json.load(sf)
            assert saved_snapshot.get("darwinex") == dx_sub_snapshot, "Saved darwinex block mismatch"

            # Test 11: Darwinex-Journal-Telemetrie (source-Validierung & isolierte Speicherung)
            dx_journal_csv = "id,account_name,symbol,status\nDX1,DARWINEX_ZERO,XAUUSD,OPEN\n"
            for bad_source in ("unknown", 123):
                bad_source_payload = json.dumps({
                    "schema_version": 1,
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                    "csv_content": dx_journal_csv,
                    "source": bad_source
                })
                conn.request("POST", "/api/telemetry/journal", bad_source_payload, {"Content-Type": "application/json", "Authorization": "Bearer VALIDTOKEN_12345678901234567890123"})
                r = conn.getresponse()
                assert r.status == 400, f"Journal invalid source test ({bad_source!r}) failed (got {r.status})"
                r.read()

            dx_journal_payload = json.dumps({
                "schema_version": 1,
                "updated_at": datetime.now(timezone.utc).isoformat(),
                "csv_content": dx_journal_csv,
                "source": "darwinex"
            })
            conn.request("POST", "/api/telemetry/journal", dx_journal_payload, {"Content-Type": "application/json", "Authorization": "Bearer VALIDTOKEN_12345678901234567890123"})
            r = conn.getresponse()
            assert r.status == 200, f"Darwinex journal save test failed (got {r.status})"
            r.read()
            dx_journal_target_path = os.path.join(temp_dir, "netcup_darwinex_trade_journal.csv")
            assert os.path.exists(dx_journal_target_path), "Darwinex journal file not saved"
            with open(dx_journal_target_path, 'r', encoding='utf-8', newline='') as dxf:
                assert dxf.read() == dx_journal_csv, "Darwinex journal content mismatch"
            assert os.path.exists(journal_target_path), "Primary journal file missing after Darwinex save"
            with open(journal_target_path, 'r', encoding='utf-8', newline='') as jf:
                assert jf.read() == valid_csv_content, "Primary journal content altered by Darwinex save"

            # Test 12: Multi-Tenant-Token-Routing & Mandanten-Isolation
            with open(snapshot_target_path, 'r', encoding='utf-8') as sf:
                admin_snapshot_before = sf.read()
            with open(journal_target_path, 'r', encoding='utf-8', newline='') as jf:
                admin_journal_before = jf.read()

            os.environ["TELEMETRY_SECRET_TOKEN_MURLI"] = "MURLI_VALID_TOKEN_1234567890123456"
            os.environ["TELEMETRY_SECRET_TOKEN_SHORT"] = "too_short"
            try:
                conn.request("POST", "/api/telemetry/fleet", valid_payload, {"Content-Type": "application/json", "Authorization": "Bearer too_short"})
                r = conn.getresponse()
                assert r.status == 401, f"Short tenant token test failed (got {r.status})"
                r.read()

                murli_fleet_dict = {
                    "schema_version": 1,
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                    "node_origin": "netcup-murli",
                    "accounts": {
                        "murli_acc1": {
                            "account_id": "MURLI_01",
                            "currency": "EUR",
                            "equity": 25000.0,
                            "daily_buffer": 1000.0,
                            "max_dd_buffer": 2500.0
                        }
                    }
                }
                murli_fleet_payload = json.dumps(murli_fleet_dict)
                conn.request("POST", "/api/telemetry/fleet", murli_fleet_payload, {"Content-Type": "application/json", "Authorization": "Bearer MURLI_VALID_TOKEN_1234567890123456"})
                r = conn.getresponse()
                assert r.status == 200, f"Multi-tenant fleet test failed (got {r.status})"
                r.read()

                murli_snapshot_path = os.path.join(temp_dir, "murli", "fleet_snapshot.json")
                assert os.path.exists(murli_snapshot_path), "Murli fleet snapshot file not saved"
                with open(murli_snapshot_path, 'r', encoding='utf-8') as mf:
                    assert json.load(mf) == murli_fleet_dict, "Murli fleet snapshot content mismatch"
                with open(snapshot_target_path, 'r', encoding='utf-8') as sf:
                    assert sf.read() == admin_snapshot_before, "Admin fleet snapshot altered by tenant write"

                murli_journal_csv = "id,account_name,symbol,status\nM1,MURLI_ACC,GBPUSD=X,OPEN\n"
                murli_journal_payload = json.dumps({
                    "schema_version": 1,
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                    "csv_content": murli_journal_csv
                })
                conn.request("POST", "/api/telemetry/journal", murli_journal_payload, {"Content-Type": "application/json", "Authorization": "Bearer MURLI_VALID_TOKEN_1234567890123456"})
                r = conn.getresponse()
                assert r.status == 200, f"Multi-tenant journal test failed (got {r.status})"
                r.read()

                murli_journal_path = os.path.join(temp_dir, "murli", "netcup_trade_journal.csv")
                assert os.path.exists(murli_journal_path), "Murli journal file not saved"
                with open(murli_journal_path, 'r', encoding='utf-8', newline='') as mjf:
                    assert mjf.read() == murli_journal_csv, "Murli journal content mismatch"
                with open(journal_target_path, 'r', encoding='utf-8', newline='') as jf:
                    assert jf.read() == admin_journal_before, "Admin journal altered by tenant write"
            finally:
                os.environ.pop("TELEMETRY_SECRET_TOKEN_MURLI", None)
                os.environ.pop("TELEMETRY_SECRET_TOKEN_SHORT", None)

            logging.info("All self-tests passed successfully.")
            sys.exit(0)
        except Exception as e:
            logging.error(f"Self-test failed: {e}")
            sys.exit(1)
        finally:
            server.shutdown()
            t.join()

if __name__ == '__main__':
    load_environment()
    
    if "--self-test" in sys.argv:
        run_self_test()
    
    if _has_valid_tokens():
        TOKEN_VALID = True
    else:
        logging.critical("CRITICAL: No valid TELEMETRY_SECRET_TOKEN or TELEMETRY_SECRET_TOKEN_<USER> (>= 32 chars) configured. POST requests will be rejected with 503.")

    host = os.environ.get("TELEMETRY_BIND_HOST", "127.0.0.1")
    port = int(os.environ.get("TELEMETRY_BIND_PORT", "8502"))
    
    server = TelemetryHTTPServer((host, port), TelemetryRequestHandler)
    
    def shutdown(signum, frame):
        logging.info("Received termination signal, shutting down gracefuly...")
        threading.Thread(target=server.shutdown).start()
    
    signal.signal(signal.SIGINT, shutdown)
    signal.signal(signal.SIGTERM, shutdown)
    
    logging.info(f"Telemetry receiver starting on {host}:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    logging.info("Server stopped.")