#!/usr/bin/env python3
# Copyright (c) 2026 The TrapCoin developers
# Distributed under the MIT software license.
"""
TrapCoin stratum server for XMRig (RandomX v2), non-custodial "solo pool".

Every miner logs in with their own TRAP address. Each miner gets block
templates whose coinbase pays the full reward straight to that address, so the
pool never holds coins and there are no payouts to manage. Shares are only
used to show hashrate.

    xmrig -o HOST:3333 -u trap1youraddress -p x -a rx/0

Only the Python standard library is needed. Talks to a local trapcoind over
JSON-RPC (cookie auth by default).
"""
import argparse
import asyncio
import base64
import hashlib
import json
import logging
import os
import struct
import time
import urllib.request

V2_KEY = hashlib.sha256(b"TrapCoin RandomX PoW key v2").digest()
DIFF1 = (1 << 64) - 1
log = logging.getLogger("stratum")


# ---------------------------------------------------------------- helpers
def dsha(b):
    return hashlib.sha256(hashlib.sha256(b).digest()).digest()


def varint(n):
    if n < 0xfd:
        return bytes([n])
    if n <= 0xffff:
        return b"\xfd" + struct.pack("<H", n)
    if n <= 0xffffffff:
        return b"\xfe" + struct.pack("<I", n)
    return b"\xff" + struct.pack("<Q", n)


def push(data):
    n = len(data)
    if n < 0x4c:
        return bytes([n]) + data
    if n <= 0xff:
        return b"\x4c" + bytes([n]) + data
    return b"\x4d" + struct.pack("<H", n) + data


def script_num(n):
    """CScript() << n for the BIP34 height."""
    if n == 0:
        return b"\x00"
    if 1 <= n <= 16:
        return bytes([0x50 + n])
    out = bytearray()
    v = n
    while v:
        out.append(v & 0xff)
        v >>= 8
    if out[-1] & 0x80:
        out.append(0)
    return push(bytes(out))


def merkle_root(txids):
    layer = list(txids)
    while len(layer) > 1:
        if len(layer) % 2:
            layer.append(layer[-1])
        layer = [dsha(layer[i] + layer[i + 1]) for i in range(0, len(layer), 2)]
    return layer[0]


# ---------------------------------------------------------------- RPC
class RPC:
    def __init__(self, url, cookie, user, password):
        self.url, self.cookie, self.user, self.password = url, cookie, user, password

    def _auth(self):
        if self.user:
            cred = f"{self.user}:{self.password}"
        else:
            with open(self.cookie) as f:
                cred = f.read().strip()
        return "Basic " + base64.b64encode(cred.encode()).decode()

    def call_sync(self, method, *params):
        body = json.dumps({"jsonrpc": "1.0", "id": 1, "method": method, "params": list(params)}).encode()
        req = urllib.request.Request(self.url, body, {"Content-Type": "application/json", "Authorization": self._auth()})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                res = json.loads(r.read())
        except urllib.error.HTTPError as e:
            res = json.loads(e.read() or b"{}")
        if res.get("error"):
            raise RuntimeError(f"{method}: {res['error'].get('message')}")
        return res["result"]

    async def call(self, method, *params):
        return await asyncio.get_running_loop().run_in_executor(None, self.call_sync, method, *params)


# ---------------------------------------------------------------- jobs
class Template:
    def __init__(self, t):
        self.raw = t
        self.height = t["height"]
        self.prev = bytes.fromhex(t["previousblockhash"])[::-1]
        self.version = t["version"]
        self.bits = bytes.fromhex(t["bits"])[::-1]
        self.target = int(t["target"], 16)
        self.curtime = t["curtime"]
        self.value = t["coinbasevalue"]
        self.commitment = bytes.fromhex(t["default_witness_commitment"]) if t.get("default_witness_commitment") else None
        self.txs = t["transactions"]
        self.txids = [bytes.fromhex(x["txid"])[::-1] for x in self.txs]


def build_coinbase(tpl, script_pubkey, extranonce):
    sig = script_num(tpl.height) + push(extranonce) + push(b"/TrapCoin XMRig pool/")
    vin = b"\x00" * 32 + b"\xff\xff\xff\xff" + varint(len(sig)) + sig + b"\xff\xff\xff\xff"
    outs = [struct.pack("<q", tpl.value) + varint(len(script_pubkey)) + script_pubkey]
    if tpl.commitment:
        outs.append(struct.pack("<q", 0) + varint(len(tpl.commitment)) + tpl.commitment)
    body = varint(1) + vin + varint(len(outs)) + b"".join(outs)
    version, locktime = struct.pack("<i", 1), b"\x00\x00\x00\x00"
    no_wit = version + body + locktime
    if tpl.commitment:
        wit = version + b"\x00\x01" + body + b"\x01\x20" + b"\x00" * 32 + locktime
    else:
        wit = no_wit
    return no_wit, wit


class Job:
    def __init__(self, job_id, tpl, script_pubkey, extranonce, ntime):
        self.id, self.tpl = job_id, tpl
        self.cb_nowit, self.cb_wit = build_coinbase(tpl, script_pubkey, extranonce)
        root = merkle_root([dsha(self.cb_nowit)] + tpl.txids)
        self.header76 = struct.pack("<i", tpl.version) + tpl.prev + root + struct.pack("<I", ntime) + tpl.bits
        self.blob = self.header76[:39] + b"\x00\x00\x00\x00" + self.header76[39:76]
        self.created = time.time()

    def block_hex(self, nonce):
        header = self.header76 + nonce
        txs = [self.cb_wit] + [bytes.fromhex(t["data"]) for t in self.tpl.txs]
        return (header + varint(len(txs)) + b"".join(txs)).hex()


# ---------------------------------------------------------------- pool
class Miner:
    def __init__(self, pool, reader, writer, cid):
        self.pool, self.reader, self.writer, self.id = pool, reader, writer, cid
        self.address = self.worker = None
        self.script = None
        self.jobs = {}
        self.diff = pool.args.start_diff
        self.counter = 0
        self.shares = []  # (time, diff)
        self.seen = set()
        self.last_retarget = time.time()
        self.peer = writer.get_extra_info("peername")

    def send(self, obj):
        try:
            self.writer.write((json.dumps(obj) + "\n").encode())
        except Exception:
            pass

    def target_hex(self):
        return struct.pack("<Q", DIFF1 // self.diff).hex()

    def new_job(self):
        tpl = self.pool.template
        if tpl is None or self.script is None:
            return None
        self.counter += 1
        extranonce = struct.pack("<II", self.id, self.counter)
        ntime = max(tpl.curtime, int(time.time()))
        job_id = f"{self.id:x}-{self.counter:x}"
        job = Job(job_id, tpl, self.script, extranonce, ntime)
        self.jobs[job_id] = job
        for k in list(self.jobs)[:-6]:
            del self.jobs[k]
        return {"job_id": job_id, "blob": job.blob.hex(), "target": self.target_hex(), "algo": "rx/0",
                "height": tpl.height, "seed_hash": V2_KEY.hex()}

    def push_job(self):
        job = self.new_job()
        if job:
            self.send({"jsonrpc": "2.0", "method": "job", "params": job})

    def hashrate(self, window=600):
        now = time.time()
        recent = [d for t, d in self.shares if now - t <= window]
        if not recent:
            return 0.0
        span = min(window, now - self.connected_at) if hasattr(self, "connected_at") else window
        return sum(recent) / max(span, 30)

    def retarget(self):
        now = time.time()
        if now - self.last_retarget < 60:
            return
        recent = [t for t, _ in self.shares if t > self.last_retarget]
        elapsed = now - self.last_retarget
        self.last_retarget = now
        rate = len(recent) / elapsed  # shares per second
        wanted = 1 / self.pool.args.share_time
        new = self.diff * (rate / wanted) if rate else self.diff / 4
        new = int(max(self.pool.args.min_diff, min(new, self.diff * 4)))
        if abs(new - self.diff) > self.diff * 0.2:
            self.diff = new
            self.push_job()

    async def handle(self, msg):
        mid, method, params = msg.get("id"), msg.get("method"), msg.get("params") or {}
        if method == "login":
            login = str(params.get("login", "")).strip()
            addr = login.replace("+", ".").split(".")[0]
            self.worker = login[len(addr) + 1:] or "default"
            try:
                info = await self.pool.rpc.call("validateaddress", addr)
            except Exception as e:
                info = {"isvalid": False}
                log.warning("validateaddress failed: %s", e)
            if not info.get("isvalid"):
                self.send({"id": mid, "jsonrpc": "2.0", "error": {"code": -1, "message": "Invalid TRAP address. Use your trap1... address as username."}, "result": None})
                return False
            self.address, self.script = addr, bytes.fromhex(info["scriptPubKey"])
            self.connected_at = time.time()
            job = self.new_job()
            if job is None:
                self.send({"id": mid, "jsonrpc": "2.0", "error": {"code": -1, "message": "Pool is waiting for the node (or for the RandomX v2 switch). Retry soon."}, "result": None})
                return False
            log.info("login %s.%s from %s", addr, self.worker, self.peer)
            self.send({"id": mid, "jsonrpc": "2.0", "error": None,
                       "result": {"id": str(self.id), "job": job, "extensions": ["keepalive"], "status": "OK"}})
        elif method == "submit":
            await self.submit(mid, params)
        elif method == "keepalived":
            self.send({"id": mid, "jsonrpc": "2.0", "error": None, "result": {"status": "KEEPALIVED"}})
        else:
            self.send({"id": mid, "jsonrpc": "2.0", "error": {"code": -1, "message": "Unknown method"}, "result": None})
        return True

    async def submit(self, mid, p):
        def err(m):
            self.send({"id": mid, "jsonrpc": "2.0", "error": {"code": -1, "message": m}, "result": None})
        job = self.jobs.get(p.get("job_id"))
        if not job:
            return err("Stale job")
        try:
            nonce = bytes.fromhex(p["nonce"])
            result = bytes.fromhex(p["result"])
            assert len(nonce) == 4 and len(result) == 32
        except Exception:
            return err("Malformed share")
        key = (job.id, nonce)
        if key in self.seen:
            return err("Duplicate share")
        self.seen.add(key)
        if len(self.seen) > 5000:
            self.seen.clear()
        value = int.from_bytes(result, "little")
        top64 = int.from_bytes(result[24:], "little")
        if top64 >= DIFF1 // self.diff:
            return err("Low difficulty share")
        self.shares.append((time.time(), self.diff))
        self.shares = [s for s in self.shares if time.time() - s[0] <= 900]
        self.send({"id": mid, "jsonrpc": "2.0", "error": None, "result": {"status": "OK"}})
        if value <= job.tpl.target and job.tpl is self.pool.template:
            await self.pool.submit_block(self, job, nonce)
        self.retarget()

    async def run(self):
        try:
            while True:
                line = await asyncio.wait_for(self.reader.readline(), timeout=self.pool.args.idle_timeout)
                if not line:
                    break
                if len(line) > 10000:
                    break
                try:
                    msg = json.loads(line)
                except ValueError:
                    break
                if not await self.handle(msg):
                    break
                await self.writer.drain()
        except (asyncio.TimeoutError, ConnectionError, OSError):
            pass
        finally:
            self.pool.miners.pop(self.id, None)
            try:
                self.writer.close()
            except Exception:
                pass


class Pool:
    def __init__(self, args):
        self.args = args
        self.rpc = RPC(args.rpc_url, args.rpc_cookie, args.rpc_user, args.rpc_password)
        self.template = None
        self.best = None
        self.miners = {}
        self.next_id = 1
        self.blocks = []
        self.started = time.time()
        if os.path.exists(args.stats_file):
            try:
                with open(args.stats_file) as f:
                    self.blocks = json.load(f).get("blocks", [])
            except Exception:
                pass

    async def refresh(self, force=False):
        try:
            best = await self.rpc.call("getbestblockhash")
            if not force and best == self.best and self.template and time.time() - self.template_time < 30:
                return
            t = await self.rpc.call("getblocktemplate", {"rules": ["segwit"]})
        except Exception as e:
            log.warning("template error: %s", e)
            return
        if t["curtime"] < self.args.v2_time:
            if self.template is not None:
                log.info("before RandomX v2 switch, pausing jobs")
            self.template = None
            return
        new_block = best != self.best
        self.best, self.template, self.template_time = best, Template(t), time.time()
        if new_block:
            log.info("new block template height %d, %d miners", self.template.height, len(self.miners))
        for m in list(self.miners.values()):
            m.push_job()

    async def submit_block(self, miner, job, nonce):
        try:
            res = await self.rpc.call("submitblock", job.block_hex(nonce))
        except Exception as e:
            res = str(e)
        if res is None:
            log.info("BLOCK FOUND height %d by %s", job.tpl.height, miner.address)
            self.blocks.insert(0, {"height": job.tpl.height, "address": miner.address, "worker": miner.worker, "time": int(time.time())})
            self.blocks = self.blocks[:100]
            await self.refresh(force=True)
        else:
            log.warning("block rejected: %s", res)

    async def template_loop(self):
        while True:
            await self.refresh()
            await asyncio.sleep(1)

    async def stats_loop(self):
        while True:
            await asyncio.sleep(10)
            per = {}
            for m in self.miners.values():
                if not m.address:
                    continue
                e = per.setdefault(m.address, {"address": m.address, "workers": 0, "hashrate": 0.0})
                e["workers"] += 1
                e["hashrate"] += m.hashrate()
            stats = {"updated": int(time.time()), "height": self.template.height if self.template else None,
                     "active": self.template is not None, "port": self.args.port,
                     "miners": sorted(per.values(), key=lambda x: -x["hashrate"]),
                     "workers": sum(e["workers"] for e in per.values()),
                     "hashrate": sum(e["hashrate"] for e in per.values()), "blocks": self.blocks}
            tmp = self.args.stats_file + ".tmp"
            try:
                with open(tmp, "w") as f:
                    json.dump(stats, f)
                os.replace(tmp, self.args.stats_file)
            except OSError as e:
                log.warning("stats write failed: %s", e)

    async def client(self, reader, writer):
        if len(self.miners) >= self.args.max_miners:
            writer.close()
            return
        cid = self.next_id
        self.next_id = (self.next_id + 1) & 0xffffffff or 1
        m = Miner(self, reader, writer, cid)
        self.miners[cid] = m
        await m.run()

    async def main(self):
        server = await asyncio.start_server(self.client, self.args.host, self.args.port)
        log.info("TrapCoin stratum listening on %s:%d", self.args.host, self.args.port)
        asyncio.create_task(self.template_loop())
        asyncio.create_task(self.stats_loop())
        async with server:
            await server.serve_forever()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=3333)
    ap.add_argument("--rpc-url", default="http://127.0.0.1:41340/")
    ap.add_argument("--rpc-cookie", default=os.path.expanduser("~/.trapcoin/.cookie"))
    ap.add_argument("--rpc-user", default="")
    ap.add_argument("--rpc-password", default="")
    ap.add_argument("--start-diff", type=int, default=5000)
    ap.add_argument("--min-diff", type=int, default=500)
    ap.add_argument("--share-time", type=float, default=15.0, help="target seconds per share")
    ap.add_argument("--idle-timeout", type=int, default=600)
    ap.add_argument("--max-miners", type=int, default=1000)
    ap.add_argument("--v2-time", type=int, default=1796666400, help="RandomX v2 activation (unix time)")
    ap.add_argument("--stats-file", default="pool-stats.json")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    asyncio.run(Pool(args).main())


if __name__ == "__main__":
    main()
