/* ExecuteIndirect without a count buffer (Xbox D3D12 workaround).

   On the console, an ExecuteIndirect call with no count buffer can stop the GPU: the command processor starts the call
   and never finishes it, and the device is removed as DXGI_ERROR_DEVICE_HUNG several seconds later. The same command
   with the same arguments completes when the call names a count buffer.

   Console evidence (analysis/spider-man-compatibility.md, "Opening-cutscene hang (issue #99)"), on one call site of
   Marvel's Spider-Man Remastered (draw signature, stride 16, MaxCommandCount 1, tessellated pipeline):
     - hangs with the title's arguments, with the vertex count rewritten to 6, with the arguments copied into a fresh
       DEFAULT-heap buffer, and with the pipeline replaced by four different pipelines;
     - completes as a direct DrawInstanced on the same bound state;
     - completes, with the title's own arguments, when a count buffer holding MaxCommandCount is supplied.

   What this header does: every ExecuteIndirect recorded with pCountBuffer == NULL is forwarded with a count buffer
   whose value is MaxCommandCount. D3D12 executes min(count, MaxCommandCount) commands, so the call is unchanged. The
   count buffer is a 4 KiB UPLOAD-heap buffer written once at install (word i holds i; the last word holds UINT_MAX for
   larger MaxCommandCount values). An UPLOAD resource stays in GENERIC_READ, which includes INDIRECT_ARGUMENT, so no
   barrier is recorded. Calls that already name a count buffer, and bundles, are untouched.

   Wire-up: XboxIcbInstall(device) after device creation, before the title creates its command lists. It hooks the
   device's CreateCommandList (slot 12) and CreateCommandList1 (slot 51) and patches ExecuteIndirect (slot 59) in each
   list implementation's vtable. Diagnostics: the xboxIcbTrace sink and the xboxIcb counters.
   Nothing here depends on an AppID, an install path or a build. */
#pragma once
#include <windows.h>
#include <d3d12.h>

#define XBOX_ICB_WORDS 1024u     /* count buffer words; word i holds i, the last holds UINT_MAX */
#define XBOX_ICB_VTABLES 4u      /* distinct command list implementations patched */

typedef void (STDMETHODCALLTYPE *XboxIcbIndirectFn)(ID3D12GraphicsCommandList *, ID3D12CommandSignature *, UINT,
    ID3D12Resource *, UINT64, ID3D12Resource *, UINT64);
typedef HRESULT (STDMETHODCALLTYPE *XboxIcbListFn)(ID3D12Device *, UINT, D3D12_COMMAND_LIST_TYPE, ID3D12CommandAllocator *,
    ID3D12PipelineState *, REFIID, void **);
typedef HRESULT (STDMETHODCALLTYPE *XboxIcbList1Fn)(ID3D12Device *, UINT, D3D12_COMMAND_LIST_TYPE, UINT, REFIID, void **);

/* Optional trace sink supplied by the includer: (event, value a, value b). */
static void (*xboxIcbTrace)(const char *event, unsigned long long a, unsigned long long b);

static struct {
    ID3D12Device *device;
    ID3D12Resource *counts;
    struct { void **vtable; XboxIcbIndirectFn indirect; } ops[XBOX_ICB_VTABLES];
    XboxIcbListFn createList;
    XboxIcbList1Fn createList1;
    volatile LONG rewritten, passed, unknown;
} xboxIcb;

static XboxIcbIndirectFn XboxIcbOriginal(ID3D12GraphicsCommandList *list) {
    void **const vtable = *(void ***)list;
    for (UINT i = 0; i < XBOX_ICB_VTABLES; ++i) if (xboxIcb.ops[i].vtable == vtable) return xboxIcb.ops[i].indirect;
    return NULL;
}

static void STDMETHODCALLTYPE XboxIcbIndirectHook(ID3D12GraphicsCommandList *list, ID3D12CommandSignature *signature,
        UINT maxCount, ID3D12Resource *arguments, UINT64 argumentOffset, ID3D12Resource *countBuffer, UINT64 countOffset) {
    const XboxIcbIndirectFn original = XboxIcbOriginal(list);
    if (!original) { InterlockedIncrement(&xboxIcb.unknown); return; }
    if (countBuffer || !maxCount || !xboxIcb.counts) {
        InterlockedIncrement(&xboxIcb.passed);
        original(list, signature, maxCount, arguments, argumentOffset, countBuffer, countOffset);
        return;
    }
    const UINT word = maxCount < XBOX_ICB_WORDS - 1u ? maxCount : XBOX_ICB_WORDS - 1u;
    const LONG n = InterlockedIncrement(&xboxIcb.rewritten);
    if (xboxIcbTrace && (n <= 4 || !(n & (n - 1)))) xboxIcbTrace("icb-rewrite", (unsigned long long)n, maxCount);
    original(list, signature, maxCount, arguments, argumentOffset, xboxIcb.counts, (UINT64)word * 4u);
}

static void XboxIcbWrite(void **entry, void *hook) {
    ULONG protection = 0, ignored = 0;
    if (VirtualProtectFromApp(entry, sizeof(void *), PAGE_READWRITE, &protection)) {
        InterlockedExchangePointer(entry, hook);
        VirtualProtectFromApp(entry, sizeof(void *), protection, &ignored);
    }
}

/* Patch ExecuteIndirect (59) once per list implementation. The table only grows, and an entry is complete before
   its vtable is published. */
static void XboxIcbPatchList(ID3D12GraphicsCommandList *list) {
    void **const vtable = *(void ***)list;
    static SRWLOCK patchLock = SRWLOCK_INIT;
    AcquireSRWLockExclusive(&patchLock);
    if (!XboxIcbOriginal(list) && vtable[59] != (void *)XboxIcbIndirectHook) {
        for (UINT i = 0; i < XBOX_ICB_VTABLES; ++i) {
            if (xboxIcb.ops[i].vtable) continue;
            xboxIcb.ops[i].indirect = (XboxIcbIndirectFn)vtable[59];
            InterlockedExchangePointer((void **)&xboxIcb.ops[i].vtable, vtable);
            XboxIcbWrite(&vtable[59], (void *)XboxIcbIndirectHook);
            if (xboxIcbTrace) xboxIcbTrace("icb-list-vtable", i, (unsigned long long)list->lpVtbl->GetType(list));
            break;
        }
    }
    ReleaseSRWLockExclusive(&patchLock);
}

static HRESULT STDMETHODCALLTYPE XboxIcbCreateListHook(ID3D12Device *device, UINT mask, D3D12_COMMAND_LIST_TYPE type,
        ID3D12CommandAllocator *allocator, ID3D12PipelineState *pso, REFIID iid, void **out) {
    const HRESULT hr = xboxIcb.createList(device, mask, type, allocator, pso, iid, out);
    if (SUCCEEDED(hr) && out && *out && type != D3D12_COMMAND_LIST_TYPE_BUNDLE) XboxIcbPatchList((ID3D12GraphicsCommandList *)*out);
    return hr;
}

/* ID3D12Device4::CreateCommandList1 (slot 51) creates lists closed, without an allocator. */
static HRESULT STDMETHODCALLTYPE XboxIcbCreateList1Hook(ID3D12Device *device, UINT mask, D3D12_COMMAND_LIST_TYPE type, UINT flags,
        REFIID iid, void **out) {
    const HRESULT hr = xboxIcb.createList1(device, mask, type, flags, iid, out);
    if (SUCCEEDED(hr) && out && *out && type != D3D12_COMMAND_LIST_TYPE_BUNDLE) XboxIcbPatchList((ID3D12GraphicsCommandList *)*out);
    return hr;
}

static void XboxIcbPatchDevice(void **vtable, unsigned slot, void *hook, void **original) {
    if (vtable[slot] == hook) return;
    *original = vtable[slot];
    XboxIcbWrite(&vtable[slot], hook);
}

/* Install on the title's device before it creates command lists. Returns S_OK or the failing HRESULT; on failure
   nothing is patched. */
static HRESULT XboxIcbInstall(ID3D12Device *device) {
    static const IID iidResource = {0x696442be, 0xa72e, 0x4059, {0xbc, 0x79, 0x5b, 0x5c, 0x98, 0x04, 0x0f, 0xad}};
    static const IID iidDevice4 = {0xe865df17, 0xa9ee, 0x46f9, {0xa4, 0x63, 0x30, 0x98, 0x31, 0x5a, 0xa2, 0xe5}};
    if (!device || xboxIcb.device) return E_INVALIDARG;
    const D3D12_HEAP_PROPERTIES heap = {D3D12_HEAP_TYPE_UPLOAD, D3D12_CPU_PAGE_PROPERTY_UNKNOWN, D3D12_MEMORY_POOL_UNKNOWN, 0, 0};
    const D3D12_RESOURCE_DESC desc = {D3D12_RESOURCE_DIMENSION_BUFFER, 0, XBOX_ICB_WORDS * 4u, 1, 1, 1, DXGI_FORMAT_UNKNOWN, {1, 0},
        D3D12_TEXTURE_LAYOUT_ROW_MAJOR, D3D12_RESOURCE_FLAG_NONE};
    ID3D12Resource *counts = NULL;
    UINT *words = NULL;
    HRESULT hr = device->lpVtbl->CreateCommittedResource(device, &heap, D3D12_HEAP_FLAG_NONE, &desc,
        D3D12_RESOURCE_STATE_GENERIC_READ, NULL, &iidResource, (void **)&counts);
    if (SUCCEEDED(hr)) hr = counts->lpVtbl->Map(counts, 0, NULL, (void **)&words);
    if (FAILED(hr) || !words) {
        if (counts) counts->lpVtbl->Release(counts);
        return FAILED(hr) ? hr : E_POINTER;
    }
    for (UINT i = 0; i < XBOX_ICB_WORDS - 1u; ++i) words[i] = i;
    words[XBOX_ICB_WORDS - 1u] = 0xFFFFFFFFu;
    /* the buffer stays mapped: an UPLOAD resource may remain mapped while the GPU reads it */
    xboxIcb.counts = counts;
    void **const vtable = *(void ***)device;
    XboxIcbPatchDevice(vtable, 12, (void *)XboxIcbCreateListHook, (void **)&xboxIcb.createList);
    IUnknown *device4 = NULL;
    if (SUCCEEDED(device->lpVtbl->QueryInterface(device, &iidDevice4, (void **)&device4)) && device4) {
        if (*(void ***)device4 == vtable) XboxIcbPatchDevice(vtable, 51, (void *)XboxIcbCreateList1Hook, (void **)&xboxIcb.createList1);
        device4->lpVtbl->Release(device4);
    }
    xboxIcb.device = device;
    return S_OK;
}
