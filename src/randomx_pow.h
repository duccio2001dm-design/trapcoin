// Copyright (c) 2026 The TrapCoin developers
// Distributed under the MIT software license, see the accompanying
// file COPYING or http://www.opensource.org/licenses/mit-license.php.

#ifndef TRAPCOIN_RANDOMX_POW_H
#define TRAPCOIN_RANDOMX_POW_H

#include <uint256.h>

#include <array>
#include <cstdint>
#include <functional>

class CBlockHeader;
namespace Consensus {
struct Params;
}

/** RandomX key used by TrapCoin before the v2 switch. */
inline constexpr const char* TRAPCOIN_RANDOMX_KEY = "TrapCoin RandomX PoW key v1";
/** v2 key = SHA256("TrapCoin RandomX PoW key v2"), 32 bytes (what XMRig calls seed_hash). */
inline constexpr const char* TRAPCOIN_RANDOMX_KEY_V2_PREIMAGE = "TrapCoin RandomX PoW key v2";

/** 1 or 2, depending on header.nTime and params.nRandomXv2Time. */
int RandomXVersion(const CBlockHeader& header, const Consensus::Params& params);

/** The 32-byte v2 key (seed hash). */
const std::array<unsigned char, 32>& RandomXKeyV2();

/**
 * The 80 bytes that are hashed.
 * v1: the serialized header (nonce at bytes 76..79).
 * v2: the same bytes with the 4-byte nonce moved to bytes 39..42
 *     (header[0..38] | nonce | header[39..75]), the layout XMRig expects.
 */
std::array<unsigned char, 80> RandomXHashingBlob(const CBlockHeader& header, int version);

/** Byte offset of the nonce inside the hashing blob. */
inline int RandomXNonceOffset(int version) { return version >= 2 ? 39 : 76; }

/** RandomX hash (light mode, thread safe) used for proof of work. */
uint256 GetRandomXHash(const CBlockHeader& header, const Consensus::Params& params);

/**
 * Search nonces for a header whose RandomX hash meets header.nBits.
 * Uses `threads` worker threads. If fast_mode is true, a full 2 GiB dataset
 * is built once and reused (falls back to light mode if allocation fails).
 *
 * On success sets header.nNonce and returns true.
 * Decrements max_tries by the number of hashes computed.
 * Returns false if max_tries ran out, should_stop() returned true, or the
 * nonce space starting at header.nNonce was exhausted (then header.nNonce is
 * set to 0xffffffff).
 */
bool MineRandomX(CBlockHeader& header, const Consensus::Params& params, uint64_t& max_tries,
                 const std::function<bool()>& should_stop, int threads, bool fast_mode);

/** Local mining statistics (built-in miner). */
struct LocalMiningStats {
    double hashps{0};          //!< hashes/second over the last ~60 s
    uint64_t total_hashes{0};  //!< hashes since the node started
    uint64_t blocks_found{0};  //!< blocks found since the node started
    bool active{false};        //!< mined during the last 15 s
    int threads{0};            //!< threads used by the last mining run
};
LocalMiningStats GetLocalMiningStats();

#endif // TRAPCOIN_RANDOMX_POW_H
