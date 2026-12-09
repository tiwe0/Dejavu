# Native function hook API

Dejavu can inline-hook native functions by symbol in an already-loaded module
or by absolute runtime address inside the target process. Native
hooks use Dobby (already linked into the agent for LSPlant) and TinyCC for the
replacement function.

The API is available from the persistent Lua control session (CLI, REPL,
`run/<process>.lua`), next to the existing `hook.*` namespace:

```lua
local id = native.install(module, symbol, c_source)  -- returns positive id
local address_id = native.install_address(address, c_source)
local inst_id = native.instrument(address, c_source) -- mid-function-safe
local text = native.list()
local hits = native.stats(id)
native.uninstall(id)
local removed = native.clear()
```

## Contract

`native.install(module, symbol, c_source)`:

- `module` must be a shared library already loaded in the target process (for
  example `"libc.so"` or `"libtarget.so"`). Symbol resolution first tries
  `dlopen(RTLD_NOW | RTLD_NOLOAD)` and `dlsym`, then searches the loaded image's
  ELF symbol table if that lookup fails.
- `symbol` is the function's symbol name, including its mangled name for C++.
  Non-exported symbols require a matching entry in the image's symbol table.
- `c_source` must define exactly one replacement function named
  `dejavu_native_target` with the target function's signature.

The device-side TinyCC preamble provides:

```c
void *dejavu_native_original(void);   /* trampoline to the original function */
void dejavu_native_hit(void);         /* increment this hook's hit counter */
void dejavu_native_log(const char *message);
int dejavu_native_in_hook(void);      /* non-zero inside an instrument callback */
```

Example: count calls to libc `read` while forwarding to the original:

```lua
local source = [[
long dejavu_native_target(int fd, void *buffer, unsigned long count) {
    dejavu_native_hit();
    return ((long (*)(int, void *, unsigned long))dejavu_native_original())(
        fd, buffer, count);
}
]]
local id = native.install("libc.so", "read", source)
-- ... trigger the target function ...
local hits = native.stats(id)   -- > 0
native.uninstall(id)
```

Typical replacement shapes:

```c
/* replace the return value */
int dejavu_native_target(void) {
    dejavu_native_hit();
    return 1;
}

/* rewrite one argument, forward everything else */
long dejavu_native_target(int fd, void *buffer, unsigned long count) {
    dejavu_native_hit();
    return ((long (*)(int, void *, unsigned long))dejavu_native_original())(
        fd, buffer, count > 4096 ? 4096 : count);
}

/* call the original, then modify its result */
int dejavu_native_target(int value) {
    dejavu_native_hit();
    int result = ((int (*)(int))dejavu_native_original())(value);
    return result + 1;
}
```

## Address targets (v0.9.1)

Since v0.9.2, an unavailable loader reference across linker namespaces does not
reject an otherwise valid address. The hook is explicitly marked caller-owned.

`native.install_address(address, c_source)` installs at an absolute runtime
address without resolving a symbol. `address` must be a positive Lua integer or
a `0xHEX` string within the process's pointer range. Floating-point values,
zero, negative values and overflow are rejected. On arm64 the address must be
four-byte aligned, and the complete entry instruction must be executable.

```lua
local address = module.resolve("libc.so", "read")
local id = native.install_address(address, source)
-- A hexadecimal string preserves the exact pointer without floating-point conversion.
local id2 = native.install_address("0x7abcdef000", another_source) -- use a valid address in this process
native.uninstall(id)
native.uninstall(id2)
```

Addresses are specific to the current process and mapping lifetime. Obtain them
again after a process restart or module reload because of ASLR. A file offset
is not a runtime address. `native.install_address` is a **function-entry**
replacement hook: it invokes `dejavu_native_target` using the normal AAPCS64 C
calling convention, so targeting an instruction in the middle of a function
would clobber live caller registers, condition flags, or stack slots. For
mid-function addresses, use `native.instrument` / `native.instrument_file`
instead. `native.stats`, `list`, `uninstall` and `clear` work with all
installation entry points; hooking the same target twice is rejected across all
APIs.

The caller must keep the target mapping and its loaded instance valid and
unchanged during installation, while the hook is active, and until all entered
replacements and later users of a saved original finish. Dejavu retains a library
reference when the public linker APIs permit it, but address hooks do not require
such a reference. A mapped image identified by `dladdr` may still be invisible to
`dlopen(RTLD_NOLOAD)` across Android linker namespaces, including split-APK images.
It is treated as caller-owned, just like an anonymous executable mapping; no
private linker API is used to bypass namespace boundaries.

For a caller-owned target, `native.list()` appends `lifetime=caller-owned` after
the hit count, and the diagnostic log reports that a module reference was
unavailable. The caller must retain that mapping for the complete lifetime above;
successful installation does not mean the framework pinned its image. Uninstall
does not wait for in-flight replacements or saved-original users. If their
quiescence cannot be proven, retain the mapping until the process exits.

The native plugin `DejavuHookInterface::install(void *target, ...)` already accepts
addresses; its ABI is unchanged.

## Mid-function instrumentation (`native.instrument`)

`native.instrument(address, c_source)` and
`native.instrument_file(address, device_path)` patch a single atomic 4-byte
ARM64 branch at `address` (a function entry or eligible mid-function
instruction) and route execution through a full register save/restore bridge
before executing the relocated original instruction. `dejavu_native_original()`
is not available inside `native.instrument`; execution automatically continues
through the relocated original instruction after the callback returns.

The C source must define `void dejavu_native_instrument(dejavu_reg_ctx *ctx)`:

```c
typedef union dejavu_fp_reg {
    unsigned char bytes[16];
    unsigned long long u64[2];
    double d[2];
    float f[4];
} dejavu_fp_reg;

typedef struct dejavu_reg_ctx {
    unsigned long long x[29]; /* x0..x28 (x17 clobbered by Dobby; x18 SCS read-only) */
    unsigned long long fp;    /* x29 */
    unsigned long long lr;    /* original x30 saved by closure trampoline */
    unsigned long long sp;    /* original sp (read-only) */
    unsigned long long nzcv;  /* ARM64 condition flags */
    unsigned long long pc;    /* instrumented instruction address (read-only) */
    dejavu_fp_reg q[32];      /* full NEON/FP registers q0..q31 */
} dejavu_reg_ctx;
```

Example: inspect `x0` and `nzcv` at a mid-function instruction without clobbering
live state:

```lua
local inst_id = native.instrument("0x7abcdef104", [[
void dejavu_native_instrument(dejavu_reg_ctx *ctx) {
    dejavu_native_hit();
    if (ctx->x[0] == 0) {
        dejavu_native_log("hit mid-function with x0 == 0");
    }
}
]])
local hits = native.stats(inst_id)
native.uninstall(inst_id)
```

CLI equivalents:

```sh
./dejavu native -p <pkg> instrument 0x7abcdef104 /path/to/inst.c
./dejavu native -p <pkg> instrument-file 0x7abcdef104 /data/local/tmp/inst.c
```

### Mid-function & hot-function stability notes

- **Preserved state**: the ARM64 closure bridge saves and restores `x0`–`x16`,
  `x18`–`x28`, `fp` (`x29`), original `lr` (`x30`), `nzcv` flags, all 32
  SIMD/FP registers `q0`–`q31`, and thread `errno`.
- **`x17` (`IP1`) & `x18` (SCS) caveats**:
  - `x17` is overwritten by Dobby on entry to the closure trampoline and again
    on exit to the relocated stub, so `ctx->x[17]` does not hold the target's
    live `x17` value and writes to `ctx->x[17]` are ignored. Do not instrument
    an instruction that depends on a live value in `x17` across the patched PC.
  - `x18` is Android's ShadowCallStack register; writes to `ctx->x[18]` are
    ignored and TinyCC reserves `x18` on Android so callbacks cannot corrupt it.
- **Unsupported / restricted ARM64 instructions**:
  - **LL/SC exclusive sequences (`ldxr`/`ldaxr`/`ldxp`…`stxr`/`stlxr`/`stxp`)**:
    rejected at install time with `stage=unsupported-instruction` (and avoid
    instrumenting other instructions between an `ldxr` and its matching `stxr`,
    as the bridge clears the local exclusive monitor and would livelock).
  - **BTI (`PROT_BTI`) binaries**: on ARMv8.5-A BTI-enforced devices, avoid
    instrumenting the final instruction of a page (`(addr & (page_size - 1)) == page_size - 4`),
    a `bti` landing pad, or a branch targeting another `PROT_BTI` page, because
    relocated stubs return/jump via `br x17`.
- **Lock-free dispatch & reentrancy guard**: `native.instrument` dispatches
  without acquiring any mutex, without calling `libc` `memcpy`/emutls, and
  automatically suppresses reentrant callback invocations on the same thread
  (exposing `dejavu_native_in_hook()`).
- **Hot functions**: avoid unconditional `dejavu_native_log(...)` or blocking
  calls inside high-frequency hot functions (such as allocators, tight loops, or
  libc I/O used by the agent's own RPC thread). Filter by thread/register/rate
  first or only call `dejavu_native_hit()`, otherwise logcat backpressure or
  reentrant libc hooks can starve the agent control thread.

## File-based variants

The Lua layer can read a C source file directly from the device instead of
passing the source string through the control channel:

```lua
local id = native.install_file("libc.so", "read", "/data/.../hook.c")
local address_id = native.install_address_file(address, "/data/.../hook.c")
local inst_id = native.instrument_file(address, "/data/.../inst.c")
local pid = native.call_file("libc.so", "__getpid", "/data/.../call.c")
```

CLI equivalents:

```sh
./dejavu native -p <pkg> install-file libc.so read /data/.../hook.c
./dejavu native -p <pkg> install-address-file 0x7abcdef000 /data/.../hook.c
./dejavu native -p <pkg> instrument-file 0x7abcdef104 /data/.../inst.c
./dejavu native -p <pkg> call-file libc.so __getpid /data/.../call.c
```

The file must be readable by the target process (app files dir is a good
choice), regular, 1 MiB or smaller. The content still follows the same
`dejavu_native_target` / `dejavu_native_instrument` / `dejavu_native_call` contracts.

## Management

| Call | Meaning |
| --- | --- |
| `native.install(...)` | resolve, compile, and install; returns a positive id |
| `native.install_address(address, source)` | compile and install a function-entry hook at an absolute runtime address |
| `native.install_address_file(address, path)` | use a device C source file for an address target |
| `native.instrument(address, source)` | install a mid-function-safe register instrumentation hook at an address |
| `native.instrument_file(address, path)` | use a device C source file for mid-function instrumentation |
| `native.stats(id)` | number of hook hits recorded so far |
| `native.list()` | `id active\|uninstalled [protection-pending] module#symbol hits=N [kind=instrument] [lifetime=caller-owned]` lines |
| `native.uninstall(id)` | restore the original instruction and saved page permissions |
| `native.clear()` | uninstall all active native hooks; returns the count |

Installed hooks stay active until uninstalled or the process dies. All calls
return normal Lua errors (visible through the CLI / companion log) instead of
crashing the host on validation failures.

## Active calls (native.call)

`native.call(module, symbol, c_source, ...typed_args)` uses the same symbol
resolver as `native.install` and invokes the function directly through a
TinyCC-generated wrapper. It returns the wrapper's return value as a Lua
integer.

The C source must define `void dejavu_native_call(void)` and may use:

```c
/* injected constant: address of the resolved target function */
DEJAVU_NATIVE_CALL_ADDRESS

/* typed argument accessors; index is 0-based */
long long dejavu_native_call_argument(unsigned int index);          /* int64 view */
long long dejavu_native_call_argument_int(unsigned int index);
double dejavu_native_call_argument_double(unsigned int index);
int dejavu_native_call_argument_boolean(unsigned int index);
const char *dejavu_native_call_argument_string(unsigned int index,
                                               unsigned long *size);
int dejavu_native_call_argument_type(unsigned int index);

/* report the function result (required) */
void dejavu_native_call_return(long long value);
```

## Argument conversion protocol (shared with java.invoke)

Lua values are converted to typed call arguments before the wrapper runs. C
code selects the accessor matching the target signature; using a mismatched
accessor reports an error instead of silently reinterpreting bytes.

| Lua value | Native argument type | Accessor |
| --- | --- | --- |
| `nil` | null | `_argument` returns 0, `_type` returns 0 |
| boolean | boolean | `_argument_boolean` |
| integer | int64 | `_argument_int` / `_argument` |
| number | double | `_argument_double` |
| string | UTF-8 string (pointer + length) | `_argument_string` |
| other | unsupported | error |

`dejavu_native_call_argument_type(i)` returns `0` null, `1` boolean,
`2` integer, `3` number, `4` string, or `-1` on a missing argument. Up to 32
arguments are accepted.

Example: call `getpid()` with no arguments:

```lua
local source = [[
void dejavu_native_call(void) {
    int (*target)(void) = (void *)(unsigned long long)DEJAVU_NATIVE_CALL_ADDRESS;
    dejavu_native_call_return((long long)target());
}
]]
local pid = native.call("libc.so", "getpid", source)   -- e.g. 12345
```

Example with arguments: `abs(-42)`:

```lua
local source = [[
void dejavu_native_call(void) {
    int (*target)(int) = (void *)(unsigned long long)DEJAVU_NATIVE_CALL_ADDRESS;
    int value = (int)dejavu_native_call_argument_int(0);
    dejavu_native_call_return((long long)target(value));
}
]]
local result = native.call("libc.so", "abs", source, -42)   -- 42
```

String and double arguments:

```lua
-- strlen("dejavu") == 6
local strlen_source = [[
void dejavu_native_call(void) {
    unsigned long size = 0;
    const char *text = dejavu_native_call_argument_string(0, &size);
    if (text == 0 || size != 6) { dejavu_native_call_return(-1); return; }
    int (*target)(const char *) = (void *)(unsigned long long)DEJAVU_NATIVE_CALL_ADDRESS;
    dejavu_native_call_return((long long)target(text));
}
]]
local length = native.call("libc.so", "strlen", strlen_source, "dejavu")  -- 6
```

Because the target can be a hooked function, `native.call` is also a reliable
way to trigger a native hook in tests: install the hook, call the function, then
check `native.stats(id)`.

The int64 return value can be passed to a subsequent `native.call` or
`java.invoke` (for example as an integer/long argument). Raw pointers can be
returned and passed back as integers, but that is trusted-code territory: the
wrapper must cast the integer back to the original pointer type.

Limits: up to 32 typed arguments, a single int64 return value, and one compile
per call. The call is synchronous and runs on the control thread, so a
blocking target blocks the Lua control channel until it returns. A mismatched
C signature (as declared in the wrapper) or ABI is undefined behaviour and can
crash the target process; the conversion protocol only validates the Lua-side
types and never reinterprets memory.

## CLI shortcuts

The unified `./dejavu` CLI wraps the common operations (it still executes Lua
in the target process, so the API rules above apply):

```sh
./dejavu native -p com.android.settings list
./dejavu native -p com.android.settings install libc.so read replacement.c
./dejavu native -p com.android.settings call libc.so getpid call.c
./dejavu native -p com.android.settings install-address 0x7abcdef000 replacement.c
./dejavu native -p com.android.settings install-address-file 0x7abcdef000 /data/.../hook.c
./dejavu native -p com.android.settings instrument 0x7abcdef104 inst.c
./dejavu native -p com.android.settings instrument-file 0x7abcdef104 /data/.../inst.c
./dejavu native -p com.android.settings stats <id>
./dejavu native -p com.android.settings uninstall <id>
./dejavu native -p com.android.settings clear
```

`install` expects a C file that defines `dejavu_native_target`; the CLI wraps
it into the Lua chunk and prints the returned hook id.
`install-address` takes a decimal or hexadecimal positive 64-bit address instead
of module/symbol names. It sends an exact hexadecimal string to the Lua API.

## Limitations (ABI 1)

- **Exported symbols first, ELF fallback second.** `dlsym` is tried first; if
  that fails, the loaded image's ELF symbol table is searched (this can reach
  `LOCAL`/non-exported symbols when the image still has `.symtab`). Use
  `module.symbols`/`module.resolve` to discover them; fully stripped images
  without a full symbol table still only expose dynamic symbols through the symbol
  entry points. `install_address` can target a known function address without a symbol.
- **arm64 Android.** The agent/module only supports `arm64-v8a`.
- **Atomic native entry patches.** Native installs require an aligned four-byte
  branch. Far replacements use 16-byte slots in a pool of fresh anonymous near
  pages owned by the strict hook backend. Each slot is checked against the
  target's branch range; a reachable page start does not make every slot in
  that page reachable. A 4 KiB / 16 KiB page has a theoretical capacity of
  256 / 1024 slots. Pages are acquired lazily, and existing reachable slots are
  tried before allocating another page.
  Published slots remain immutable until process exit, including after
  uninstall. Reservations that fail before original/callback publication can
  be returned to the pool; an unused page can be unmapped. A failed page write
  must restore execute/read permission or isolate the page from further
  allocation, while keeping already-published slots mapped.
  Fresh-page searches retry up to four candidates per gap with a total limit
  of 64 allocation attempts. If neither a usable owned slot nor a fresh mapping
  is available, installation fails before activating the replacement. Search
  failure does not prove that every reachable page is unavailable. The strict
  path does not fall back to a multi-instruction entry patch or code caves.
- **Backend failure stages.** Installation errors include `stage=closure-trampoline`,
  `near-allocation`, `forward-patch`, `unsupported-instruction`,
  `original-relocation` or `entry-activation` when that stage
  fails. The stage describes the failed operation; an undifferentiated Dobby
  `-1` alone does not establish that libc or a particular function is protected.
- **Lifecycle reentry.** While a backend hook installation, instrumentation or
  removal is in progress, another lifecycle mutation on the same thread is
  rejected with private backend status `-3`. Rejection occurs before changing
  outputs or the enclosing operation's diagnosis. Read-only `DobbyIsHooked`
  queries remain allowed; other threads continue to serialize through the
  backend mutex. Native control errors identify this as a reentrant mutation
  rejection rather than borrowing the enclosing operation's failure stage.
- **Executable mappings only.** The target address must be in a mapping with
  the execute permission; page protection is saved/widened to patch and then
  restored.
- **In-flight callbacks.** The original trampoline is published before the
  replacement becomes callable. Exposed contexts, JIT code and any successfully
  acquired target-library references remain pinned until process exit, so an
  already-entered callback can finish after uninstall. Repeated install/uninstall
  cycles therefore retain memory; restarting the target releases it. Plugin-owned state still needs its
  own synchronization and teardown protocol. Caller-owned address targets have
  no retained library reference and depend on their caller to preserve the mapping.
- **Retryable permission errors.** Permission snapshots retain the original
  page addresses and protections across VMA splits. A failed restore is reported
  with the hook id and kept as `protection-pending`; retry `native.uninstall(id)`
  or `native.clear()` rather than assuming the failed operation removed it.
- **Shared state.** Replacements run on arbitrary threads of the target
  process. Keep counters/state atomic (`dejavu_native_hit` is atomic) and do
  not call blocking or allocation-heavy code from hot replacements.
- **Trusted code.** Like Java hooks, native replacements run with the target
  process privileges and cannot be sandboxed by Dejavu. A wrong signature,
  missing trampoline call or ABI mismatch can crash the process.
- **Reload on process restart.** `./dejavu deploy-agent` restarts the target by
  default. With `--no-restart`, restart the target later to load the new Agent.
- Native hooks and LSPlant both use Dobby; hooking the same address that
  LSPlant already manages is not supported. Prefer non-ART functions.

## Validation

The on-device acceptance suite (`./dejavu test -p <process>`) installs a
`libc.so#read` hook, checks that `native.stats()` observes intercepts, calls
the original, and then uninstalls it. See
`zygisk/scripts/device-test.sh`.

`zygisk/tests/device/build-native-near-test.sh` builds an isolated arm64
executable against the current Dobby static library. Run `native-near-edge`
on the device to test a range with only its final reachable page available;
`native-near-edge --exhausted` checks safe failure and the `near-allocation`
diagnosis when no page is free. `native-near-edge --pool` checks multiple hooks
sharing the only available near page, unchanged published slots, and saved
original calls after uninstall. `native-near-edge --pool-full` fills every slot
in the unique near page and checks that the next hook fails without changing
existing hooks. It reserves virtual space in its own process
and does not install hooks in an existing app.

`zygisk/tests/device/build-native-mutation-test.sh` builds a separate arm64
`native-mutation` executable. It links the actual Dobby lifecycle API and wraps
OS calls locally to submit nested requests during mapping, protection changes,
rollback and preparation. It checks rejection, unchanged outputs/diagnosis,
existing-hook survival, original calls and normal later uninstall in its own
process. It does not modify another app's hooks.
