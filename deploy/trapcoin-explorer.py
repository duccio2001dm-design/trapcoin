#!/usr/bin/env python3
# Copyright (c) 2026 The TrapCoin developers
# Distributed under the MIT software license.
"""
TrapCoin block explorer. Python standard library only.

Reads a local trapcoind over JSON-RPC (txindex=1 recommended) and serves:
  /                  network stats, latest blocks, search
  /block/<hash|n>    block details
  /tx/<txid>         transaction details
  /address/<addr>    balance and unspent outputs (scantxoutset)
  /pool              XMRig pool stats and how to connect
  /api/stats         JSON for the website
"""
import argparse
import base64
import html
import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

COIN = 100_000_000
HALVING = 500_000
REWARD = 25 * COIN
MAX_SUPPLY = 25_000_000
ARGS = None


# ---------------------------------------------------------------- RPC
def rpc(method, *params):
    if ARGS.rpc_user:
        cred = f"{ARGS.rpc_user}:{ARGS.rpc_password}"
    else:
        with open(ARGS.rpc_cookie) as f:
            cred = f.read().strip()
    body = json.dumps({"jsonrpc": "1.0", "id": 1, "method": method, "params": list(params)}).encode()
    req = urllib.request.Request(ARGS.rpc_url, body, {"Content-Type": "application/json",
                                                      "Authorization": "Basic " + base64.b64encode(cred.encode()).decode()})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            res = json.loads(r.read())
    except urllib.error.HTTPError as e:
        res = json.loads(e.read() or b"{}")
    if res.get("error"):
        raise LookupError(res["error"].get("message", "RPC error"))
    return res["result"]


_cache, _cache_lock = {}, threading.Lock()


def cached(key, ttl, fn):
    now = time.time()
    with _cache_lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < ttl:
            return hit[1]
    val = fn()
    with _cache_lock:
        if len(_cache) > 3000:
            _cache.clear()
        _cache[key] = (now, val)
    return val


_scan_lock = threading.Lock()


def supply_at(height):
    total, h = 0, 1
    while h <= height:
        era = h // HALVING
        end = min(height, (era + 1) * HALVING - 1)
        total += (end - h + 1) * (REWARD >> era)
        h = end + 1
    return total / COIN


# ---------------------------------------------------------------- formatting
def esc(x):
    return html.escape(str(x))


def amt(v):
    s = f"{v:,.8f}".rstrip("0").rstrip(".")
    return s or "0"


def hrate(h):
    for unit in ("H/s", "kH/s", "MH/s", "GH/s"):
        if h < 1000:
            return f"{h:.1f} {unit}" if unit != "H/s" else f"{h:.0f} H/s"
        h /= 1000
    return f"{h:.1f} TH/s"


def ago(t):
    d = max(0, int(time.time() - t))
    if d < 60:
        return f"{d}s ago"
    if d < 3600:
        return f"{d // 60}m ago"
    if d < 86400:
        return f"{d // 3600}h {d % 3600 // 60}m ago"
    return f"{d // 86400}d ago"


def utc(t):
    return time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime(t))


def short(h, n=10):
    return f"{h[:n]}…{h[-6:]}" if len(h) > n + 8 else h


def link_block(h, text=None):
    return f'<a href="/block/{esc(h)}">{esc(text or short(h))}</a>'


def link_tx(t, text=None):
    return f'<a class="mono" href="/tx/{esc(t)}">{esc(text or short(t))}</a>'


def link_addr(a):
    return f'<a class="mono" href="/address/{esc(a)}">{esc(a)}</a>' if a else "<span class=dim>non-standard</span>"


CSS = """
:root{color-scheme:dark;--bg:#120f1c;--bg2:#1b1729;--ink:#efedf6;--mute:#a49fb8;--line:#2d2742;--trap:#9e59ff;--mint:#40d9bf}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.55 Inter,system-ui,Segoe UI,sans-serif}
a{color:var(--mint);text-decoration:none}a:hover{text-decoration:underline}
header{display:flex;flex-wrap:wrap;gap:12px 20px;align-items:center;justify-content:space-between;padding:14px max(4vw,14px);border-bottom:1px solid var(--line)}
.logo{display:flex;gap:10px;align-items:center;font-weight:700;font-size:18px;color:var(--ink)}
.logo i{width:28px;height:28px;border-radius:50%;background:linear-gradient(135deg,var(--trap),var(--mint));display:grid;place-items:center;font-style:normal;color:#120f1c;font-weight:800}
nav{display:flex;gap:16px;flex-wrap:wrap}nav a{color:var(--mute)}
form{display:flex;gap:8px;flex:1;max-width:520px}input{flex:1;min-width:0;background:var(--bg2);border:1px solid var(--line);color:var(--ink);border-radius:10px;padding:9px 12px;font:inherit}
button{background:var(--trap);color:#fff;border:0;border-radius:10px;padding:0 16px;font:600 14px inherit;cursor:pointer}
main{max-width:1180px;margin:0 auto;padding:24px max(4vw,14px)}
h1{font-size:24px;margin:0 0 16px}h2{font-size:18px;margin:28px 0 12px}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:12px}
.card{background:var(--bg2);border:1px solid var(--line);border-radius:12px;padding:14px}
.card span{display:block;color:var(--mute);font-size:13px}.card b{font-size:20px}
.tbl{overflow-x:auto;border:1px solid var(--line);border-radius:12px}
table{width:100%;border-collapse:collapse}th,td{text-align:left;padding:9px 12px;border-bottom:1px solid var(--line);white-space:nowrap}
th{color:var(--mute);font-weight:500;font-size:13px;background:var(--bg2)}tr:last-child td{border-bottom:0}
.kv td:first-child{color:var(--mute);width:200px}.kv td{white-space:normal;word-break:break-all}
.mono{font-family:ui-monospace,Consolas,monospace;font-size:13.5px}.dim{color:var(--mute)}
.pill{display:inline-block;background:#2a1b4d;color:var(--trap);border-radius:999px;padding:1px 10px;font-size:12px}
pre{background:#0b0912;border:1px solid var(--line);border-radius:12px;padding:14px;overflow-x:auto}
footer{color:var(--mute);font-size:13px;text-align:center;padding:30px 14px}
"""


def page(title, body):
    return f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{esc(title)} · TrapCoin Explorer</title><link rel="icon" href="data:image/svg+xml;base64,PHN2ZyB4bWxucz0iaHR0cDovL3d3dy53My5vcmcvMjAwMC9zdmciIHZpZXdCb3g9IjAgMCA1MTIgNTEyIiByb2xlPSJpbWciIGFyaWEtbGFiZWw9IlRyYXBDb2luIGxvZ28iPgogIDxkZWZzPgogICAgPGxpbmVhckdyYWRpZW50IGlkPSJ0cmFwY29pbiIgeDE9IjIwJSIgeTE9Ijg1JSIgeDI9IjgwJSIgeTI9IjE1JSI+PHN0b3Agb2Zmc2V0PSIwIiBzdG9wLWNvbG9yPSIjOUU1OUZGIi8+PHN0b3Agb2Zmc2V0PSIxIiBzdG9wLWNvbG9yPSIjNDBEOUJGIi8+PC9saW5lYXJHcmFkaWVudD4KICA8L2RlZnM+CiAgPGNpcmNsZSBjeD0iMjU2IiBjeT0iMjU2IiByPSIyNDAiIGZpbGw9IiMxMjBGMUMiLz4KICA8Y2lyY2xlIGN4PSIyNTYiIGN5PSIyNTYiIHI9IjIyMiIgZmlsbD0ibm9uZSIgc3Ryb2tlPSIjNDBEOUJGIiBzdHJva2Utd2lkdGg9IjEwIi8+CiAgPCEtLSBCb2xkIFQ7IHRoZSBjcm9zc2JhciBlbmRzIGRyb3AgaW50byBwb2ludGVkICJzbmFwIGphd3MiIC0tPgogIDxwYXRoIGZpbGw9InVybCgjdHJhcGNvaW4pIiBkPSJNMTE2IDEzNkgzOTZWMjUyTDM3NCAyNzZMMzUyIDI1MlYyMDRIMjkyVjM5MEgyMjBWMjA0SDE2MFYyNTJMMTM4IDI3NkwxMTYgMjUyWiIvPgo8L3N2Zz4="><style>{CSS}</style></head><body>
<header><a class="logo" href="/"><svg width="30" height="30" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512" role="img" aria-label="TrapCoin logo">
  <defs>
    <linearGradient id="trapcoin" x1="20%" y1="85%" x2="80%" y2="15%"><stop offset="0" stop-color="#9E59FF"/><stop offset="1" stop-color="#40D9BF"/></linearGradient>
  </defs>
  <circle cx="256" cy="256" r="240" fill="#120F1C"/>
  <circle cx="256" cy="256" r="222" fill="none" stroke="#40D9BF" stroke-width="10"/>
  <!-- Bold T; the crossbar ends drop into pointed "snap jaws" -->
  <path fill="url(#trapcoin)" d="M116 136H396V252L374 276L352 252V204H292V390H220V204H160V252L138 276L116 252Z"/>
</svg>TrapCoin Explorer</a>
<form action="/search"><input name="q" placeholder="Block height, block hash, txid or trap1… address" aria-label="Search"><button>Search</button></form>
<nav><a href="/">Blocks</a><a href="/pool">Pool</a><a href="https://duccio2001dm-design.github.io/trapcoin">Website</a></nav></header>
<main>{body}</main><footer>TrapCoin · experimental project, no promise of value · data from the public seed node</footer></body></html>"""


# ---------------------------------------------------------------- data
def block_summary(h):
    def load():
        b = rpc("getblock", h, 2)
        cb = b["tx"][0]
        miner = next((o["scriptPubKey"].get("address") for o in cb["vout"] if o["value"] > 0), None)
        return {"hash": b["hash"], "height": b["height"], "time": b["time"], "ntx": b["nTx"], "size": b["size"],
                "miner": miner, "reward": sum(o["value"] for o in cb["vout"]), "difficulty": b["difficulty"]}
    return cached("bs:" + h, 3600, load)


def stats():
    def load():
        mi = rpc("getmininginfo")
        bc = rpc("getblockchaininfo")
        h = bc["blocks"]
        ni = rpc("getnetworkinfo")
        return {"height": h, "difficulty": mi["difficulty"], "networkhashps": mi["networkhashps"],
                "supply": supply_at(h), "maxsupply": MAX_SUPPLY, "reward": (REWARD >> (h + 1) // HALVING) / COIN,
                "nexthalving": ((h // HALVING) + 1) * HALVING, "connections": ni["connections"],
                "mempool": mi["pooledtx"], "bestblock": bc["bestblockhash"], "mediantime": bc["mediantime"],
                "powversion": mi.get("powversion")}
    return cached("stats", 10, load)


def pool_stats():
    try:
        with open(ARGS.pool_stats) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


# ---------------------------------------------------------------- pages
def home():
    s = stats()
    cards = [("Block height", f"{s['height']:,}"), ("Network hashrate", hrate(s["networkhashps"])),
             ("Difficulty", f"{s['difficulty']:.4g}"), ("Circulating supply", f"{amt(s['supply'])} TRAP"),
             ("Block reward", f"{amt(s['reward'])} TRAP"), ("Next halving", f"#{s['nexthalving']:,}"),
             ("Mempool", f"{s['mempool']} tx"), ("Seed node peers", s["connections"])]
    body = "<h1>TrapCoin network</h1><div class=cards>" + "".join(
        f"<div class=card><span>{esc(k)}</span><b>{esc(v)}</b></div>" for k, v in cards) + "</div>"
    rows = []
    hashes = []
    h = s["bestblock"]
    for _ in range(min(25, s["height"] + 1)):
        b = block_summary(h)
        hashes.append(b)
        if b["height"] == 0:
            break
        h = cached("prev:" + h, 3600, lambda h=h: rpc("getblockheader", h)["previousblockhash"])
    for b in hashes:
        rows.append(f"<tr><td>{link_block(b['hash'], b['height'])}</td><td class=mono>{link_block(b['hash'])}</td>"
                    f"<td>{esc(ago(b['time']))}</td><td>{b['ntx']}</td><td>{b['size']:,} B</td>"
                    f"<td>{link_addr(b['miner'])}</td></tr>")
    body += ("<h2>Latest blocks</h2><div class=tbl><table><tr><th>Height</th><th>Hash</th><th>Age</th><th>Txs</th>"
             "<th>Size</th><th>Mined by</th></tr>" + "".join(rows) + "</table></div>")
    return page("Blocks", body)


def block(q):
    if re.fullmatch(r"\d{1,9}", q):
        q = rpc("getblockhash", int(q))
    b = cached("blk:" + q, 30, lambda: rpc("getblock", q, 2))
    try:
        pw = cached("pow:" + q, 86400, lambda: rpc("getblockpowhash", q))
    except LookupError:
        pw = {}
    kv = [("Height", b["height"]), ("Hash", f"<span class=mono>{esc(b['hash'])}</span>"),
          ("Time", f"{esc(utc(b['time']))} ({esc(ago(b['time']))})"), ("Confirmations", b["confirmations"]),
          ("Transactions", b["nTx"]), ("Size", f"{b['size']:,} bytes"), ("Difficulty", f"{b['difficulty']:.6g}"),
          ("Bits", b["bits"]), ("Nonce", b["nonce"]),
          ("Merkle root", f"<span class=mono>{esc(b['merkleroot'])}</span>")]
    if pw:
        kv.append(("RandomX hash", f"<span class=mono>{esc(pw['powhash'])}</span> <span class=pill>v{pw['powversion']}</span>"))
    if b.get("previousblockhash"):
        kv.append(("Previous block", link_block(b["previousblockhash"], b["previousblockhash"])))
    if b.get("nextblockhash"):
        kv.append(("Next block", link_block(b["nextblockhash"], b["nextblockhash"])))
    body = f"<h1>Block #{b['height']}</h1><div class=tbl><table class=kv>" + "".join(
        f"<tr><td>{esc(k)}</td><td>{v}</td></tr>" for k, v in kv) + "</table></div>"
    rows = []
    for t in b["tx"]:
        out = sum(o["value"] for o in t["vout"])
        kind = "<span class=pill>coinbase</span>" if "coinbase" in t["vin"][0] else ""
        to = ", ".join(sorted({o["scriptPubKey"].get("address", "") for o in t["vout"] if o["scriptPubKey"].get("address")}))
        rows.append(f"<tr><td>{link_tx(t['txid'])} {kind}</td><td>{amt(out)} TRAP</td><td class=mono>{esc(short(to, 30))}</td></tr>")
    body += ("<h2>Transactions</h2><div class=tbl><table><tr><th>Txid</th><th>Total out</th><th>To</th></tr>"
             + "".join(rows) + "</table></div>")
    return page(f"Block {b['height']}", body)


def tx(txid):
    t = cached("tx:" + txid, 30, lambda: rpc("getrawtransaction", txid, 2))
    ins = []
    fee = t.get("fee")
    for i in t["vin"]:
        if "coinbase" in i:
            ins.append("<tr><td><span class=pill>coinbase</span> new coins</td><td></td></tr>")
        else:
            p = i.get("prevout") or {}
            addr = p.get("scriptPubKey", {}).get("address")
            ins.append(f"<tr><td>{link_addr(addr)} <span class=dim>from</span> {link_tx(i['txid'])}:{i['vout']}</td>"
                       f"<td>{amt(p['value']) + ' TRAP' if 'value' in p else ''}</td></tr>")
    outs = "".join(f"<tr><td>#{o['n']} {link_addr(o['scriptPubKey'].get('address'))}</td><td>{amt(o['value'])} TRAP</td></tr>"
                   for o in t["vout"])
    kv = [("Txid", f"<span class=mono>{esc(t['txid'])}</span>"), ("Status", f"{t.get('confirmations', 0)} confirmations"
          if t.get("confirmations") else "unconfirmed (in mempool)")]
    if t.get("blockhash"):
        kv.append(("Block", link_block(t["blockhash"], t["blockhash"])))
    if t.get("blocktime"):
        kv.append(("Time", esc(utc(t["blocktime"]))))
    kv += [("Size", f"{t['size']} bytes ({t['vsize']} vbytes)")]
    if fee is not None:
        kv.append(("Fee", f"{amt(fee)} TRAP"))
    body = (f"<h1>Transaction</h1><div class=tbl><table class=kv>" + "".join(f"<tr><td>{esc(k)}</td><td>{v}</td></tr>" for k, v in kv)
            + "</table></div><h2>Inputs</h2><div class=tbl><table>" + "".join(ins)
            + "</table></div><h2>Outputs</h2><div class=tbl><table>" + outs + "</table></div>")
    return page("Transaction", body)


def address(a):
    info = rpc("validateaddress", a)
    if not info.get("isvalid"):
        raise LookupError("Invalid address")

    def scan():
        with _scan_lock:
            return rpc("scantxoutset", "start", [f"addr({a})"])
    r = cached("addr:" + a, 30, scan)
    tip = stats()["height"]
    rows = []
    for u in sorted(r["unspents"], key=lambda u: -u["height"])[:200]:
        conf = tip - u["height"] + 1
        mature = "" if not u.get("coinbase") or conf >= 100 else f" <span class=pill>matures in {100 - conf} blocks</span>"
        rows.append(f"<tr><td>{link_tx(u['txid'])}:{u['vout']}</td><td>{link_block(str(u['height']), u['height'])}</td>"
                    f"<td>{amt(u['amount'])} TRAP{mature}</td></tr>")
    body = (f"<h1>Address</h1><p class=mono>{esc(a)}</p><div class=cards><div class=card><span>Balance</span>"
            f"<b>{amt(r['total_amount'])} TRAP</b></div><div class=card><span>Unspent outputs</span><b>{len(r['unspents'])}</b></div></div>"
            "<h2>Unspent outputs</h2><div class=tbl><table><tr><th>Output</th><th>Block</th><th>Amount</th></tr>"
            + ("".join(rows) or "<tr><td colspan=3 class=dim>No coins at this address.</td></tr>") + "</table></div>"
            "<p class=dim>Shows current unspent coins (UTXO set). Spent history is not indexed.</p>")
    return page("Address", body)


def pool():
    p = pool_stats()
    host = ARGS.public_host
    body = ("<h1>TrapCoin XMRig pool</h1><p>Non-custodial solo pool: when <b>you</b> find a block, the full 25 TRAP reward goes "
            "straight to <b>your</b> address, written in the block itself. The pool never holds coins and charges no fee.</p>"
            f"<pre>xmrig -o {esc(host)}:3333 -u YOUR_TRAP_ADDRESS -p x -a rx/0</pre>"
            "<p class=dim>Use your trap1… address as username (optionally <span class=mono>address.rigname</span>). "
            "Works from RandomX v2 activation (2026-12-07 18:00 UTC).</p>")
    if not p:
        return page("Pool", body + "<p class=dim>Pool statistics not available yet.</p>")
    cards = [("Status", "active" if p.get("active") else "waiting"), ("Pool hashrate", hrate(p.get("hashrate", 0))),
             ("Workers", p.get("workers", 0)), ("Blocks found", len(p.get("blocks", [])))]
    body += "<div class=cards>" + "".join(f"<div class=card><span>{k}</span><b>{esc(v)}</b></div>" for k, v in cards) + "</div>"
    rows = "".join(f"<tr><td>{link_addr(m['address'])}</td><td>{m['workers']}</td><td>{hrate(m['hashrate'])}</td></tr>"
                   for m in p.get("miners", []))
    body += ("<h2>Miners</h2><div class=tbl><table><tr><th>Address</th><th>Workers</th><th>Hashrate (10 min)</th></tr>"
             + (rows or "<tr><td colspan=3 class=dim>No miners connected.</td></tr>") + "</table></div>")
    brows = "".join(f"<tr><td>{link_block(str(b['height']), b['height'])}</td><td>{link_addr(b['address'])}</td><td>{esc(ago(b['time']))}</td></tr>"
                    for b in p.get("blocks", [])[:50])
    body += ("<h2>Blocks found by the pool</h2><div class=tbl><table><tr><th>Height</th><th>Miner</th><th>Age</th></tr>"
             + (brows or "<tr><td colspan=3 class=dim>None yet.</td></tr>") + "</table></div>")
    return page("Pool", body)


def search(q):
    q = q.strip()
    if re.fullmatch(r"\d{1,9}", q):
        return f"/block/{q}"
    if re.fullmatch(r"[0-9a-fA-F]{64}", q):
        try:
            rpc("getblockheader", q)
            return f"/block/{q}"
        except LookupError:
            return f"/tx/{q}"
    return f"/address/{urllib.parse.quote(q)}"


# ---------------------------------------------------------------- server
class Handler(BaseHTTPRequestHandler):
    server_version = "TrapCoinExplorer/1.0"

    def log_message(self, fmt, *a):
        pass

    def send(self, code, body, ctype="text/html; charset=utf-8", extra=None):
        data = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        url = urllib.parse.urlparse(self.path)
        path = urllib.parse.unquote(url.path).rstrip("/") or "/"
        try:
            if path == "/":
                return self.send(200, home())
            if path == "/search":
                q = urllib.parse.parse_qs(url.query).get("q", [""])[0][:120]
                self.send_response(302)
                self.send_header("Location", search(q))
                self.end_headers()
                return
            m = re.fullmatch(r"/block/([0-9a-fA-F]{64}|\d{1,9})", path)
            if m:
                return self.send(200, block(m.group(1)))
            m = re.fullmatch(r"/tx/([0-9a-fA-F]{64})", path)
            if m:
                return self.send(200, tx(m.group(1)))
            m = re.fullmatch(r"/address/([A-Za-z0-9]{20,100})", path)
            if m:
                return self.send(200, address(m.group(1)))
            if path == "/pool":
                return self.send(200, pool())
            if path == "/api/stats":
                s = dict(stats())
                p = pool_stats()
                if p:
                    s["pool"] = {"hashrate": p.get("hashrate"), "workers": p.get("workers"), "active": p.get("active")}
                return self.send(200, json.dumps(s), "application/json", {"Access-Control-Allow-Origin": "*"})
            return self.send(404, page("Not found", "<h1>Not found</h1>"))
        except LookupError as e:
            return self.send(404, page("Not found", f"<h1>Not found</h1><p class=dim>{esc(e)}</p>"))
        except Exception as e:  # node down etc.
            return self.send(503, page("Unavailable", f"<h1>Node unavailable</h1><p class=dim>{esc(type(e).__name__)}: {esc(e)}</p>"))


def main():
    global ARGS
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=80)
    ap.add_argument("--rpc-url", default="http://127.0.0.1:41340/")
    ap.add_argument("--rpc-cookie", default=os.path.expanduser("~/.trapcoin/.cookie"))
    ap.add_argument("--rpc-user", default="")
    ap.add_argument("--rpc-password", default="")
    ap.add_argument("--pool-stats", default="pool-stats.json")
    ap.add_argument("--public-host", default="136.113.223.52")
    ARGS = ap.parse_args()
    srv = ThreadingHTTPServer((ARGS.host, ARGS.port), Handler)
    srv.daemon_threads = True
    print(f"TrapCoin explorer on http://{ARGS.host}:{ARGS.port}", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
