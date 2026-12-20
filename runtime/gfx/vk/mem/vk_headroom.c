// VRAM headroom: the next VMA block of a memory type is allocated on a background thread, not on the render thread.
//
// VMA places an allocation in an existing block of its memory type and allocates a new block (vkAllocateMemory, 32 to
// 256 MiB) only when none has room. On the render thread that took 8-19 ms per block, several times in the first
// minute of play while VRAM grows (textures from create_tex, mirrors). A new VkDeviceMemory made by any other thread
// (VMA's pfnAllocate callback) wakes this thread for its memory type, which it then checks every 500 ms. A check
// allocates half a default block of that type (the largest size VMA still places in blocks, not in dedicated memory),
// or a sixteenth for a host-visible type on a discrete GPU that does not grow in bursts (anchor_size).
// When a block has that much room the allocation lands there and is freed at once. When none has, VMA allocates a new
// block here, and the allocation stays as that block's anchor: VMA deletes an empty block at the next free of its
// type (VmaBlockVector::Free, "we have another empty block"), so a spare block left empty lasted until the next
// texture went. The previous anchor is freed then, which gives its room to the render thread, so at most one anchor
// per memory type is held back.
// Under VRAM pressure no headroom is kept: the spare block counts against the budget that decides whether a pool gets
// its VRAM mirror (vk_memory.c), so while use plus two blocks passes 85% of the budget the anchor goes and nothing new
// is allocated.
// MKW_VRAM_HEADROOM=0 turns it off.

#include "cfg.h"
#include "host.h"
#include "vk.h"
#include "vk_mem_internal.h"
#include "platform/platform.h"

#define HR_PERIOD_MS 500
#define HR_SMALL_HEAP (1ull << 30)   // VMA_SMALL_HEAP_MAX_SIZE: smaller heaps use blocks of a heap eighth

static struct {
    int on, stop;
    volatile int32_t drop;      // vk_headroom_drop: the anchors go at the next wake-up
    PlatMutex lock;             // held around each top-up; vk_headroom_stop takes it before the allocator goes
    int started;
    PlatEvent ev;               // auto-reset: another thread allocated, or stop
    volatile uint32_t tid;      // the headroom thread's id
    volatile int64_t types;    // memory types a thread other than this one allocated device memory of
    volatile int64_t made;     // blocks this thread brought in
    volatile int64_t other;    // device memory of 32 MiB or more other threads allocated (VMA blocks, large dedicated)
    VmaAllocation anchor[64]; // per memory type: the allocation that keeps the newest spare block from being deleted
    VmaAllocation uma_anchor[4]; // UMA recreatable texture pool spare-block anchors (MKW_UMA_HEADROOM_BLOCKS, default 4)
    int uma_anchor_n;
} H;

static void VKAPI_PTR on_allocate(VmaAllocator a, uint32_t type, VkDeviceMemory m, VkDeviceSize size, void *user) {
    (void)a, (void)m, (void)size, (void)user;
    if (!H.on || type >= 64) return;
    if (plat_thread_id() == H.tid) {
        plat_inc64(&H.made);
        return;
    }
    if (size >= 32ull << 20) plat_inc64(&H.other);
    plat_or64(&H.types, (int64_t)(1ull << type));
    plat_event_set(&H.ev);
}

uint32_t vk_headroom_tid(void) { return __atomic_load_n(&H.tid, __ATOMIC_ACQUIRE); }   // 0 before it runs

const VmaDeviceMemoryCallbacks *vk_headroom_callbacks(void) {
    static const VmaDeviceMemoryCallbacks cb = {.pfnAllocate = on_allocate};
    H.on = !cfg_get("MKW_VRAM_HEADROOM") || cfg_bool("MKW_VRAM_HEADROOM");
    return H.on ? &cb : NULL;
}

static VkDeviceSize large_block_size(const VkCtx *c) {
    return c->vma_block_size ? c->vma_block_size : (256ull << 20);   // VMA's default preferredLargeHeapBlockSize
}

static VkDeviceSize block_size(const VkCtx *c, uint32_t type) {
    VkDeviceSize heap = c->mem_props.memoryHeaps[c->mem_props.memoryTypes[type].heapIndex].size;
    return heap <= HR_SMALL_HEAP ? heap / 8 : large_block_size(c);
}

// VRAM near its budget: what VMA cannot place there spills into system memory, a host-visible type on AMD and Intel,
// which then grows as VRAM did. The largest device-local heap is VRAM; a small one beside it is the BAR's.
static int vram_tight(const VkCtx *c) {
    VmaBudget b[VK_MAX_MEMORY_HEAPS];
    vmaGetHeapBudgets(c->vma, b);
    uint32_t v = VK_MAX_MEMORY_HEAPS;
    for (uint32_t h = 0; h < c->mem_props.memoryHeapCount && h < VK_MAX_MEMORY_HEAPS; h++)
        if (c->mem_props.memoryHeaps[h].flags & VK_MEMORY_HEAP_DEVICE_LOCAL_BIT &&
            (v == VK_MAX_MEMORY_HEAPS || c->mem_props.memoryHeaps[h].size > c->mem_props.memoryHeaps[v].size))
            v = h;
    return v < VK_MAX_MEMORY_HEAPS && b[v].budget && b[v].usage + 2 * large_block_size(c) > b[v].budget / 100 * 85;
}

// On a discrete GPU a host-visible type (system RAM, or VRAM behind the BAR) that does not grow in bursts is checked
// with a sixteenth of a block. Half of one made VMA create a whole 256 MiB block (it halves a new block, down to an
// eighth, only while the half outgrows every block it has and holds twice the request), resident or mapped in full,
// for users that on Windows are a few fixed-size buffers (merge tables, uniform snapshots, transient chunks): the spare
// blocks of types 3, 4 and 5 held 512 MiB of resident RAM and 768 MiB of commit at the title (RTX 3080 Ti, 23/11/2026).
// With a sixteenth VMA makes the block it would make for an allocation of up to 16 MiB anyway, 32-64 MiB, which keeps
// up with small allocations only. So half a block stays wherever host-visible memory grows in bursts: shadow copies
// (Linux's default, or a pool whose import failed; the title's load made ~98 MiB of them in 0.6 s) and VRAM spilling
// into system memory. VRAM keeps half a block too: the spare one then takes any allocation VMA places in blocks.
static VkDeviceSize anchor_size(const VkCtx *c, uint32_t type, VkDeviceSize block) {
    int host = (c->mem_props.memoryTypes[type].propertyFlags & VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT) != 0;
    int small = c->props.deviceType == VK_PHYSICAL_DEVICE_TYPE_DISCRETE_GPU && host &&
                !__atomic_load_n(&shadow_live, __ATOMIC_RELAXED) && !vram_tight(c);
    return small ? block / 16 : block / 2;
}

static int room(const VkCtx *c, uint32_t type, VkDeviceSize block) {
    VmaBudget b[VK_MAX_MEMORY_HEAPS];
    vmaGetHeapBudgets(c->vma, b);
    const VmaBudget *h = &b[c->mem_props.memoryTypes[type].heapIndex];
    return h->budget && h->usage + 2 * block <= h->budget / 100 * 85;
}

static void drop_anchor(const VkCtx *c, uint32_t type) {
    if (H.anchor[type]) vmaFreeMemory(c->vma, H.anchor[type]);
    H.anchor[type] = NULL;
}

static void drop_uma_anchor(const VkCtx *c) {
    for (int i = 0; i < H.uma_anchor_n; i++)
        if (H.uma_anchor[i]) vmaFreeMemory(c->vma, H.uma_anchor[i]);
    for (int i = 0; i < 4; i++) H.uma_anchor[i] = NULL;
    H.uma_anchor_n = 0;
}

static int uma_headroom_target(void) {
    static int cached = -1;
    if (cached < 0) {
        const char *e = cfg_get("MKW_UMA_HEADROOM_BLOCKS");
        int v = e && *e ? atoi(e) : 4;
        if (v < 0) v = 0;
        if (v > 4) v = 4;
        cached = v;
    }
    return cached;
}

// Keep up to 4 spare 32 MiB blocks (128 MiB max; MKW_UMA_HEADROOM_BLOCKS) ready for the UMA recreatable texture pool
// (vk_tex_image.c uma_tex_pool) on the background headroom thread so growing course textures during 2P loads never
// stall vk replay on vkAllocateMemory. Each anchor is block/2 + 4 KiB so no two anchors can share one 32 MiB block,
// leaving ~16 MiB immediately usable in each block. Stops one block short of the heap budget so it never forces a
// spill into host memory, and drops all anchors on vk_headroom_drop.
//
// A new block is always brought in BEFORE the oldest anchor is freed. VMA's default strategy tries existing blocks
// first (smallest free space first), so a probe of block/2 + 4 KiB lands in an existing block only when one still has
// a hole that big: then there is room already, the probe is freed and nothing is anchored. (Freeing the oldest anchor
// first, as ad58f7ba did, made the new anchor land straight back in the hole it left: after the boot fill no block was
// ever made ahead again, and vk replay allocated every later pool block itself.)
//
// Near the heap budget the anchors give way one at a time: no new block past 85 % of it (VRAM pressure eviction
// starts at 90 %), and the oldest anchor goes on each growth there or whenever one more block would not fit at all.
// Dropping all four at the budget and refilling them as soon as eviction made room (89c03b4f) churned 4-block fills
// and drops all through a 2P race, whose heap 1 sits at 90-99 % of its 4608 MiB.
static void release_oldest_uma(const VkCtx *c) {
    if (!H.uma_anchor_n) return;
    vmaFreeMemory(c->vma, H.uma_anchor[0]);
    for (int i = 1; i < H.uma_anchor_n; i++) H.uma_anchor[i - 1] = H.uma_anchor[i];
    H.uma_anchor_n--;
    H.uma_anchor[H.uma_anchor_n] = NULL;
}

static void top_up_uma(const VkCtx *c) {
    int target = uma_headroom_target();
    if (!target) {
        drop_uma_anchor(c);
        return;
    }
    uint32_t type = 0;
    VkDeviceSize block = 0;
    VmaPool up = vk_uma_tex_pool_handle(&type, &block);
    if (!up || !block || type >= c->mem_props.memoryTypeCount) return;
    VmaBudget b[VK_MAX_MEMORY_HEAPS];
    vmaGetHeapBudgets(c->vma, b);
    const VmaBudget *h = &b[c->mem_props.memoryTypes[type].heapIndex];
    static volatile int64_t uma_given_back;
    static uint32_t uma_last_blocks;
    static VkDeviceSize uma_last_alloc;
    VmaStatistics s = {0};
    if (!h->budget || h->usage + block > h->budget) {   // not one more block fits: the oldest anchor goes
        if (H.uma_anchor_n) plat_inc64(&uma_given_back);
        release_oldest_uma(c);
        vmaGetPoolStatistics(c->vma, up, &s);
        uma_last_blocks = s.blockCount;
        uma_last_alloc = s.allocationBytes;
        return;
    }
    VkDeviceSize req_size = block / 2 + 4096;
    if (req_size >= block) req_size = block / 2;

    // Track pool block count and allocated bytes directly (not total free slack across fragmented older blocks).
    // With every anchor in place, rotate only when vk replay added >= block/4 of textures or allocated pool blocks
    // itself (then one rotation per block it had to make, up to the target).
    vmaGetPoolStatistics(c->vma, up, &s);
    if (s.allocationBytes < uma_last_alloc) uma_last_alloc = s.allocationBytes;
    if (s.blockCount < uma_last_blocks) uma_last_blocks = s.blockCount;
    int grew_blocks = (int)(s.blockCount - uma_last_blocks);
    int grew = grew_blocks > 0 || s.allocationBytes >= uma_last_alloc + (block / 4);
    if (h->usage + block > h->budget / 100 * 85) {   // near the budget: no new block; growth takes the oldest anchor
        if (grew && H.uma_anchor_n) {
            plat_inc64(&uma_given_back);
            release_oldest_uma(c);
            vmaGetPoolStatistics(c->vma, up, &s);
        }
        if (grew) {
            uma_last_blocks = s.blockCount;
            uma_last_alloc = s.allocationBytes;
        }
        return;
    }
    int rotations = 0;
    if (H.uma_anchor_n >= target) {
        if (!grew) return;
        rotations = grew_blocks > 0 ? grew_blocks : 1;
        if (rotations > target) rotations = target;
    }

    static volatile int32_t uma_logged;
    static volatile int64_t uma_made, uma_rotated, uma_room;
    while (H.uma_anchor_n < target || rotations > 0) {
        vmaGetHeapBudgets(c->vma, b);
        h = &b[c->mem_props.memoryTypes[type].heapIndex];
        if (!h->budget || h->usage + block > h->budget / 100 * 85) break;
        VkMemoryRequirements req = {.size = req_size, .alignment = 256, .memoryTypeBits = 1u << type};
        VmaAllocationCreateInfo ai = {.pool = up};
        VmaAllocation a;
        int64_t before = H.made;
        if (vmaAllocateMemory(c->vma, &req, &ai, &a, NULL) != VK_SUCCESS) break;
        if (H.made == before) {   // an existing block still has a block/2 hole: room enough, anchor nothing
            vmaFreeMemory(c->vma, a);
            plat_inc64(&uma_room);
            break;
        }
        int rotated = 0;
        if (H.uma_anchor_n >= target) {   // the new block is in: the oldest anchor's half block goes to textures
            release_oldest_uma(c);
            rotated = 1;
            plat_inc64(&uma_rotated);
        }
        if (rotations > 0) rotations--;
        H.uma_anchor[H.uma_anchor_n++] = a;
        int64_t n = plat_inc64(&uma_made);
        if (plat_inc32(&uma_logged) <= 32)
            rt_log("vk: headroom: a %.0f MiB UMA texture pool block of memory type %u allocated ahead%s "
                   "(%d/%d anchors, %.1f MiB each; %lld uma, %lld rotations, %lld room checks, %lld given back near "
                   "the budget, %lld total)",
                   (double)block / 1048576.0, type, rotated ? " (rotation)" : "", H.uma_anchor_n, target,
                   (double)req_size / 1048576.0, (long long)n, (long long)uma_rotated, (long long)uma_room,
                   (long long)uma_given_back, (long long)H.made);
    }
    vmaGetPoolStatistics(c->vma, up, &s);
    uma_last_blocks = s.blockCount;
    uma_last_alloc = s.allocationBytes;
}

static void top_up(const VkCtx *c, uint32_t type) {
    VkDeviceSize block = block_size(c, type);
    if (!room(c, type, block)) {
        drop_anchor(c, type);
        return;
    }
    VkMemoryRequirements req = {.size = anchor_size(c, type, block), .alignment = 256, .memoryTypeBits = 1u << type};
    VmaAllocationCreateInfo ai = {.usage = VMA_MEMORY_USAGE_UNKNOWN};
    VmaAllocation a;
    int64_t before = H.made;
    if (vmaAllocateMemory(c->vma, &req, &ai, &a, NULL) != VK_SUCCESS) return;
    if (H.made == before) {   // there was room
        vmaFreeMemory(c->vma, a);
        return;
    }
    drop_anchor(c, type);
    H.anchor[type] = a;
    static volatile int32_t logged;
    VmaAllocationInfo2 info;
    vmaGetAllocationInfo2(c->vma, a, &info);
    if (plat_inc32(&logged) <= 32)
        rt_log("vk: headroom: a %.0f MiB %s of memory type %u allocated ahead (anchor %.0f MiB; %lld so far; %lld "
               "allocations of 32 MiB or more on other threads)", (double)info.blockSize / 1048576.0,
               info.dedicatedMemory ? "dedicated allocation" : "block", type, (double)req.size / 1048576.0,
               (long long)H.made, (long long)H.other);
}

static void headroom_main(void *arg) {
    plat_thread_background();   // off the frame's fast cores (MKW_FAST_CORES)
    (void)arg;
    __atomic_store_n(&H.tid, plat_thread_id(), __ATOMIC_RELEASE);
    plat_thread_priority(PLAT_PRIO_BELOW_NORMAL);
    uint64_t watch = 0;   // memory types seen so far
    for (;;) {
        if (watch) plat_event_wait_ns(&H.ev, (uint64_t)HR_PERIOD_MS * 1000000u);
        else plat_event_wait(&H.ev);
        watch |= (uint64_t)plat_xchg64(&H.types, 0);
        plat_mutex_lock(&H.lock);
        const VkCtx *c = H.stop ? NULL : vk_ctx();
        for (uint32_t t = 0; c && t < c->mem_props.memoryTypeCount && t < 64; t++)
            if (watch >> t & 1) top_up(c, t);
        if (c) top_up_uma(c);
        if (plat_xchg32(&H.drop, 0) && c) {   // after the top-ups: a block they made goes too
            for (uint32_t t = 0; t < 64; t++) drop_anchor(c, t);
            drop_uma_anchor(c);
        }
        int stop = H.stop;
        if (stop && (c = vk_ctx())) {
            for (uint32_t t = 0; t < 64; t++) drop_anchor(c, t);
            drop_uma_anchor(c);
        }
        plat_mutex_unlock(&H.lock);
        if (stop) return;
    }
}

// The spare blocks held ahead go (MKW_TEX_RACE_PURGE: after its textures, so their blocks can empty and leave). On the
// headroom thread, so the replay thread that asks does not wait for its lock; new ones come only with room again.
void vk_headroom_drop(void) {
    if (!H.started) return;
    plat_xchg32(&H.drop, 1);
    plat_event_set(&H.ev);
}

// Before the allocator is destroyed: waits for a running top-up, frees the anchors, and the thread allocates no more.
void vk_headroom_stop(void) {
    if (!H.started) return;
    plat_mutex_lock(&H.lock);
    H.stop = 1;
    const VkCtx *c = vk_ctx();
    for (uint32_t t = 0; c && t < 64; t++) drop_anchor(c, t);
    if (c) drop_uma_anchor(c);
    plat_mutex_unlock(&H.lock);
    plat_event_set(&H.ev);
}

void vk_headroom_start(void) {
    if (!H.on || H.started) return;
    plat_mutex_init(&H.lock);
    plat_event_init(&H.ev, 0, 0);
    if (!plat_thread_spawn(headroom_main, NULL, "vk headroom", 0)) {
        H.on = 0;
        rt_log("vk: headroom: no thread, new VMA blocks stay on the allocating thread");
        return;
    }
    H.started = 1;
    rt_log("vk: headroom: the next VMA block of each memory type in use is allocated on a background thread "
           "(MKW_VRAM_HEADROOM=0 turns it off)");
}

// The menu's note under the internal resolution (#880: a 4 GB RTX 3050 Ti at 1080p had the driver count 3735 MiB, its
// frames took 37 ms of GPU and the game ran at 0.11x; on the 4 GB 1050 Ti at 1080 lines the race reached 5380 MiB of a
// 3966 MiB heap, FSR 3.1's two contexts 170 of it). Full: on a discrete GPU, the driver's count of this process on the
// largest device-local heap at or past its live budget (VK_EXT_memory_budget itself, not VMA's, which
// MKW_GPU_MEM_LIMIT and MKW_VRAM_MARGIN lower); Windows then moves memory out of the GPU. An integrated GPU's VRAM heap
// is a carve-out that spills into system memory as a matter of course, so it never says full. Read at most once a
// second (the menu asks every frame).
int vk_vram_full(void) {
    static uint64_t next;
    static int full, discrete = -1;
    const VkCtx *c = vk_ctx();
    if (!c || !c->has_memory_budget) return 0;
    uint64_t now = plat_now_ns();
    if (now < __atomic_load_n(&next, __ATOMIC_RELAXED)) return __atomic_load_n(&full, __ATOMIC_RELAXED);
    __atomic_store_n(&next, now + 1000000000ull, __ATOMIC_RELAXED);
    if (discrete < 0) {
        VkPhysicalDeviceProperties p;
        vkGetPhysicalDeviceProperties(c->phys, &p);
        discrete = p.deviceType == VK_PHYSICAL_DEVICE_TYPE_DISCRETE_GPU;
    }
    VkPhysicalDeviceMemoryBudgetPropertiesEXT b = {.sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_MEMORY_BUDGET_PROPERTIES_EXT};
    VkPhysicalDeviceMemoryProperties2 p2 = {.sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_MEMORY_PROPERTIES_2, .pNext = &b};
    vkGetPhysicalDeviceMemoryProperties2(c->phys, &p2);
    uint32_t v = VK_MAX_MEMORY_HEAPS;
    for (uint32_t h = 0; h < c->mem_props.memoryHeapCount && h < VK_MAX_MEMORY_HEAPS; h++)
        if (c->mem_props.memoryHeaps[h].flags & VK_MEMORY_HEAP_DEVICE_LOCAL_BIT &&
            (v == VK_MAX_MEMORY_HEAPS || c->mem_props.memoryHeaps[h].size > c->mem_props.memoryHeaps[v].size))
            v = h;
    int f = discrete && v < VK_MAX_MEMORY_HEAPS && b.heapBudget[v] && b.heapUsage[v] >= b.heapBudget[v];
    __atomic_store_n(&full, f, __ATOMIC_RELAXED);
    return f;
}
