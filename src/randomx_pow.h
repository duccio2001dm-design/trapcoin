// Copyright (c) 2026 The TrapCoin developers
// Distributed under the MIT software license, see the accompanying
// file COPYING or http://www.opensource.org/licenses/mit-license.php.

#ifndef TRAPCOIN_RANDOMX_POW_H
#define TRAPCOIN_RANDOMX_POW_H

#include <uint256.h>

#include <cstdint>
#include <functional>

class CBlockHeader;
namespace Consensus {
struct Params;
}

/** RandomX key used by TrapCoin. Fixed for the whole chain. */
inline constexpr const char* TRAPCOIN_RANDOMX_KEY = "TrapCoin RandomX PoW key v1";

/** RandomX hash (light mode, thread safe) of the 80-byte serialized block header. */
uint256 GetRandomXHash(const CBlockHeader& header);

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

#endif // TRAPCOIN_RANDOMX_POW_H
