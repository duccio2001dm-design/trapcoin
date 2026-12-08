# TrapCoin (TRAP)

**A CPU-mineable, fair-launch cryptocurrency based on Bitcoin Core.**
No premine, no ICO, no developer fee. Every TRAP in existence was mined.

Website: https://duccio2001dm-design.github.io/trapcoin ·
Explorer: http://136.113.223.52 ·
Discord: https://discord.gg/32nfUyvaqU

> **Mandatory update before 2026-12-07 18:00 UTC.** From that time blocks use
> RandomX v2 (XMRig compatible). Older versions will stop following the chain.
> Download the new package below and restart your node.

## Specifications

| | |
|---|---|
| Ticker | TRAP |
| Codebase | Bitcoin Core 32.1 |
| Proof of work | RandomX `rx/0` (CPU friendly, ASIC resistant), XMRig compatible from 2026-12-07 18:00 UTC |
| Max supply | 25,000,000 TRAP |
| Block time | 5 minutes |
| Block reward | 25 TRAP, halving every 500,000 blocks (~4.75 years) |
| Difficulty | LWMA, retargets every block (60-block window) |
| Coinbase maturity | 100 blocks |
| Addresses | `trap1…` (bech32), legacy `T…` |
| P2P / RPC port | 41337 / 41340 |
| Genesis | `acc4df7ea1fba9763eb73b2b9866b6b1f6954640de722cea7a3e7d04045fdbf2` |

### Fair launch

- Block 1 starts at a realistic difficulty, not at the minimum: nobody can mine
  dozens of free blocks in the first minutes.
- No coins are allocated to the developer. The genesis output is unspendable.

## Mining (quick start)

Download the package for your system:
[Windows](download/TrapCoin-Windows.zip) ·
[Linux](download/TrapCoin-Linux.tar.gz) (Ubuntu 24.04+) ·
[macOS](download/TrapCoin-macOS.zip) (Apple Silicon, macOS 13+).

**Windows** — unzip `TrapCoin-Windows.zip`, double-click
`Start Mining.bat`. `TrapWallet.exe` is a small
graphical wallet.

**Linux** (Ubuntu 24.04+)

```bash
tar xzf TrapCoin-Linux.tar.gz && cd TrapCoin
./mine.sh      # starts the node and mines (Ctrl+C to stop mining)
./stop.sh      # stops the node
```

**macOS** (Apple Silicon M1/M2/M3/M4, macOS 13+) — unzip `TrapCoin-macOS.zip`,
then **right-click `TrapWallet.app` > Open > Open** the first time (the app is
not notarized by Apple, so a plain double-click is blocked once). In TrapWallet:
*Start node*, then *Mine*. If macOS still refuses, run once in Terminal:
`xattr -dr com.apple.quarantine ~/Downloads/TrapCoin`.
`Start Mining.command` / `Stop TrapCoin.command` are the command-line
alternative. Intel Macs: build from source (see below).

Mining uses all CPU cores by default; set `-minerthreads=N` to change it.
The first run builds the 2 GiB RandomX dataset (a few seconds);
use `-minerfastmode=0` on machines with little RAM.

**Your hashrate**: TrapWallet shows it under the Mine button. Without the
wallet, run `Mining Stats.bat` (Windows) or `./stats.sh` (Linux), or
`trapcoin-cli getmininginfo` (`localhashps`, `localblocksfound`,
`expectedblocktime`).

**Antivirus warnings**: Windows Defender and other antivirus programs often
flag any crypto miner as "potentially unwanted". The packages are built from
this repository; compare the SHA256 checksums in `download/SHA256SUMS.txt`.

### Mining with XMRig (from 2026-12-07 18:00 UTC)

TrapCoin v2 blocks can be mined with [XMRig](https://github.com/xmrig/xmrig)
(algorithm `rx/0`), the fastest RandomX miner. Use the public pool:

```
xmrig -o 136.113.223.52:3333 -u YOUR_TRAP_ADDRESS -p x -a rx/0
```

The pool is **non-custodial**: each miner gets block templates that pay the
whole reward directly to their own address, so the pool never holds coins
and takes no fee (solo mining, with the pool only building templates).
Get an address from TrapWallet (Receive tab) or
`trapcoin-cli -rpcwallet=main getnewaddress`. Pool stats: http://136.113.223.52/pool

You can also run your own pool next to your node:
`python3 deploy/trapcoin-stratum.py --rpc-cookie data/.cookie`
then point XMRig at `127.0.0.1:3333`.

### Connecting to the network

The packages already connect to the public seed node. To add it by hand,
put this line in `data/trapcoin.conf`:

```
addnode=136.113.223.52:41337
```

## Building from source

Same requirements as Bitcoin Core 32 (CMake ≥ 3.22, a C++20 compiler, Boost
headers, SQLite for the wallet). RandomX is bundled in `src/randomx`.

```bash
cmake -B build -DENABLE_IPC=OFF -DBUILD_TESTS=OFF
cmake --build build -j$(nproc)
```

Binaries: `build/bin/trapcoind`, `trapcoin-cli`, `trapcoin-tx`, `trapcoin-util`.

### What changed from Bitcoin Core

- `src/randomx_pow.cpp` — RandomX proof of work, multi-threaded miner, local hashrate stats.
  v2 (from `nRandomXv2Time`): key = SHA256("TrapCoin RandomX PoW key v2"),
  hashing blob = header bytes 0..38, nonce, header bytes 39..75 (nonce at
  offset 39, like Monero/XMRig)
- `src/pow.cpp` — LWMA difficulty algorithm
- `src/kernel/chainparams.cpp` — chain parameters and genesis block
- `src/rpc/mining.cpp` — `generatetoaddress` uses the RandomX miner; `getmininginfo` reports local hashrate
- `src/rpc/blockchain.cpp` — `getblockpowhash`
- `deploy/` — seed node setup, block explorer, XMRig stratum pool
- branding (binaries, data directory, `trapcoin.conf`, ports)

## Disclaimer

TrapCoin is an experimental hobby project. It is not an investment and there
is no promise of value. Small proof-of-work networks can be attacked; use at
your own risk.

## License

MIT, like Bitcoin Core (see `COPYING`). RandomX is BSD-3-Clause.
