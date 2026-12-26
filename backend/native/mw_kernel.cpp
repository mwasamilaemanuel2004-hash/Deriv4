// MWASA execution kernel: pure computation, no I/O, no network, no clock.
//
// Everything here is a function of its arguments. That is a security property, not an
// accident: an execution kernel that can open a socket can send an order, and no amount of
// risk code above it would matter. The gateway remains the only component that talks to a
// venue, and it must consult Hard Risk before calling anything in this file.
//
// Prices and sizes are integers in the venue's tick and lot units. Floating point in an
// execution path produces a 1e-9 discrepancy that becomes a rejected order at the venue, or
// worse, a fill at a price nobody intended. Integers cannot drift.
//
// The algorithms are public practice: walking a book level by level to estimate
// immediate-or-cancel cost, price collars, and tick-grid validation. Nothing here is taken
// from any firm's internal system.

#include <cstdint>

#if defined(_WIN32)
#define MWASA_EXPORT extern "C" __declspec(dllexport)
#else
#define MWASA_EXPORT extern "C" __attribute__((visibility("default")))
#endif

extern "C" {

struct mw_level {
    int64_t price;  // ticks
    int64_t size;   // lots
};

// Walk the ask side for a buy of `quantity`, cheapest first.
// Writes the filled quantity and the notional (ticks * lots) consumed.
// Returns 0 on success, -1 on invalid input (null, negative, unsorted book).
MWASA_EXPORT int mw_walk_asks(const mw_level* levels, int32_t count, int64_t quantity,
                              int64_t* filled, int64_t* notional) {
    if (levels == nullptr || filled == nullptr || notional == nullptr) return -1;
    if (count < 0 || quantity < 0) return -1;
    *filled = 0;
    *notional = 0;
    int64_t remaining = quantity;
    for (int32_t i = 0; i < count && remaining > 0; ++i) {
        const mw_level& level = levels[i];
        if (level.price <= 0 || level.size <= 0) return -1;
        if (i > 0 && level.price < levels[i - 1].price) return -1;  // book must be sorted
        const int64_t take = level.size < remaining ? level.size : remaining;
        *filled += take;
        *notional += take * level.price;
        remaining -= take;
    }
    return 0;
}

// Mirror of mw_walk_asks for a sell into bids, best (highest) bid first.
MWASA_EXPORT int mw_walk_bids(const mw_level* levels, int32_t count, int64_t quantity,
                              int64_t* filled, int64_t* notional) {
    if (levels == nullptr || filled == nullptr || notional == nullptr) return -1;
    if (count < 0 || quantity < 0) return -1;
    *filled = 0;
    *notional = 0;
    int64_t remaining = quantity;
    for (int32_t i = 0; i < count && remaining > 0; ++i) {
        const mw_level& level = levels[i];
        if (level.price <= 0 || level.size <= 0) return -1;
        if (i > 0 && level.price > levels[i - 1].price) return -1;
        const int64_t take = level.size < remaining ? level.size : remaining;
        *filled += take;
        *notional += take * level.price;
        remaining -= take;
    }
    return 0;
}

// Pre-trade checks, returning a bitmask of refusals so the caller reports every reason.
//   1 quantity <= 0        2 quantity above cap       4 notional above cap
//   8 price outside collar 16 price not on tick grid
MWASA_EXPORT uint32_t mw_pretrade_check(int64_t price, int64_t quantity, int64_t tick_size,
                                        int64_t max_quantity, int64_t max_notional,
                                        int64_t reference_price, int64_t collar_bps) {
    uint32_t failures = 0;
    if (quantity <= 0) failures |= 1u;
    if (max_quantity > 0 && quantity > max_quantity) failures |= 2u;
    if (max_notional > 0 && price > 0 && quantity > max_notional / price) failures |= 4u;
    if (reference_price > 0 && collar_bps > 0 && price > 0) {
        const int64_t drift = price > reference_price ? price - reference_price
                                                      : reference_price - price;
        if (drift * 10000 > reference_price * collar_bps) failures |= 8u;
    }
    if (tick_size > 0 && price % tick_size != 0) failures |= 16u;
    return failures;
}

// Batch entry points. A single walk takes ~50 ns of work; a ctypes call costs ~1-3 us, so
// one call per book is slower than pure Python. Crossing the boundary once per batch is what
// makes native code pay: levels are contiguous and `counts` gives each book's length.
MWASA_EXPORT int mw_walk_batch(const mw_level* levels, const int32_t* counts,
                               const int64_t* quantities, int32_t books, int side,
                               int64_t* filled, int64_t* notional) {
    if (levels == nullptr || counts == nullptr || quantities == nullptr || filled == nullptr ||
        notional == nullptr)
        return -1;
    if (books < 0 || (side != 0 && side != 1)) return -1;
    int32_t offset = 0;
    for (int32_t b = 0; b < books; ++b) {
        const int32_t count = counts[b];
        if (count < 0 || quantities[b] < 0) return -1;
        int64_t remaining = quantities[b];
        int64_t got = 0;
        int64_t value = 0;
        for (int32_t i = 0; i < count && remaining > 0; ++i) {
            const mw_level& level = levels[offset + i];
            if (level.price <= 0 || level.size <= 0) return -1;
            if (i > 0) {
                const int64_t previous = levels[offset + i - 1].price;
                if (side == 0 ? level.price < previous : level.price > previous) return -1;
            }
            const int64_t take = level.size < remaining ? level.size : remaining;
            got += take;
            value += take * level.price;
            remaining -= take;
        }
        filled[b] = got;
        notional[b] = value;
        offset += count;
    }
    return 0;
}

MWASA_EXPORT int mw_pretrade_batch(const int64_t* prices, const int64_t* quantities,
                                   const int64_t* tick_sizes, const int64_t* max_quantities,
                                   const int64_t* max_notionals, const int64_t* references,
                                   const int64_t* collars_bps, int32_t count, uint32_t* masks) {
    if (prices == nullptr || quantities == nullptr || masks == nullptr) return -1;
    if (count < 0) return -1;
    for (int32_t i = 0; i < count; ++i) {
        masks[i] = mw_pretrade_check(prices[i], quantities[i], tick_sizes[i], max_quantities[i],
                                     max_notionals[i], references[i], collars_bps[i]);
    }
    return 0;
}

}  // extern "C"
