# TrapCoin (TRAP)

**A CPU-mineable, fair-launch cryptocurrency based on Bitcoin Core.**
No premine, no ICO, no developer fee. Every TRAP in existence was mined.

🇮🇹 [Leggi in italiano](#italiano)

## Specifications

| | |
|---|---|
| Ticker | TRAP |
| Codebase | Bitcoin Core 32.1 |
| Proof of work | RandomX (CPU friendly, ASIC resistant) |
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
macOS: build from source.

Website: https://duccio2001dm-design.github.io/trapcoin

**Windows** — unzip `TrapCoin-Windows.zip`, double-click
`Avvia e mina TrapCoin.bat` (start & mine). `TrapWallet.exe` is a small
graphical wallet.

**Linux**

```bash
tar xzf TrapCoin-Linux.tar.gz && cd TrapCoin
./bin/trapcoind -datadir=./data -daemon
./bin/trapcoin-cli -datadir=./data createwallet main
ADDR=$(./bin/trapcoin-cli -datadir=./data getnewaddress)
while true; do ./bin/trapcoin-cli -datadir=./data -rpcclienttimeout=0 generatetoaddress 1 $ADDR 100000000; done
```

**macOS** — build from source (see below), then use the same commands.

Mining uses all CPU cores by default; set `-minerthreads=N` to change it.
The first run builds the 2 GiB RandomX dataset (a few seconds);
use `-minerfastmode=0` on machines with little RAM.

### Connecting to the network

Add known nodes to `data/trapcoin.conf`:

```
addnode=<node-ip>:41337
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

- `src/randomx_pow.cpp` — RandomX proof of work and multi-threaded miner
- `src/pow.cpp` — LWMA difficulty algorithm
- `src/kernel/chainparams.cpp` — chain parameters and genesis block
- `src/rpc/mining.cpp` — `generatetoaddress` uses the RandomX miner
- branding (binaries, data directory, `trapcoin.conf`, ports)

## Disclaimer

TrapCoin is an experimental hobby project. It is not an investment and there
is no promise of value. Small proof-of-work networks can be attacked; use at
your own risk.

## License

MIT, like Bitcoin Core (see `COPYING`). RandomX is BSD-3-Clause.

---

<a name="italiano"></a>
## Italiano

TrapCoin è una criptovaluta minabile con il processore, basata su Bitcoin Core,
con **lancio equo**: nessun premine, nessuna vendita iniziale, nessuna quota
riservata allo sviluppatore. Ogni TRAP esistente è stato minato.

- 25.000.000 TRAP massimi, un blocco ogni 5 minuti, 25 TRAP a blocco
- halving ogni 500.000 blocchi (circa 4,75 anni)
- mining RandomX: basta un normale computer, niente ASIC
- programmi pronti per Windows (con portafoglio grafico) nella cartella `download`

TrapCoin è un progetto sperimentale e amatoriale: non è un investimento e non
c'è nessuna promessa di valore.
