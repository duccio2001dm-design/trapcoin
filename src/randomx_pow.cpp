// Copyright (c) 2026 The TrapCoin developers
// Distributed under the MIT software license, see the accompanying
// file COPYING or http://www.opensource.org/licenses/mit-license.php.

#include <randomx_pow.h>

#include <arith_uint256.h>
#include <consensus/params.h>
#include <crypto/common.h>
#include <crypto/sha256.h>
#include <logging.h>
#include <pow.h>
#include <primitives/block.h>
#include <streams.h>

#include <randomx.h>

#include <algorithm>
#include <array>
#include <atomic>
#include <chrono>
#include <cstring>
#include <deque>
#include <mutex>
#include <stdexcept>
#include <thread>
#include <vector>

namespace {

struct CacheSlot {
    std::once_flag once;
    randomx_cache* cache{nullptr};
};
CacheSlot g_caches[2];
std::once_flag g_flags_once;
randomx_flags g_flags{RANDOMX_FLAG_DEFAULT};

std::mutex g_dataset_mutex;
randomx_dataset* g_dataset{nullptr};
int g_dataset_version{0};
bool g_dataset_failed{false};
bool g_large_pages{false}; // dataset allocated with large pages

// Local mining statistics
std::atomic<uint64_t> g_total_hashes{0};
std::atomic<uint64_t> g_blocks_found{0};
std::atomic<int> g_last_threads{0};
std::mutex g_samples_mutex;
std::deque<std::pair<int64_t, uint64_t>> g_samples; // (ms since epoch, total hashes)

int64_t NowMs()
{
    return std::chrono::duration_cast<std::chrono::milliseconds>(std::chrono::steady_clock::now().time_since_epoch()).count();
}

void RecordSample()
{
    const int64_t now = NowMs();
    std::lock_guard<std::mutex> lock(g_samples_mutex);
    if (!g_samples.empty() && now - g_samples.back().first < 500) return;
    g_samples.emplace_back(now, g_total_hashes.load(std::memory_order_relaxed));
    while (!g_samples.empty() && now - g_samples.front().first > 60000) g_samples.pop_front();
}

randomx_cache* AllocCache()
{
    randomx_cache* c = randomx_alloc_cache(g_flags);
    if (!c) {
        // Retry without JIT (e.g. if executable memory is not available).
        g_flags = static_cast<randomx_flags>(g_flags & ~RANDOMX_FLAG_JIT & ~RANDOMX_FLAG_SECURE);
        c = randomx_alloc_cache(g_flags);
    }
    if (!c) throw std::runtime_error("RandomX: unable to allocate cache");
    return c;
}

randomx_cache* GetCache(int version)
{
    std::call_once(g_flags_once, [] { g_flags = randomx_get_flags(); });
    CacheSlot& slot = g_caches[version >= 2 ? 1 : 0];
    std::call_once(slot.once, [&slot, version] {
        slot.cache = AllocCache();
        if (version >= 2) {
            const auto& key = RandomXKeyV2();
            randomx_init_cache(slot.cache, key.data(), key.size());
        } else {
            randomx_init_cache(slot.cache, TRAPCOIN_RANDOMX_KEY, std::strlen(TRAPCOIN_RANDOMX_KEY));
        }
        LogInfo("RandomX v%d cache initialized (flags=%d)\n", version, int(g_flags));
    });
    return slot.cache;
}

struct LightVM {
    randomx_vm* vm[2]{nullptr, nullptr};
    ~LightVM()
    {
        for (auto* v : vm)
            if (v) randomx_destroy_vm(v);
    }
};
thread_local LightVM t_light_vm;

randomx_dataset* GetDataset(int threads, int version)
{
    std::lock_guard<std::mutex> lock(g_dataset_mutex);
    if (g_dataset && g_dataset_version == version) return g_dataset;
    if (g_dataset_failed) return nullptr;
    randomx_cache* cache = GetCache(version);
    randomx_dataset* ds = g_dataset;
    if (!ds) {
        // Large pages make RandomX much faster (fewer TLB misses). On Windows they need the
        // "Lock pages in memory" right (running XMRig once as administrator grants it).
        ds = randomx_alloc_dataset(static_cast<randomx_flags>(g_flags | RANDOMX_FLAG_LARGE_PAGES));
        if (ds) {
            g_large_pages = true;
            LogInfo("RandomX: dataset uses large pages\n");
        } else {
            LogInfo("RandomX: large pages not available, using normal pages (slower)\n");
            ds = randomx_alloc_dataset(g_flags);
        }
    }
    if (!ds) {
        LogInfo("RandomX: could not allocate the 2 GiB dataset, mining in light mode\n");
        g_dataset_failed = true;
        return nullptr;
    }
    LogInfo("RandomX: building v%d dataset with %d threads...\n", version, threads);
    const unsigned long count = randomx_dataset_item_count();
    std::vector<std::thread> workers;
    for (int t = 0; t < threads; ++t) {
        const unsigned long start = count * t / threads;
        const unsigned long end = count * (t + 1) / threads;
        workers.emplace_back([ds, cache, start, end] { randomx_init_dataset(ds, cache, start, end - start); });
    }
    for (auto& w : workers) w.join();
    g_dataset = ds;
    g_dataset_version = version;
    LogInfo("RandomX: dataset ready\n");
    return g_dataset;
}

} // namespace

int RandomXVersion(const CBlockHeader& header, const Consensus::Params& params)
{
    return int64_t{header.nTime} >= params.nRandomXv2Time ? 2 : 1;
}

const std::array<unsigned char, 32>& RandomXKeyV2()
{
    static const std::array<unsigned char, 32> key = [] {
        std::array<unsigned char, 32> k;
        CSHA256().Write(reinterpret_cast<const unsigned char*>(TRAPCOIN_RANDOMX_KEY_V2_PREIMAGE),
                        std::strlen(TRAPCOIN_RANDOMX_KEY_V2_PREIMAGE)).Finalize(k.data());
        return k;
    }();
    return key;
}

std::array<unsigned char, 80> RandomXHashingBlob(const CBlockHeader& header, int version)
{
    DataStream ss{};
    ss << header;
    if (ss.size() != 80) throw std::runtime_error("RandomX: unexpected header size");
    const auto* h = reinterpret_cast<const unsigned char*>(ss.data());
    std::array<unsigned char, 80> out;
    if (version >= 2) {
        std::memcpy(out.data(), h, 39);
        std::memcpy(out.data() + 39, h + 76, 4);
        std::memcpy(out.data() + 43, h + 39, 37);
    } else {
        std::memcpy(out.data(), h, 80);
    }
    return out;
}

LocalMiningStats GetLocalMiningStats()
{
    LocalMiningStats st;
    st.total_hashes = g_total_hashes.load();
    st.blocks_found = g_blocks_found.load();
    st.threads = g_last_threads.load();
    std::lock_guard<std::mutex> lock(g_samples_mutex);
    const int64_t now = NowMs();
    if (!g_samples.empty() && now - g_samples.back().first < 15000) {
        st.active = true;
        const auto& a = g_samples.front();
        const auto& b = g_samples.back();
        if (b.first > a.first) st.hashps = double(b.second - a.second) * 1000.0 / double(b.first - a.first);
    }
    return st;
}

uint256 GetRandomXHash(const CBlockHeader& header, const Consensus::Params& params)
{
    const int version = RandomXVersion(header, params);
    randomx_cache* cache = GetCache(version);
    randomx_vm*& vm = t_light_vm.vm[version >= 2 ? 1 : 0];
    if (!vm) {
        vm = randomx_create_vm(g_flags, cache, nullptr);
        if (!vm) throw std::runtime_error("RandomX: unable to create VM");
    }
    const auto input = RandomXHashingBlob(header, version);
    uint256 out;
    randomx_calculate_hash(vm, input.data(), input.size(), out.data());
    return out;
}

bool MineRandomX(CBlockHeader& header, const Consensus::Params& params, uint64_t& max_tries,
                 const std::function<bool()>& should_stop, int threads, bool fast_mode)
{
    const auto target = DeriveTarget(header.nBits, params.powLimit);
    if (!target) return false;
    if (max_tries == 0) return false;
    threads = std::clamp(threads, 1, 256);

    const int version = RandomXVersion(header, params);
    randomx_cache* cache = GetCache(version);
    randomx_dataset* ds = fast_mode ? GetDataset(threads, version) : nullptr;
    const int nonce_offset = RandomXNonceOffset(version);
    g_last_threads = threads;
    const randomx_flags vm_flags = ds ? static_cast<randomx_flags>(g_flags | RANDOMX_FLAG_FULL_MEM) : g_flags;

    const auto base = RandomXHashingBlob(header, version);
    const uint64_t start_nonce = header.nNonce;
    const uint64_t limit = max_tries;

    std::atomic<bool> found{false};
    std::atomic<bool> stop{false};
    std::atomic<uint64_t> tries{0};
    std::atomic<uint32_t> found_nonce{0};
    std::atomic<int> vm_failures{0};

    auto worker = [&](int id) {
        randomx_vm* vm{nullptr};
        if (ds && g_large_pages) vm = randomx_create_vm(static_cast<randomx_flags>(vm_flags | RANDOMX_FLAG_LARGE_PAGES), nullptr, ds);
        if (!vm) vm = randomx_create_vm(vm_flags, ds ? nullptr : cache, ds);
        if (!vm) {
            ++vm_failures;
            return;
        }
        auto buf = base;
        uint256 hash;
        for (uint64_t i = id; !found.load(std::memory_order_relaxed) && !stop.load(std::memory_order_relaxed); i += threads) {
            const uint64_t nonce = start_nonce + i;
            if (nonce > 0xffffffffULL) break;
            if (tries.fetch_add(1, std::memory_order_relaxed) >= limit) break;
            if (id == 0 && (i % 64) == 0) {
                RecordSample();
                if (should_stop()) {
                    stop = true;
                    break;
                }
            }
            WriteLE32(buf.data() + nonce_offset, static_cast<uint32_t>(nonce));
            randomx_calculate_hash(vm, buf.data(), buf.size(), hash.data());
            g_total_hashes.fetch_add(1, std::memory_order_relaxed);
            if (UintToArith256(hash) <= *target) {
                bool expected{false};
                if (found.compare_exchange_strong(expected, true)) found_nonce = static_cast<uint32_t>(nonce);
                break;
            }
        }
        randomx_destroy_vm(vm);
    };

    std::vector<std::thread> pool;
    for (int t = 0; t < threads; ++t) pool.emplace_back(worker, t);
    for (auto& t : pool) t.join();

    if (vm_failures.load() == threads) throw std::runtime_error("RandomX: unable to create mining VM");

    const uint64_t used = std::min<uint64_t>(tries.load(), limit);
    max_tries -= used;

    RecordSample();
    if (found) {
        header.nNonce = found_nonce;
        ++g_blocks_found;
        return true;
    }
    if (!stop && max_tries > 0) header.nNonce = 0xffffffff; // nonce space exhausted
    return false;
}
