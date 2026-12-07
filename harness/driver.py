#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Automated Sync Consistency & Overhead Test Driver (Round-2 Isolated Edition)
Manuscript ID: JACOST-1683

Fixes & Enhancements Addressing Round-2 Peer Review:
  1. [R1-1] Connection reset explicitly configures Toxiproxy reset_peer with
            toxicity=1.0, stream="downstream", timeout=0 ms (matching Req=0.00).
  2. [R1-2] Eliminates retry double-counting under Repeated disconnection and
            reports strict network_retry (re-attempts after initial attempt, i>0),
            failed_attempts, and application-level dependency_retry (S3) separately.
  3. [R1-3] Verifies protocol-level FFW UUID idempotence in S8 by asserting zero
            false conflict entries in the upload JSON response.
  4. [R1-4] Supports clean per-condition DB reset (--reset-db) so S10 incremental
            download payload size (~348 KB) is identical across all 5 conditions,
            eliminating execution-order confounding.
  5. [R1-6] Verifies client-pull payload delivery (I9) on S0 and S3 in-band when
            proxy download succeeds, and via post-recovery direct pull (:8000)
            when Connection reset severs all proxy responses (recording
            in_band_delivered=0 vs post_recovery_delivered=1 explicitly).
"""

import argparse, csv, json, os, subprocess, sys, time, uuid, datetime
import requests
import mysql.connector

API_DIRECT    = "http://127.0.0.1:8000/api"
API_VIA_PROXY = "http://127.0.0.1:21000/api"
TOXIPROXY_API = "http://127.0.0.1:8474"
PROXY_NAME    = "p5m"
DEVICE_ID     = "EXP-DEVICE-01"
DB = dict(
    host=os.environ.get("P5M_DB_HOST", "127.0.0.1"),
    port=int(os.environ.get("P5M_DB_PORT", "3306")),
    database=os.environ.get("P5M_DB_NAME", "db_p5m_app"),
    user=os.environ.get("P5M_DB_USER", "root"),
    password=os.environ.get("P5M_DB_PASSWORD", ""),
)

PHP_EXE       = os.environ.get("P5M_PHP_EXE", "php")
LARAVEL_DIR   = os.environ.get("P5M_LARAVEL_DIR", os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "laravel-app")))
CONFIG_JSON   = os.path.join(LARAVEL_DIR, "storage", "app", "experiment_config.json")

SESSION       = 1
MAX_ATTEMPTS  = 5
BACKOFF       = 0.3

CONDITIONS = [
    "Normal",
    "High latency",
    "Connection reset",
    "Repeated disconnection",
    "Packet loss",
]
SCENARIOS = ["S0", "S1", "S2", "S3", "S4", "S5", "S6", "S7", "S8", "S9", "S10"]
COND_IDX  = {c: i for i, c in enumerate(CONDITIONS)}


def now_iso():
    return datetime.datetime.now().strftime("%Y-%m-%dT%H:%M:%S")


def date_key(cond, scn_idx, run, bump=0, session_override=None):
    sess = SESSION if session_override is None else session_override
    base = datetime.date(2030, 1, 1)
    cell = (sess * len(CONDITIONS) + COND_IDX.get(cond, 0)) * 20000
    offset = cell + scn_idx * 1000 + run + bump
    return (base + datetime.timedelta(days=offset)).strftime("%Y-%m-%d")


def meeting_code_for(cond, scn_idx, run, session_override=None):
    prefix = "SMK" if session_override is not None else f"E{COND_IDX.get(cond, 0)}"
    return f"{prefix}{scn_idx}{run:04d}"[:30]


def find_token(j):
    keys = ("token", "access_token", "plainTextToken", "api_token")
    def walk(o):
        if isinstance(o, dict):
            for k, v in o.items():
                if k in keys and isinstance(v, str) and v:
                    return v
                r = walk(v)
                if r:
                    return r
        elif isinstance(o, list):
            for v in o:
                r = walk(v)
                if r:
                    return r
        return None
    return walk(j)


# ---------------- Toxiproxy Control ----------------
def ensure_proxy_exists():
    try:
        r = requests.get(f"{TOXIPROXY_API}/proxies/{PROXY_NAME}", timeout=5)
        if r.status_code == 404:
            cr = requests.post(
                f"{TOXIPROXY_API}/proxies",
                json={
                    "name": PROXY_NAME,
                    "listen": "127.0.0.1:21000",
                    "upstream": "127.0.0.1:8000",
                    "enabled": True,
                },
                timeout=5,
            )
            cr.raise_for_status()
    except Exception as e:
        raise RuntimeError(f"Failed to configure Toxiproxy '{PROXY_NAME}': {e}")


def toxi_clear():
    try:
        toks = requests.get(f"{TOXIPROXY_API}/proxies/{PROXY_NAME}/toxics", timeout=5).json()
        for t in toks:
            requests.delete(f"{TOXIPROXY_API}/proxies/{PROXY_NAME}/toxics/{t['name']}", timeout=5)
    except Exception as e:
        print(f"  (warn) toxi_clear failed: {e}")


def toxi_enable(enabled=True):
    try:
        requests.post(f"{TOXIPROXY_API}/proxies/{PROXY_NAME}", json={"enabled": enabled}, timeout=5)
    except Exception as e:
        print(f"  (warn) toxi_enable({enabled}) failed: {e}")


def set_condition(cond):
    ensure_proxy_exists()
    toxi_clear()
    toxi_enable(True)
    if cond == "High latency":
        r = requests.post(
            f"{TOXIPROXY_API}/proxies/{PROXY_NAME}/toxics",
            json={"name": "lat", "type": "latency", "stream": "downstream", "toxicity": 1.0,
                  "attributes": {"latency": 500, "jitter": 100}},
            timeout=5,
        )
        r.raise_for_status()
    elif cond == "Connection reset":
        # Explicit stream = "downstream", toxicity = 1.0, timeout = 0 ms:
        # Upstream HTTP request reaches Laravel and commits atomically (logged in SyncLog),
        # then Toxiproxy terminates the downstream HTTP response with TCP RST!
        r = requests.post(
            f"{TOXIPROXY_API}/proxies/{PROXY_NAME}/toxics",
            json={"name": "rst", "type": "reset_peer", "stream": "downstream", "toxicity": 1.0,
                  "attributes": {"timeout": 0}},
            timeout=5,
        )
        r.raise_for_status()


def reset_and_seed_database():
    """Reset MySQL schema and seed deterministic initial state before each condition."""
    print("  [DB Reset] Running migrate:fresh + ExperimentSeeder...")
    r1 = subprocess.run(
        [PHP_EXE, "artisan", "migrate:fresh", "--force"],
        cwd=LARAVEL_DIR, capture_output=True, text=True, check=True
    )
    r2 = subprocess.run(
        [PHP_EXE, "artisan", "db:seed", "--class=ExperimentSeeder", "--force"],
        cwd=LARAVEL_DIR, capture_output=True, text=True, check=True
    )
    print("  [DB Reset] Clean state ready.")


def export_sync_logs(out_csv_path, condition_label):
    conn = mysql.connector.connect(**DB)
    cur = conn.cursor(dictionary=True)
    cur.execute("""
        SELECT id, user_id, device_id, sync_type, entity_type, records_count,
               success, error_message, duration_ms, conflict_skipped_count,
               conflict_uuids, created_at
        FROM sync_logs
        WHERE device_id = %s
        ORDER BY id ASC
    """, (DEVICE_ID,))
    rows = cur.fetchall()
    cur.close()
    conn.close()
    if not rows:
        return 0
    fieldnames = ["condition"] + list(rows[0].keys())
    with open(out_csv_path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames)
        w.writeheader()
        for r in rows:
            r_out = {"condition": condition_label}
            for k, v in r.items():
                r_out[k] = str(v) if isinstance(v, (datetime.datetime, datetime.date)) else v
            w.writerow(r_out)
    return len(rows)


# ---------------- HTTP Sync Operations ----------------
class Metrics:
    def __init__(self):
        self.duration_ms = 0
        self.requests = 0
        self.payload_bytes = 0
        self.network_retry = 0
        self.failed_attempts = 0
        self.dependency_retry = 0


def login(nip, password):
    r = requests.post(
        f"{API_DIRECT}/auth/login",
        json={"nip": nip, "password": password, "device_id": DEVICE_ID},
        headers={"Accept": "application/json"},
        timeout=15,
    )
    r.raise_for_status()
    tok = find_token(r.json())
    if not tok:
        raise RuntimeError("Token missing in login response: " + r.text[:400])
    return tok


def _backoff(i):
    if i < MAX_ATTEMPTS - 1:
        time.sleep(min(BACKOFF * (i + 1), 1.0))


def do_upload(token, payload, m, cond):
    headers = {
        "Authorization": f"Bearer {token}",
        "X-Device-Id": DEVICE_ID,
        "Accept": "application/json",
        "Content-Type": "application/json",
    }
    body = json.dumps(payload)
    m.payload_bytes += len(body.encode())
    max_attempts = 1 if cond == "Normal" else MAX_ATTEMPTS
    op_t0 = time.monotonic()
    last_resp = None
    for i in range(max_attempts):
        if i > 0:
            m.network_retry += 1
        drop = (cond == "Repeated disconnection" and i == 0)
        if drop:
            toxi_enable(False)
        try:
            resp = requests.post(f"{API_VIA_PROXY}/sync/upload", data=body, headers=headers, timeout=20)
            m.requests += 1
            last_resp = resp
            if resp.status_code < 500 and not drop:
                break
            if resp.status_code >= 500:
                m.failed_attempts += 1
        except Exception:
            m.failed_attempts += 1
        finally:
            if drop:
                toxi_enable(True)  # Re-enable proxy WITHOUT double-counting m.network_retry!
        _backoff(i)
    m.duration_ms += int((time.monotonic() - op_t0) * 1000)
    return last_resp


def do_download(token, m, cond="Normal", last_synced_at=None):
    headers = {
        "Authorization": f"Bearer {token}",
        "X-Device-Id": DEVICE_ID,
        "Accept": "application/json",
    }
    params = {"last_synced_at": last_synced_at} if last_synced_at else None
    max_attempts = 1 if cond == "Normal" else MAX_ATTEMPTS
    op_t0 = time.monotonic()
    resp = None
    for i in range(max_attempts):
        if i > 0:
            m.network_retry += 1
        try:
            r = requests.get(f"{API_VIA_PROXY}/sync/download", headers=headers, params=params, timeout=20)
            m.requests += 1
            m.payload_bytes += len(r.content)
            resp = r
            if r.status_code < 500:
                break
            m.failed_attempts += 1
        except Exception:
            m.failed_attempts += 1
        _backoff(i)
    m.duration_ms += int((time.monotonic() - op_t0) * 1000)
    return resp


def direct_download_check(token, last_synced_at="2000-01-01 00:00:00"):
    """Out-of-band post-recovery pull verification against API_DIRECT (:8000)."""
    try:
        return requests.get(
            f"{API_DIRECT}/sync/download",
            headers={"Authorization": f"Bearer {token}", "X-Device-Id": "EXP-VERIFY-DIRECT", "Accept": "application/json"},
            params={"last_synced_at": last_synced_at} if last_synced_at else None,
            timeout=20,
        )
    except Exception:
        return None


# ---------------- Payload Builders ----------------
def meeting(cfg, mt_id, op_id, dkey, code, status="closed"):
    return {
        "uuid": str(uuid.uuid4()),
        "meeting_code": code,
        "meeting_type_id": mt_id,
        "operator_id": op_id,
        "topic": "Uji",
        "speaker": "Uji",
        "pic_id": None,
        "shift": "pagi",
        "meeting_date": dkey,
        "location": "Lokasi Uji",
        "started_at": now_iso(),
        "status": status,
        "closed_at": now_iso() if status == "closed" else None,
    }


def ffw(user_id, dkey, method="self", filled_by=None):
    return {
        "uuid": str(uuid.uuid4()),
        "user_id": user_id,
        "declaration_date": dkey,
        "sleep_hours": 7,
        "is_fit": True,
        "took_medication": False,
        "is_fasting": False,
        "declared_at": now_iso(),
        "fill_method": method,
        "filled_by_operator_id": filled_by,
    }


def attendance(meeting_uuid, user_id, op_id, snap_fit=True):
    return {
        "uuid": str(uuid.uuid4()),
        "meeting_uuid": meeting_uuid,
        "user_id": user_id,
        "is_fit_snapshot": snap_fit,
        "sleep_hours_snapshot": 7,
        "took_medication_snapshot": False,
        "is_fasting_snapshot": False,
        "attended_at": now_iso(),
        "ffw_filled_on_site": False,
        "created_by_operator_id": op_id,
    }


def empty():
    return {"device_id": DEVICE_ID, "meetings": [], "ffw_declarations": [], "attendances": []}


# ---------------- Payload & SQL Invariant Verification ----------------
def db_conn():
    return mysql.connector.connect(**DB)


def check_no_rows(sql, params=()):
    conn = db_conn(); cur = conn.cursor()
    cur.execute(sql, params); rows = cur.fetchall(); cur.close(); conn.close()
    return len(rows) == 0, len(rows)


def scalar(sql, params=()):
    conn = db_conn(); cur = conn.cursor()
    cur.execute(sql, params); n = cur.fetchone()[0]; cur.close(); conn.close()
    return n


def db_execute(sql, params=()):
    conn = db_conn(); cur = conn.cursor()
    cur.execute(sql, params); conn.commit(); n = cur.rowcount; cur.close(); conn.close()
    return n


def deleted_in_payload(resp, uuid_val):
    if resp is None:
        return False
    try:
        j = resp.json()
    except Exception:
        return False
    found = []
    def walk(node, in_deleted=False):
        if isinstance(node, dict):
            for k, v in node.items():
                walk(v, in_deleted or ("delete" in str(k).lower()))
        elif isinstance(node, list):
            for x in node:
                walk(x, in_deleted)
        elif in_deleted and isinstance(node, str) and node == uuid_val:
            found.append(1)
    walk(j)
    return len(found) > 0


def uuid_in_active_payload(resp, uuid_val):
    """True when uuid_val appears in the active (non-deleted) section of a download JSON payload."""
    if resp is None:
        return False
    try:
        j = resp.json()
    except Exception:
        return False
    found = []
    def walk(node, in_deleted=False):
        if isinstance(node, dict):
            if not in_deleted and node.get("uuid") == uuid_val:
                found.append(1)
            for k, v in node.items():
                walk(v, in_deleted or ("delete" in str(k).lower()))
        elif isinstance(node, list):
            for x in node:
                walk(x, in_deleted)
    walk(j)
    return len(found) > 0


def has_conflict_uuid(upload_resp, entity_key, target_uuid):
    """Checks whether upload_resp JSON flagged target_uuid as a conflict."""
    if upload_resp is None:
        return False
    try:
        j = upload_resp.json()
        data = j.get("data", j)
        conflicts = data.get("conflicts", {})
        items = conflicts.get(entity_key, [])
        return any(isinstance(x, dict) and x.get("uuid") == target_uuid for x in items)
    except Exception:
        return False


def present_uuid(table, uuid_val):
    return scalar(f"SELECT COUNT(*) FROM {table} WHERE uuid=%s AND deleted_at IS NULL", (uuid_val,)) == 1


def count_ffw_pair(user_id, date):
    return scalar("SELECT COUNT(*) FROM ffw_declarations WHERE user_id=%s AND declaration_date=%s AND deleted_at IS NULL", (user_id, date))


def count_att_for_meeting(meeting_uuid):
    return scalar(
        "SELECT COUNT(*) FROM attendances a JOIN meetings m ON a.meeting_id=m.id "
        "WHERE m.uuid=%s AND a.deleted_at IS NULL AND m.deleted_at IS NULL",
        (meeting_uuid,),
    )


def invariants_for(scn, ctx):
    viol = 0
    for table, uu in ctx.get("present", []):
        if not present_uuid(table, uu):
            viol += 1
    if ctx.get("present_ffw_pair"):
        if count_ffw_pair(*ctx["present_ffw_pair"]) < 1:
            viol += 1
    if ctx.get("present_att_meeting"):
        if count_att_for_meeting(ctx["present_att_meeting"]) < 1:
            viol += 1
    viol += ctx.get("extra_viol", 0)

    if scn == "S1":
        _, n = check_no_rows("SELECT user_id,declaration_date,COUNT(*) c FROM ffw_declarations WHERE deleted_at IS NULL GROUP BY user_id,declaration_date HAVING c>1"); viol += n
    elif scn == "S2":
        _, n = check_no_rows("SELECT meeting_id,user_id,COUNT(*) c FROM attendances WHERE deleted_at IS NULL GROUP BY meeting_id,user_id HAVING c>1"); viol += n
    elif scn == "S6":
        _, n = check_no_rows("SELECT meeting_code,COUNT(*) c FROM meetings WHERE deleted_at IS NULL GROUP BY meeting_code HAVING c>1"); viol += n
    elif scn == "S5" and ctx.get("meeting_uuid"):
        _, n = check_no_rows("SELECT uuid,status FROM meetings WHERE uuid=%s AND status<>'closed'", (ctx["meeting_uuid"],)); viol += n
    elif scn == "S4" and ctx.get("meeting_uuid") and ctx.get("owner_id"):
        _, n = check_no_rows("SELECT uuid FROM meetings WHERE uuid=%s AND operator_id<>%s", (ctx["meeting_uuid"], ctx["owner_id"])); viol += n
    elif scn == "S7":
        _, n = check_no_rows(
            "SELECT a.uuid FROM attendances a JOIN meetings m ON a.meeting_id=m.id "
            "LEFT JOIN ffw_declarations f ON a.ffw_declaration_id=f.id "
            "WHERE a.deleted_at IS NULL AND a.ffw_declaration_id IS NOT NULL AND "
            "(f.id IS NULL OR a.is_fit_snapshot<>f.is_fit OR a.sleep_hours_snapshot<>f.sleep_hours "
            "OR a.took_medication_snapshot<>f.took_medication OR a.is_fasting_snapshot<>f.is_fasting)"
        ); viol += n
    elif scn == "S9" and ctx.get("meeting_uuid") and ctx.get("expected_owner"):
        _, n = check_no_rows("SELECT uuid FROM meetings WHERE uuid=%s AND operator_id<>%s", (ctx["meeting_uuid"], ctx["expected_owner"])); viol += n
    elif scn == "S10":
        pass
    else:
        _, n1 = check_no_rows("SELECT user_id,declaration_date,COUNT(*) c FROM ffw_declarations WHERE deleted_at IS NULL GROUP BY user_id,declaration_date HAVING c>1")
        _, n2 = check_no_rows("SELECT meeting_id,user_id,COUNT(*) c FROM attendances WHERE deleted_at IS NULL GROUP BY meeting_id,user_id HAVING c>1")
        viol += n1 + n2

    return (viol == 0), viol


# ---------------- Scenario Runners ----------------
def run_scenario(scn, run, cfg, tok_op1, tok_op2, cond, session_override=None):
    m = Metrics()
    scn_idx = SCENARIOS.index(scn)
    dkey = date_key(cond, scn_idx, run, session_override=session_override)
    mt_id = cfg["meeting_types"]["ST"]
    op1 = cfg["operator_1"]["id"]
    op2 = cfg["operator_2"]["id"]
    u1 = cfg["participants"][0]["id"]
    ctx = {}
    code = meeting_code_for(cond, scn_idx, run, session_override=session_override)
    in_band_delivered = 0
    post_recovery_delivered = 0

    if scn == "S0":
        since_ts = (datetime.datetime.now() - datetime.timedelta(seconds=5)).strftime("%Y-%m-%d %H:%M:%S")
        mtg = meeting(cfg, mt_id, op1, dkey, code)
        ffw_rec = ffw(u1, dkey)
        att_rec = attendance(mtg["uuid"], u1, op1)
        p = empty(); p["meetings"] = [mtg]; p["ffw_declarations"] = [ffw_rec]; p["attendances"] = [att_rec]
        do_upload(tok_op1, p, m, cond)
        dresp = do_download(tok_op1, m, cond, last_synced_at=since_ts)
        ctx["present"] = [
            ("meetings", mtg["uuid"]),
            ("ffw_declarations", ffw_rec["uuid"]),
            ("attendances", att_rec["uuid"]),
        ]
        if dresp is not None and dresp.status_code < 500:
            if (
                uuid_in_active_payload(dresp, mtg["uuid"])
                and uuid_in_active_payload(dresp, ffw_rec["uuid"])
                and uuid_in_active_payload(dresp, att_rec["uuid"])
            ):
                in_band_delivered = 1
                post_recovery_delivered = 1
            else:
                ctx["extra_viol"] = ctx.get("extra_viol", 0) + 1
        else:
            vresp = direct_download_check(tok_op1, last_synced_at=since_ts)
            if (
                uuid_in_active_payload(vresp, mtg["uuid"])
                and uuid_in_active_payload(vresp, ffw_rec["uuid"])
                and uuid_in_active_payload(vresp, att_rec["uuid"])
            ):
                post_recovery_delivered = 1
            else:
                ctx["extra_viol"] = ctx.get("extra_viol", 0) + 1

    elif scn == "S1":
        p1 = empty(); p1["ffw_declarations"] = [ffw(u1, dkey, "self")]
        do_upload(tok_op1, p1, m, cond)
        p2 = empty(); p2["ffw_declarations"] = [ffw(u1, dkey, "on_site", op1)]
        do_upload(tok_op1, p2, m, cond)
        dresp = do_download(tok_op1, m, cond)
        if dresp is not None and dresp.status_code < 500:
            in_band_delivered = 1
        ctx["present_ffw_pair"] = (u1, dkey)

    elif scn == "S2":
        mtg = meeting(cfg, mt_id, op1, dkey, code)
        do_upload(tok_op1, {**empty(), "meetings": [mtg]}, m, cond)
        do_upload(tok_op1, {**empty(), "attendances": [attendance(mtg["uuid"], u1, op1)]}, m, cond)
        do_upload(tok_op1, {**empty(), "attendances": [attendance(mtg["uuid"], u1, op1)]}, m, cond)
        dresp = do_download(tok_op1, m, cond)
        if dresp is not None and dresp.status_code < 500:
            in_band_delivered = 1
        ctx["present"] = [("meetings", mtg["uuid"])]
        ctx["present_att_meeting"] = mtg["uuid"]

    elif scn == "S3":
        since_ts = (datetime.datetime.now() - datetime.timedelta(seconds=5)).strftime("%Y-%m-%d %H:%M:%S")
        mtg = meeting(cfg, mt_id, op1, dkey, code)
        att_child = attendance(mtg["uuid"], u1, op1)
        do_upload(tok_op1, {**empty(), "attendances": [att_child]}, m, cond)
        m.dependency_retry += 1  # Tracked separately from m.network_retry!
        do_upload(tok_op1, {**empty(), "meetings": [mtg]}, m, cond)
        do_upload(tok_op1, {**empty(), "attendances": [att_child]}, m, cond)
        dresp = do_download(tok_op1, m, cond, last_synced_at=since_ts)
        ctx["present"] = [("meetings", mtg["uuid"])]
        ctx["present_att_meeting"] = mtg["uuid"]
        if dresp is not None and dresp.status_code < 500:
            if uuid_in_active_payload(dresp, mtg["uuid"]) and uuid_in_active_payload(dresp, att_child["uuid"]):
                in_band_delivered = 1
                post_recovery_delivered = 1
            else:
                ctx["extra_viol"] = ctx.get("extra_viol", 0) + 1
        else:
            vresp = direct_download_check(tok_op1, last_synced_at=since_ts)
            if uuid_in_active_payload(vresp, mtg["uuid"]) and uuid_in_active_payload(vresp, att_child["uuid"]):
                post_recovery_delivered = 1
            else:
                ctx["extra_viol"] = ctx.get("extra_viol", 0) + 1

    elif scn == "S4":
        mtg = meeting(cfg, mt_id, op1, dkey, code)
        do_upload(tok_op1, {**empty(), "meetings": [mtg]}, m, cond)
        upd = dict(mtg); upd["topic"] = "Diubah non owner"
        do_upload(tok_op2, {**empty(), "meetings": [upd]}, m, cond)
        dresp = do_download(tok_op1, m, cond)
        if dresp is not None and dresp.status_code < 500:
            in_band_delivered = 1
        ctx = {"meeting_uuid": mtg["uuid"], "owner_id": op1, "present": [("meetings", mtg["uuid"])]}

    elif scn == "S5":
        mtg = meeting(cfg, mt_id, op1, dkey, code, status="closed")
        do_upload(tok_op1, {**empty(), "meetings": [mtg]}, m, cond)
        roll = dict(mtg); roll["status"] = "active"; roll["closed_at"] = None
        do_upload(tok_op1, {**empty(), "meetings": [roll]}, m, cond)
        dresp = do_download(tok_op1, m, cond)
        if dresp is not None and dresp.status_code < 500:
            in_band_delivered = 1
        ctx = {"meeting_uuid": mtg["uuid"], "present": [("meetings", mtg["uuid"])]}

    elif scn == "S6":
        m1 = meeting(cfg, mt_id, op1, dkey, code)
        m2 = meeting(cfg, mt_id, op1, date_key(cond, scn_idx, run, bump=100, session_override=session_override), code)
        do_upload(tok_op1, {**empty(), "meetings": [m1, m2]}, m, cond)
        dresp = do_download(tok_op1, m, cond)
        if dresp is not None and dresp.status_code < 500:
            in_band_delivered = 1
        ctx["present"] = [("meetings", m1["uuid"]), ("meetings", m2["uuid"])]

    elif scn == "S7":
        do_upload(tok_op1, {**empty(), "ffw_declarations": [ffw(u1, dkey, "self")]}, m, cond)
        mtg = meeting(cfg, mt_id, op1, dkey, code)
        do_upload(tok_op1, {**empty(), "meetings": [mtg]}, m, cond)
        att = attendance(mtg["uuid"], u1, op1, snap_fit=False)
        do_upload(tok_op1, {**empty(), "attendances": [att]}, m, cond)
        dresp = do_download(tok_op1, m, cond)
        if dresp is not None and dresp.status_code < 500:
            in_band_delivered = 1
        ctx["present"] = [("attendances", att["uuid"])]

    elif scn == "S8":
        mtg = meeting(cfg, mt_id, op1, dkey, code)
        ffw_rec = ffw(u1, dkey)
        att_rec = attendance(mtg["uuid"], u1, op1)
        p = {**empty(), "meetings": [mtg], "ffw_declarations": [ffw_rec], "attendances": [att_rec]}
        do_upload(tok_op1, p, m, cond)
        resp_replay = do_upload(tok_op1, p, m, cond)
        dresp = do_download(tok_op1, m, cond)
        if dresp is not None and dresp.status_code < 500:
            in_band_delivered = 1
        extra = 0
        # [R1-3] Protocol-level check: replay of identical FFW UUID must NOT return a conflict!
        if resp_replay is not None and resp_replay.status_code == 200:
            if has_conflict_uuid(resp_replay, "ffw_declarations", ffw_rec["uuid"]):
                extra += 1
        else:
            # Under Connection reset (resp_replay is None), check SyncLog for zero conflicts on replay!
            bad_conflicts = scalar(
                "SELECT COUNT(*) FROM sync_logs WHERE sync_type='upload' AND conflict_uuids LIKE %s",
                (f"%{ffw_rec['uuid']}%",),
            )
            if bad_conflicts > 0:
                extra += 1
        ctx["present"] = [
            ("meetings", mtg["uuid"]),
            ("ffw_declarations", ffw_rec["uuid"]),
            ("attendances", att_rec["uuid"]),
        ]
        ctx["extra_viol"] = extra

    elif scn == "S9":
        mtg = meeting(cfg, mt_id, op1, dkey, code)
        do_upload(tok_op2, {**empty(), "meetings": [mtg]}, m, cond)
        dresp = do_download(tok_op2, m, cond)
        if dresp is not None and dresp.status_code < 500:
            in_band_delivered = 1
        ctx = {"meeting_uuid": mtg["uuid"], "expected_owner": op2, "present": [("meetings", mtg["uuid"])]}

    elif scn == "S10":
        mtg = meeting(cfg, mt_id, op1, dkey, code)
        do_upload(tok_op1, {**empty(), "meetings": [mtg]}, m, cond)
        db_execute("UPDATE meetings SET deleted_at=NOW() WHERE uuid=%s", (mtg["uuid"],))
        dresp = do_download(tok_op1, m, cond, last_synced_at="2000-01-01 00:00:00")
        extra = 0
        if scalar("SELECT COUNT(*) FROM meetings WHERE uuid=%s AND deleted_at IS NOT NULL", (mtg["uuid"],)) != 1:
            extra += 1
        if dresp is not None and dresp.status_code < 500:
            in_band_delivered = 1
            if not deleted_in_payload(dresp, mtg["uuid"]):
                extra += 1
            post_recovery_delivered = 1
        else:
            vresp = direct_download_check(tok_op1, last_synced_at="2000-01-01 00:00:00")
            if deleted_in_payload(vresp, mtg["uuid"]):
                post_recovery_delivered = 1
            else:
                extra += 1
        ctx = {"extra_viol": extra}

    time.sleep(0.15)
    passed, viol = invariants_for(scn, ctx)
    return dict(
        condition=cond,
        scenario=scn,
        run=run,
        passed=1 if passed else 0,
        violation_count=viol,
        duration_ms=m.duration_ms,
        network_retry=m.network_retry,
        dependency_retry=m.dependency_retry,
        failed_attempts=m.failed_attempts,
        payload_bytes=m.payload_bytes,
        request_api=m.requests,
        in_band_delivered=in_band_delivered,
        post_recovery_delivered=post_recovery_delivered,
    )


def load_cfg():
    with open(CONFIG_JSON, "r", encoding="utf-8") as f:
        return json.load(f)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--smoke", action="store_true")
    ap.add_argument("--all-non-clumsy", action="store_true")
    ap.add_argument("--condition", default=None)
    ap.add_argument("--scenario", default=None)
    ap.add_argument("--runs", type=int, default=30)
    ap.add_argument("--reset-db", action="store_true", help="Reset & re-seed DB before each condition")
    ap.add_argument("--out", default="results.csv")
    ap.add_argument("--synclog-out", default=None)
    args = ap.parse_args()

    ensure_proxy_exists()

    if args.smoke:
        reset_and_seed_database()
        cfg = load_cfg()
        tok1 = login(cfg["operator_1"]["nip"], cfg["password"])
        tok2 = login(cfg["operator_2"]["nip"], cfg["password"])
        set_condition("Normal")
        for s_test in ["S0", "S3", "S8", "S10"]:
            row = run_scenario(s_test, 1, cfg, tok1, tok2, "Normal", session_override=9)
            print(f"Smoke {s_test}:", row)
        toxi_clear()
        return

    if args.all_non_clumsy:
        conditions = ["Normal", "High latency", "Connection reset", "Repeated disconnection"]
    elif args.condition:
        conditions = [args.condition]
    else:
        conditions = ["Normal"]

    scenarios = [args.scenario] if args.scenario else SCENARIOS
    rows = []

    for cond in conditions:
        print(f"\n=======================================================")
        print(f"[{now_iso()}] STARTING CONDITION: {cond}")
        print(f"=======================================================")
        if args.reset_db:
            reset_and_seed_database()
        cfg = load_cfg()
        tok1 = login(cfg["operator_1"]["nip"], cfg["password"])
        tok2 = login(cfg["operator_2"]["nip"], cfg["password"])
        # Warm-up lightweight download over direct API so N=1 Normal is never hit by cold framework boot
        direct_download_check(tok1, last_synced_at=None)

        set_condition(cond)
        cond_t0 = time.monotonic()
        for scn in scenarios:
            scn_pass = 0
            scn_durs = []
            for run in range(1, args.runs + 1):
                try:
                    row = run_scenario(scn, run, cfg, tok1, tok2, cond)
                except Exception as e:
                    row = dict(
                        condition=cond, scenario=scn, run=run, passed=0, violation_count=-1,
                        duration_ms=0, network_retry=0, dependency_retry=0, failed_attempts=0,
                        payload_bytes=0, request_api=0, in_band_delivered=0, post_recovery_delivered=0,
                    )
                    print(f"  [ERROR] {scn} run {run}: {e}", flush=True)
                rows.append(row)
                scn_pass += row["passed"]
                scn_durs.append(row["duration_ms"])
            mean_d = sum(scn_durs) / max(1, len(scn_durs))
            last_r = rows[-1]
            print(
                f"  [{now_iso()}] {cond:22s} | {scn:3s} | pass={scn_pass}/{args.runs} "
                f"| mean_dur={mean_d:7.1f} ms | net_retry={last_r['network_retry']} "
                f"| dep_retry={last_r['dependency_retry']} | bytes={last_r['payload_bytes']} "
                f"| req={last_r['request_api']}",
                flush=True,
            )
        toxi_clear()
        toxi_enable(True)
        elapsed_s = time.monotonic() - cond_t0
        print(f"[{now_iso()}] FINISHED {cond} in {elapsed_s:.1f}s", flush=True)

        if args.synclog_out:
            base, ext = os.path.splitext(args.synclog_out)
            slug = cond.lower().replace(" ", "_")
            out_log = f"{base}_{slug}{ext}" if len(conditions) > 1 else args.synclog_out
            n_logs = export_sync_logs(out_log, cond)
            print(f"  [SyncLog Export] {n_logs} server SyncLog rows -> {out_log}", flush=True)

    fields = [
        "condition", "scenario", "run", "passed", "violation_count",
        "duration_ms", "network_retry", "dependency_retry", "failed_attempts",
        "payload_bytes", "request_api", "in_band_delivered", "post_recovery_delivered",
    ]
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)
    print(f"\n[{now_iso()}] Done. Wrote {len(rows)} rows to {args.out}", flush=True)


if __name__ == "__main__":
    main()
