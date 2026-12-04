// Copyright (c) 2026 The TrapCoin developers
// Distributed under the MIT software license, see the accompanying
// file COPYING or http://www.opensource.org/licenses/mit-license.php.

#include <randomx_pow.h>

#include <arith_uint256.h>
#include <crypto/common.h>
#include <logging.h>
#include <pow.h>
#include <primitives/block.h>
#include <streams.h>

#include <randomx.h>

#include <algorithm>
#include <array>
#include <atomic>
#include <cstring>
#include <mutex>
#include <stdexcept>
#include <thread>
#include <vector>

namespace {

std::once_flag g_cache_once;
randomx_cache* g_cache{nullptr};
randomx_flags g_flags{RANDOMX_FLAG_DEFAULT};

std::mutex g_dataset_mutex;
randomx_dataset* g_dataset{nullptr};
bool g_dataset_failed{false};

void InitCache()
{
    g_flags = randomx_get_flags();
    g_cache = randomx_alloc_cache(g_flags);
    if (!g_cache) {
        // Retry without JIT (e.g. if executable memory is not available).
        g_flags = static_cast<randomx_flags>(g_flags & ~RANDOMX_FLAG_JIT & ~RANDOMX_FLAG_SECURE);
        g_cache = randomx_alloc_cache(g_flags);
    }
    if (!g_cache) throw std::runtime_error("RandomX: unable to allocate cache");
    randomx_init_cache(g_cache, TRAPCOIN_RANDOMX_KEY, std::strlen(TRAPCOIN_RANDOMX_KEY));
    LogInfo("RandomX cache initialized (flags=%d)\n", int(g_flags));
}

void EnsureCache() { std::call_once(g_cache_once, InitCache); }

struct LightVM {
    randomx_vm* vm{nullptr};
    ~LightVM()
    {
        if (vm) randomx_destroy_vm(vm);
    }
};
thread_local LightVM t_light_vm;

std::array<unsigned char, 80> SerializeHeader(const CBlockHeader& header)
{
    DataStream ss{};
    ss << header;
    if (ss.size() != 80) throw std::runtime_error("RandomX: unexpected header size");
    std::array<unsigned char, 80> out;
    std::memcpy(out.data(), ss.data(), 80);
    return out;
}

randomx_dataset* GetDataset(int threads)
{
    std::lock_guard<std::mutex> lock(g_dataset_mutex);
    if (g_dataset || g_dataset_failed) return g_dataset;
    EnsureCache();
    randomx_dataset* ds = randomx_alloc_dataset(g_flags);
    if (!ds) {
        LogInfo("RandomX: could not allocate the 2 GiB dataset, mining in light mode\n");
        g_dataset_failed = true;
        return nullptr;
    }
    LogInfo("RandomX: building dataset with %d threads...\n", threads);
    const unsigned long count = randomx_dataset_item_count();
    std::vector<std::thread> workers;
    for (int t = 0; t < threads; ++t) {
        const unsigned long start = count * t / threads;
        const unsigned long end = count * (t + 1) / threads;
        workers.emplace_back([ds, start, end] { randomx_init_dataset(ds, g_cache, start, end - start); });
    }
    for (auto& w : workers) w.join();
    g_dataset = ds;
    LogInfo("RandomX: dataset ready\n");
    return g_dataset;
}

} // namespace

uint256 GetRandomXHash(const CBlockHeader& header)
{
    EnsureCache();
    if (!t_light_vm.vm) {
        t_light_vm.vm = randomx_create_vm(g_flags, g_cache, nullptr);
        if (!t_light_vm.vm) throw std::runtime_error("RandomX: unable to create VM");
    }
    const auto input = SerializeHeader(header);
    uint256 out;
    randomx_calculate_hash(t_light_vm.vm, input.data(), input.size(), out.data());
    return out;
}

bool MineRandomX(CBlockHeader& header, const Consensus::Params& params, uint64_t& max_tries,
                 const std::function<bool()>& should_stop, int threads, bool fast_mode)
{
    const auto target = DeriveTarget(header.nBits, params.powLimit);
    if (!target) return false;
    if (max_tries == 0) return false;
    threads = std::clamp(threads, 1, 256);

    EnsureCache();
    randomx_dataset* ds = fast_mode ? GetDataset(threads) : nullptr;
    const randomx_flags vm_flags = ds ? static_cast<randomx_flags>(g_flags | RANDOMX_FLAG_FULL_MEM) : g_flags;

    const auto base = SerializeHeader(header);
    const uint64_t start_nonce = header.nNonce;
    const uint64_t limit = max_tries;

    std::atomic<bool> found{false};
    std::atomic<bool> stop{false};
    std::atomic<uint64_t> tries{0};
    std::atomic<uint32_t> found_nonce{0};
    std::atomic<int> vm_failures{0};

    auto worker = [&](int id) {
        randomx_vm* vm = randomx_create_vm(vm_flags, ds ? nullptr : g_cache, ds);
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
            if (id == 0 && (i % 64) == 0 && should_stop()) {
                stop = true;
                break;
            }
            WriteLE32(buf.data() + 76, static_cast<uint32_t>(nonce));
            randomx_calculate_hash(vm, buf.data(), buf.size(), hash.data());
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

    if (found) {
        header.nNonce = found_nonce;
        return true;
    }
    if (!stop && max_tries > 0) header.nNonce = 0xffffffff; // nonce space exhausted
    return false;
}
