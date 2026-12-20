// Spare device memory behind VMA (MKW_VK_SPARE_MIB, default 512 on an integrated GPU, 0 = off): VMA's own
// vkAllocateMemory and vkFreeMemory (vk_device.c timed_alloc/timed_free; the main allocator's and the ASTC scratch
// allocator's) go through here. A block VMA frees is kept, up to 16 of each kind (size, type, priority, allocate
// flags) asked for in the last 2 minutes and up to the cap, and the next request of its kind takes it in microseconds instead
// of a new VkDeviceMemory; the rest are freed on the "vk spare" thread, not on the freeing one. A dedicated request
// (VkMemoryDedicatedAllocateInfo) whose image or buffer does not require dedicated memory takes the smallest spare of
// its type that holds it with at most half again its size to spare. Kinds under 16 MiB (VMA's first, smaller blocks of
// a type) are left to the driver. MKW_VK_SPARE_AHEAD=1 also makes spares from the driver on that thread (off: see
// spare_main).
//
// Why: on the BC-250 the "VRAM" heap is system RAM (a 512 MiB carve-out; RADV's device-local heap is GTT), so every new
// VkDeviceMemory is pages the kernel must find. amdgpu's TTM pool asks for 2-4 MiB pages first, and with the game's
// 8 GB working set in 15 GB the kernel compacts memory for them: 100-450 ms for one 32-64 MiB allocation, 78 % of it
// in __alloc_pages_direct_compact -> compact_zone -> migrate_pages and 17 % in direct reclaim (perf kernel stacks and
// /proc/vmstat around each call, split2-ko-trace2, 20/12/2026), against 6 ms with memory to spare. Every frame over
// 100 ms of the 2P Knockout Tour races in two traced runs (8 of 8) was such an allocation. amdgpu holds the process's
// page-table reservation while it populates the new buffer object, and every vkQueueSubmit2 needs it, so the stall
// reaches the replay from any thread: only fewer allocations help, not other threads (split2-ko-spare3a).
// This pool covers the free-then-allocate-again part: at Knockout section changes VMA frees ~40 blocks and asks for
// as many again (~1.3 GB, more than the kernel keeps free). The rest, net growth, is the kernel's to make cheap: on
// the BC-250, vm.watermark_scale_factor 150 + vm.compaction_proactiveness 80 (/etc/sysctl.d/99-compaction.conf).
// 2P Knockout in-race frames >= 100 ms: 10 and 8 without either; 5 and 8 with this pool alone (it handed out 39 of
// 165 blocks); 3 with the sysctls alone (worst 319 ms, at the section changes); 1 and 2 with both (worst 122/110 ms).
//
// The headroom thread (vk_headroom.c) makes VMA blocks ahead: there a miss fails at once (VMA's allocation fails and
// the top-up waits for its next round) instead of compacting under VMA's block-vector lock.
// Memory handed out again holds what it held: Vulkan leaves new memory's contents undefined, and VMA reuses the bytes of
// freed allocations inside its blocks the same way. Frees are not kept with VK_EXT_pageable_device_local_memory
// (vk_mem_prio.c changes a block's priority while it lives).
#include <math.h>
#include <stdlib.h>
#include <string.h>

#include "cfg.h"
#include "host.h"
#include "vk.h"
#include "platform/platform.h"

#define SP_SIGS 24
// Spares per kind at most: at a Knockout Tour course change VMA freed 42 blocks of its two 32 MiB kinds in a minute and
// asked for 23 again in the next two (split2-ko-spare4a, where 4 a kind kept 10 of them).
#define SP_PER 16
#define SP_IDLE_NS (120ull * 1000000000ull)   // a kind not asked for this long gives its spares back
#define SP_MIN (16ull << 20)      // smaller kinds are not kept: VMA's first, smaller blocks of a type at boot
#define SP_TRACK 8192             // VkDeviceMemory handles VMA holds that came from here or match a kind (power of 2)
#define SP_FREEQ 64

typedef struct {
    uint32_t type, flags;
    float prio;
    VkDeviceSize size;
} Key;

typedef struct {
    int used, dclass;             // dclass: learned from a dedicated request (its size rounded up)
    Key k;
    VkDeviceMemory spare[SP_PER];
    int n, target;
    uint64_t last_ns;
    double demand;                // requests, halved every 60 s: the order the spare thread fills kinds in
    int64_t hits, dhits, misses, recycled, made;
} Sig;

static struct {
    int on, stop, started;
    VkDeviceSize cap, held;      // spare bytes allowed and held
    PlatMutex lock;
    PlatEvent ev;
    Sig sig[SP_SIGS];
    uint64_t trk_h[SP_TRACK];    // handle (0 empty, 1 removed)
    uint8_t trk_s[SP_TRACK];     // its kind + 1
    VkDeviceMemory freeq[SP_FREEQ];
    int nfree;
    int64_t failed_bg, passed;   // headroom-thread misses refused; requests not served (other chains, too big)
    int64_t frees, frees_kind;   // VMA's frees; of memory of a kind
    int ahead;                   // MKW_VK_SPARE_AHEAD=1: the thread also makes spares from the driver
    uint32_t has_pageable;
    VkDevice dev;
    PlatThread *thread;
} S = {.lock = PLAT_MUTEX_INIT};

uint32_t vk_headroom_tid(void);

static int key_eq(const Key *a, const Key *b) {
    return a->type == b->type && a->size == b->size && a->flags == b->flags && a->prio == b->prio;
}

// The request's kind, and its dedicated image or buffer; 0 for a chain this does not know (export, import, ...).
static int parse(const VkMemoryAllocateInfo *in, Key *k, VkImage *img, VkBuffer *buf) {
    k->type = in->memoryTypeIndex, k->size = in->allocationSize, k->flags = 0, k->prio = 0.5f;
    *img = VK_NULL_HANDLE, *buf = VK_NULL_HANDLE;
    for (const VkBaseInStructure *p = in->pNext; p; p = p->pNext) {
        if (p->sType == VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_FLAGS_INFO) {
            const VkMemoryAllocateFlagsInfo *f = (const VkMemoryAllocateFlagsInfo *)p;
            if (f->flags & VK_MEMORY_ALLOCATE_DEVICE_MASK_BIT) return 0;
            k->flags = f->flags;
        } else if (p->sType == VK_STRUCTURE_TYPE_MEMORY_PRIORITY_ALLOCATE_INFO_EXT) {
            k->prio = ((const VkMemoryPriorityAllocateInfoEXT *)p)->priority;
        } else if (p->sType == VK_STRUCTURE_TYPE_MEMORY_DEDICATED_ALLOCATE_INFO) {
            const VkMemoryDedicatedAllocateInfo *d = (const VkMemoryDedicatedAllocateInfo *)p;
            *img = d->image, *buf = d->buffer;
        } else {
            return 0;
        }
    }
    return 1;
}

static uint32_t trk_hash(uint64_t h) { return (uint32_t)((h * 0x9E3779B97F4A7C15ull) >> 40) & (SP_TRACK - 1); }

static void trk_put(VkDeviceMemory m, int si) {   // S.lock held
    uint64_t h = (uint64_t)m;
    uint32_t i = trk_hash(h), tomb = UINT32_MAX;
    for (uint32_t n = 0; n < SP_TRACK; n++, i = (i + 1) & (SP_TRACK - 1)) {
        if (S.trk_h[i] == h) {
            S.trk_s[i] = (uint8_t)(si + 1);
            return;
        }
        if (S.trk_h[i] == 1 && tomb == UINT32_MAX) tomb = i;
        if (!S.trk_h[i]) {
            if (tomb != UINT32_MAX) i = tomb;
            S.trk_h[i] = h, S.trk_s[i] = (uint8_t)(si + 1);
            return;
        }
    }
    if (tomb != UINT32_MAX) S.trk_h[tomb] = h, S.trk_s[tomb] = (uint8_t)(si + 1);
}

static int trk_take(VkDeviceMemory m) {   // S.lock held: its kind, -1 when not tracked
    uint64_t h = (uint64_t)m;
    uint32_t i = trk_hash(h);
    for (uint32_t n = 0; n < SP_TRACK && S.trk_h[i]; n++, i = (i + 1) & (SP_TRACK - 1))
        if (S.trk_h[i] == h) {
            S.trk_h[i] = 1;
            return S.trk_s[i] - 1;
        }
    return -1;
}

static int sig_find(const Key *k) {
    for (int i = 0; i < SP_SIGS; i++)
        if (S.sig[i].used && key_eq(&S.sig[i].k, k)) return i;
    return -1;
}

static int sig_learn(const Key *k, int dclass, uint64_t now) {   // S.lock held; -1 when the table is full
    int i = sig_find(k);
    if (i >= 0) return i;
    int victim = -1;
    for (i = 0; i < SP_SIGS; i++) {
        if (!S.sig[i].used) break;
        if (!S.sig[i].n && (victim < 0 || S.sig[i].last_ns < S.sig[victim].last_ns)) victim = i;
    }
    if (i == SP_SIGS) {
        if (victim < 0 || now - S.sig[victim].last_ns < SP_IDLE_NS) return -1;
        i = victim;
    }
    memset(&S.sig[i], 0, sizeof S.sig[i]);
    S.sig[i].used = 1, S.sig[i].k = *k, S.sig[i].dclass = dclass, S.sig[i].last_ns = now;
    return i;
}

static VkDeviceMemory pop_spare(int si) {   // S.lock held
    Sig *s = &S.sig[si];
    if (!s->n) return VK_NULL_HANDLE;
    VkDeviceMemory m = s->spare[--s->n];
    S.held -= s->k.size;
    return m;
}

static double demand_now(const Sig *s, uint64_t now) {   // S.lock held
    double dt = now > s->last_ns ? (double)(now - s->last_ns) / 1e9 : 0.0;
    return s->demand * exp2(-dt / 60.0);
}

static void requested(Sig *s, uint64_t now) {   // S.lock held
    s->demand = demand_now(s, now) + 1.0;
    s->last_ns = now;
}

static int requires_dedicated(VkDevice d, VkImage img, VkBuffer buf) {
    VkMemoryDedicatedRequirements dr = {.sType = VK_STRUCTURE_TYPE_MEMORY_DEDICATED_REQUIREMENTS};
    VkMemoryRequirements2 r = {.sType = VK_STRUCTURE_TYPE_MEMORY_REQUIREMENTS_2, .pNext = &dr};
    if (img) {
        VkImageMemoryRequirementsInfo2 ii = {.sType = VK_STRUCTURE_TYPE_IMAGE_MEMORY_REQUIREMENTS_INFO_2, .image = img};
        vkGetImageMemoryRequirements2(d, &ii, &r);
    } else if (buf) {
        VkBufferMemoryRequirementsInfo2 bi = {.sType = VK_STRUCTURE_TYPE_BUFFER_MEMORY_REQUIREMENTS_INFO_2, .buffer = buf};
        vkGetBufferMemoryRequirements2(d, &bi, &r);
    } else {
        return 0;
    }
    return dr.requiresDedicatedAllocation != VK_FALSE;
}

int vk_spare_on(void) { return S.on && !S.stop; }

// VMA asks for device memory: 1 when a spare was handed out (*mem set), 0 to allocate it (vk_spare_note then), -1 to
// fail it (the headroom thread, with no spare: no compaction under VMA's lock there).
int vk_spare_alloc(VkDevice d, const VkMemoryAllocateInfo *info, VkDeviceMemory *mem) {
    if (!vk_spare_on()) return 0;
    Key k;
    VkImage img;
    VkBuffer buf;
    if (!parse(info, &k, &img, &buf)) {
        plat_inc64(&S.passed);
        return 0;
    }
    int dedicated = img || buf, bg = plat_thread_id() == vk_headroom_tid();
    if (k.size < (dedicated ? (8ull << 20) : SP_MIN) || (dedicated && requires_dedicated(d, img, buf))) return 0;
    uint64_t now = plat_now_ns();
    VkDeviceMemory m = VK_NULL_HANDLE;
    int si = -1;
    plat_mutex_lock(&S.lock);
    if (!dedicated) {
        si = bg ? sig_find(&k) : sig_learn(&k, 0, now);
        if (si >= 0) {
            Sig *s = &S.sig[si];
            if (!bg) requested(s, now);
            m = pop_spare(si);
            if (m) {
                s->hits++;
                trk_put(m, si);
            } else if (!bg) {
                s->misses++;
                // 1 from the first miss; one more on each miss of a kind asked for again (demand 2 or more)
                if (!s->target || (s->target < SP_PER && s->demand >= 2.0)) s->target++;
            }
        }
    } else {
        int best = -1;
        for (int i = 0; i < SP_SIGS; i++) {
            const Sig *s = &S.sig[i];
            if (s->used && s->n && s->k.type == k.type && s->k.prio == k.prio && (s->k.flags & k.flags) == k.flags &&
                s->k.size >= k.size && s->k.size <= k.size + k.size / 2 &&
                (best < 0 || s->k.size < S.sig[best].k.size))
                best = i;
        }
        if (best >= 0) {
            si = best;
            m = pop_spare(si);
            S.sig[si].dhits++;
            requested(&S.sig[si], now);
            trk_put(m, si);
        } else if (!bg && k.size >= (16ull << 20) && k.size <= (64ull << 20)) {
            Key ck = k;
            ck.size = (k.size + (32ull << 20) - 1) & ~((32ull << 20) - 1);
            int ci = sig_learn(&ck, 1, now);
            if (ci >= 0) {
                requested(&S.sig[ci], now);
                S.sig[ci].misses++;
                if (!S.sig[ci].target) S.sig[ci].target = 1;
            }
        }
    }
    plat_mutex_unlock(&S.lock);
    if (m || !bg) plat_event_set(&S.ev);   // a spare to make again, or a kind to make
    if (m) {
        *mem = m;
        return 1;
    }
    if (bg) {
        plat_inc64(&S.failed_bg);
        return -1;
    }
    return 0;
}

// VMA's own allocation went to the driver and got mem: tracked when it matches a kind, so its free can keep it.
void vk_spare_note(const VkMemoryAllocateInfo *info, VkDeviceMemory mem) {
    if (!vk_spare_on() || !mem) return;
    Key k;
    VkImage img;
    VkBuffer buf;
    if (!parse(info, &k, &img, &buf) || img || buf || k.size < SP_MIN) return;
    plat_mutex_lock(&S.lock);
    int si = sig_find(&k);
    if (si >= 0) trk_put(mem, si);
    plat_mutex_unlock(&S.lock);
}

// VMA frees device memory: 1 when it was kept (a spare again) or left to the spare thread to free.
int vk_spare_free(VkDevice d, VkDeviceMemory mem) {
    (void)d;
    if (!S.on || !mem) return 0;
    plat_mutex_lock(&S.lock);
    int si = trk_take(mem), kept = 0;
    S.frees++;
    if (!S.stop) {
        if (si >= 0 && !S.has_pageable) {
            Sig *s = &S.sig[si];
            S.frees_kind++;
            // kept while its kind was asked for lately, up to SP_PER and the cap (a kind's target is only the thread's)
            if (s->used && s->n < SP_PER && S.held + s->k.size <= S.cap && plat_now_ns() - s->last_ns < SP_IDLE_NS) {
                s->spare[s->n++] = mem, S.held += s->k.size, s->recycled++;
                kept = 1;
            }
        }
        if (!kept && S.nfree < SP_FREEQ) S.freeq[S.nfree++] = mem, kept = 2;
    }
    plat_mutex_unlock(&S.lock);
    if (kept == 2) plat_event_set(&S.ev);
    return kept != 0;
}

static VkResult real_alloc(const VkCtx *c, const Key *k, VkDeviceMemory *m) {
    VkMemoryPriorityAllocateInfoEXT pr = {.sType = VK_STRUCTURE_TYPE_MEMORY_PRIORITY_ALLOCATE_INFO_EXT, .priority = k->prio};
    VkMemoryAllocateFlagsInfo fl = {.sType = VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_FLAGS_INFO, .flags = k->flags};
    VkMemoryAllocateInfo ai = {.sType = VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO, .allocationSize = k->size,
                               .memoryTypeIndex = k->type};
    const void **tail = &ai.pNext;
    if (c->has_memory_priority) *tail = &pr, tail = (const void **)&pr.pNext;
    if (k->flags) *tail = &fl;
    uint64_t t0 = plat_now_ns();
    VkResult r = vkAllocateMemory(c->device, &ai, NULL, m);
    spike_add(SPK_ALLOC, plat_now_ns() - t0), spike_add(SPK_ALLOC_N, 1), spike_add(SPK_ALLOC_B, k->size);
    return r;
}

static void log_stats(const char *when) {
    char b[1024];
    int n = 0;
    int64_t h = 0, dh = 0, mi = 0, rc = 0, mk = 0;
    plat_mutex_lock(&S.lock);
    for (int i = 0; i < SP_SIGS && n < (int)sizeof b - 96; i++) {
        const Sig *s = &S.sig[i];
        if (!s->used) continue;
        h += s->hits, dh += s->dhits, mi += s->misses, rc += s->recycled, mk += s->made;
        if (s->hits || s->dhits || s->misses || s->n)
            n += snprintf(b + n, sizeof b - (size_t)n, " [type %u %.0f MiB%s: %d/%d held, %lld+%lld hits, %lld misses, "
                          "%lld back]", s->k.type, s->k.size / 1048576.0, s->dclass ? " class" : "", s->n, s->target,
                          (long long)s->hits, (long long)s->dhits, (long long)s->misses, (long long)s->recycled);
    }
    VkDeviceSize held = S.held;
    plat_mutex_unlock(&S.lock);
    rt_log("vk: spare memory%s: %lld handed out (%lld for dedicated requests), %lld misses, %lld kept of %lld VMA frees "
           "(%lld of a kind), %lld made ahead, %lld headroom misses refused, %lld other chains; %.0f of %.0f MiB held;%s",
           when, (long long)(h + dh), (long long)dh, (long long)mi, (long long)rc, (long long)S.frees,
           (long long)S.frees_kind, (long long)mk, (long long)S.failed_bg, (long long)S.passed, held / 1048576.0,
           S.cap / 1048576.0, n ? b : " no kinds yet");
}

static void spare_main(void *arg) {
    (void)arg;
    plat_thread_background();
    plat_thread_priority(PLAT_PRIO_BELOW_NORMAL);
    uint64_t next_log = plat_now_ns() + 60000000000ull;
    for (;;) {
        plat_event_wait_ns(&S.ev, 250000000ull);
        const VkCtx *c = vk_ctx();
        // frees left by VMA's threads
        for (;;) {
            plat_mutex_lock(&S.lock);
            VkDeviceMemory m = S.nfree ? S.freeq[--S.nfree] : VK_NULL_HANDLE;
            plat_mutex_unlock(&S.lock);
            if (!m) break;
            vkFreeMemory(S.dev, m, NULL);
        }
        plat_mutex_lock(&S.lock);
        int stop = S.stop;
        plat_mutex_unlock(&S.lock);
        if (stop || !c || !c->vma) {
            if (stop) return;
            continue;
        }
        uint64_t now = plat_now_ns();
        // A kind not asked for lately gives its spares back, one a round.
        for (int i = 0; i < SP_SIGS; i++) {
            plat_mutex_lock(&S.lock);
            Sig *s = &S.sig[i];
            VkDeviceMemory drop = VK_NULL_HANDLE;
            if (s->used && now - s->last_ns > SP_IDLE_NS) s->target = 0, drop = pop_spare(i);
            plat_mutex_unlock(&S.lock);
            if (drop) vkFreeMemory(c->device, drop, NULL);
        }
        // MKW_VK_SPARE_AHEAD=1: spares made from the driver too, kinds by demand, each kind's first spare first. Off by
        // default: amdgpu holds the process's page-table reservation while it populates a new buffer object, and
        // vkQueueSubmit2 needs it, so a spare made here held up the replay's next submit as long as a miss on the
        // replay thread would have (227-291 ms submits behind 231-295 ms spares, split2-ko-spare3a: 10 frames over
        // 100 ms against 3-5), and made more allocations than the misses it saved.
        int order[SP_SIGS], no = 0;
        if (S.ahead) {
            plat_mutex_lock(&S.lock);
            for (int i = 0; i < SP_SIGS; i++)
                if (S.sig[i].used && S.sig[i].target) order[no++] = i;
            for (int a = 1; a < no; a++)
                for (int b = a; b > 0 && demand_now(&S.sig[order[b]], now) > demand_now(&S.sig[order[b - 1]], now);
                     b--) {
                    int t = order[b];
                    order[b] = order[b - 1], order[b - 1] = t;
                }
            plat_mutex_unlock(&S.lock);
        }
        for (int r = 0; r < 2 * no; r++) {
            int i = order[r % no], pass = r / no;   // pass 0: up to one spare each; pass 1: up to the target
            Key k;
            int want = 0;
            plat_mutex_lock(&S.lock);
            Sig *s = &S.sig[i];
            int goal = pass ? s->target : (s->target < 1 ? s->target : 1);
            if (s->used && s->n < goal && S.held + s->k.size <= S.cap) want = 1, k = s->k;
            plat_mutex_unlock(&S.lock);
            if (!want) continue;
            // Up to the spare cap past the heap's budget (VMA's view: the driver's usage, spares included, under
            // MKW_GPU_MEM_LIMIT): a 2P race keeps heap 1 at 90-99 % of it. The cap bounds what spares add to it.
            VmaBudget b[VK_MAX_MEMORY_HEAPS];
            vmaGetHeapBudgets(c->vma, b);
            const VmaBudget *hb = &b[c->mem_props.memoryTypes[k.type].heapIndex];
            if (hb->budget && hb->usage + k.size > hb->budget + S.cap) continue;
            VkDeviceMemory m;
            if (real_alloc(c, &k, &m) != VK_SUCCESS) continue;
            plat_mutex_lock(&S.lock);
            s = &S.sig[i];
            int keep = !S.stop && s->used && key_eq(&s->k, &k) && s->n < goal && S.held + k.size <= S.cap;
            if (keep) s->spare[s->n++] = m, S.held += k.size, s->made++;
            plat_mutex_unlock(&S.lock);
            if (!keep) vkFreeMemory(c->device, m, NULL);
        }
        if (now >= next_log) {
            next_log = now + 60000000000ull;
            log_stats("");
        }
    }
}

void vk_spare_start(void) {
    const VkCtx *c = vk_ctx();
    if (S.started || !c) return;
    const char *e = cfg_get("MKW_VK_SPARE_MIB");
    uint64_t mib = c->props.deviceType == VK_PHYSICAL_DEVICE_TYPE_INTEGRATED_GPU ? 512 : 0;
    if (e && *e) mib = strtoull(e, NULL, 10);
    if (mib > 2048) mib = 2048;
    S.cap = (VkDeviceSize)mib << 20;
    S.has_pageable = c->has_pageable;
    S.dev = c->device;
    S.ahead = cfg_get("MKW_VK_SPARE_AHEAD") && atoi(cfg_get("MKW_VK_SPARE_AHEAD")) > 0;
    if (!S.cap) {
        rt_log("vk: spare memory off (MKW_VK_SPARE_MIB=0)");
        return;
    }
    plat_event_init(&S.ev, 0, 0);
    S.on = 1;
    if (!(S.thread = plat_thread_new(spare_main, NULL, "vk spare"))) {
        S.on = 0;
        rt_log("vk: spare memory: no thread, off");
        return;
    }
    S.started = 1;
    rt_log("vk: spare memory: up to %llu MiB of the blocks VMA frees kept for its next ones%s%s (MKW_VK_SPARE_MIB)",
           (unsigned long long)mib, S.ahead ? ", and made ahead on a background thread (MKW_VK_SPARE_AHEAD)" : "",
           S.has_pageable ? "; frees not kept (pageable device-local memory)" : "");
}

// Before the allocator goes: no more handing out or keeping, the spares and queued frees freed, the thread gone.
void vk_spare_stop(void) {
    if (!S.started) return;
    log_stats(" at exit");
    plat_mutex_lock(&S.lock);
    S.stop = 1;
    plat_mutex_unlock(&S.lock);
    plat_event_set(&S.ev);
    // It sees stop at its next wake, after freeing the queue (an allocation it was making is freed then too).
    if (S.thread && !plat_thread_join_ns(S.thread, 2000000000ull)) rt_log("vk: spare memory: the thread did not stop");
    else S.thread = NULL;
    plat_mutex_lock(&S.lock);
    for (int i = 0; i < SP_SIGS; i++)
        while (S.sig[i].n) vkFreeMemory(S.dev, S.sig[i].spare[--S.sig[i].n], NULL);
    for (; S.nfree; S.nfree--) vkFreeMemory(S.dev, S.freeq[S.nfree - 1], NULL);
    S.held = 0;
    plat_mutex_unlock(&S.lock);
}
