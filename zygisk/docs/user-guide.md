# Dejavu Zygisk 使用手册

本文是 Dejavu Zygisk 模块的完整使用手册，覆盖 Android 8 至 17 arm64 设备
上的安装、作用域配置、Lua 控制、TinyCC native hook、热更新、RPC CLI
和常见故障处理。

Dejavu 的边界很简单：Lua 只负责管理 hook，真正进入目标进程的
`before_hook` / `after_hook` 由 TinyCC 编译为 native C 执行。Lua 管理请求
按顺序执行；native callback 可以在多个 Java 线程上并发运行。

## 1. 运行条件

- Android 8 至 17（API 26-37）。
- `arm64-v8a` 设备。
- 已启用兼容 Zygisk provider 的 root 环境，例如 Magisk Zygisk，或
  APatch/KernelSU + ZygiskNext。
- 设备已 root。
- 若需要从源码构建，主机还需安装 `adb`、Python 3、CMake 3.31+、Ninja、
  JDK 17+ 和 Android NDK r30；打包还需要 Android SDK build-tools（`d8`，
  通过 `ANDROID_HOME` 查找）、`xxd`、`zip` 和 `unzip`。
- 若需要从源码构建，根目录的 `libdejavu.so` 也需要预先构建完成。

CI 会构建 API 26 发布基线以及 API 30、34、35、36、37 代表性目标。当前固定
版本的 LSPlant（`6193e25`）支持 Android 5-17，`ArtElfResolver` 支持
`.dynsym`、`.symtab` 与 XZ 压缩的 `.gnu_debugdata`（minidebuginfo）。

APatch 本身不实现 Zygisk。APatch 用户需要额外安装并启用 ZygiskNext
之类的 provider。APatch Manager 可以直接显示本模块的 WebUI；WebUI
不是 Agent 的运行时依赖，没有 APatch WebUI 时仍可使用配置文件和 CLI。

## 2. 模块组成

安装包是一个标准 Magisk/APatch 模块，主要文件如下：

```text
module.prop
customize.sh
zygisk/arm64-v8a.so                 # Zygisk Loader
lib/arm64-v8a/libdejavu_agent.so    # LSPlant/Dobby Agent
lib/arm64-v8a/libdejavu.so          # Lua/TinyCC runtime
config/targets.txt                   # 进程作用域
config/init.lua                      # Agent 启动时执行一次
webroot/index.html                   # APatch Manager WebUI
```

Loader 会在每个 Zygote 子进程中读取 `config/targets.txt`。只有精确匹配
的进程会加载 Agent，其他进程会请求卸载当前模块库。Agent 启动后通过
两个 abstract Unix domain socket 提供持久管理通道和 CLI 通道。socket
不创建文件节点，也不需要目标应用的网络权限。

## 3. 构建模块

在仓库根目录执行：

```sh
# 先构建 Agent 需要的 libdejavu.so
make android-arm64

# 运行 host tests 并构建 Android arm64 模块
make -C zygisk test
make -C zygisk package
```

产物为：

```text
zygisk/dist/dejavu-zygisk-v0.8.2-arm64.zip
```

`package` 会自动查找 NDK 的 `llvm-strip`，并对 Loader、Agent 和
`libdejavu.so` 执行 `--strip-debug`。未剥离的文件仍保存在 `out/`，用于
native 符号化调试。找不到工具时可以显式指定：

```sh
LLVM_STRIP="$ANDROID_NDK_HOME/toolchains/llvm/prebuilt/darwin-x86_64/bin/llvm-strip" \
  make -C zygisk package
```

## 4. 安装和首次验证

普通用户可以直接从 [GitHub Releases](https://github.com/tiwe0/Dejavu/releases)
下载预编译的 `dejavu-zygisk-v*-arm64.zip`，无需本地安装 Android NDK；只有
在需要修改代码时才需要按上一节从源码构建。下载后最短安装路径就是先推送到
设备，再在 Magisk Manager 或 APatch Manager 中选择 ZIP 安装：

```sh
adb push ~/Downloads/dejavu-zygisk-v<release-version>-arm64.zip /sdcard/Download/
```

将 ZIP 复制到设备：

```sh
adb push zygisk/dist/dejavu-zygisk-v0.8.2-arm64.zip /sdcard/Download/
```

在 Magisk Manager 或 APatch Manager 中选择该 ZIP 安装，然后重启设备。
首次安装、Loader 改动、Zygisk provider 改动都需要重启 Zygote。

默认安装包的目标列表为空。重启后先在 Manager 的插件详情设置作用域，或用
`./dejavu targets add <进程名>` 添加手动目标。再启动目标应用并核对配置和 PID。
以下示例以 `bin.mt.plus` 为目标。

```sh
adb shell su -c 'nsenter -t 1 -m -- cat /data/adb/modules/dejavu_zygisk/config/targets.txt'
adb shell pidof bin.mt.plus
```

查看启动日志：

```sh
adb logcat -s DejavuZygisk:V DejavuAgent:V DejavuHook:V
```

目标进程正常加载时应看到类似日志：

```text
target selected: process=bin.mt.plus
opening Agent for bin.mt.plus
agent active for bin.mt.plus
persistent Lua control initialized
Agent control listener ready
Agent RPC control authenticated root companion
```

## 5. 配置作用域

### 5.1 Manager 与 CLI

在 Manager 的插件详情设置每个插件的作用域。
`./dejavu targets add/remove/set/clear` 修改手动目标，保留各插件
的作用域，`./dejavu targets list` 显示合并后的有效列表。配置作用域后，还需在
插件详情中手动启动或加载插件。详见[逐插件作用域](../../app/README.md#per-plugin-scopes)。

自定义安装包可直接编辑源码中的 `zygisk/config/targets.txt`。普通列表每行写一个
精确的 Android 进程名。Loader 忽略空行和 `#` 注释。

```text
# MT Manager 主进程
bin.mt.plus

# 只有确实需要时才加入子进程
bin.mt.plus:worker
```

这里匹配的是进程名，不是简单的包名。可以使用以下命令查看正在运行的
进程：

```sh
adb shell ps -A | grep bin.mt.plus
adb shell pidof bin.mt.plus
```

Loader 在每个应用进程启动时读取有效列表。修改作用域后重启受影响的进程即可。

```sh
adb shell am force-stop bin.mt.plus
adb shell monkey -p bin.mt.plus 1
```

### 5.2 使用 APatch WebUI

在 APatch Manager 的模块列表中打开 `Dejavu Zygisk`，点击 `WebUI` 或
`打开`。页面会：

1. 通过 APatch/KernelSU bridge 获取已安装应用和图标；
2. 读取 `/data/adb/modules/dejavu_zygisk/config/targets.txt`；
3. 按应用名称或包名搜索并勾选作用域；
4. 使用临时文件和 `mv` 替换为普通进程列表；
5. 可选地对选中包执行 `am force-stop`。

WebUI 保存会丢弃 `targets.txt` 中记录逐插件作用域归属的元数据。要保留这些
归属，请通过 Manager 编辑插件作用域，通过 `./dejavu targets` 编辑手动目标。
WebUI 的应用选择列表按包名勾选。添加 `包名:xxx` 等额外进程可用 Manager
或 `./dejavu targets add`。

如果页面提示 `WebUI bridge is unavailable`，说明当前管理器没有提供
`window.ksu` bridge。此时可用 Manager 或 `./dejavu targets` 配置作用域。

## 6. 不重启设备的开发循环

Loader 和 Zygote 已正常工作时，可热部署核心库、Agent 和 `init.lua`。

```sh
ADB_SERIAL=c44d68aa make -C zygisk deploy-agent
```

指定其他进程和启动 Activity：

```sh
ADB_SERIAL=c44d68aa \
PROCESS=bin.mt.plus:worker \
ACTIVITY=bin.mt.plus/.MainLightIcon \
make -C zygisk deploy-agent
```

脚本先把 `config/hookx.lua` 和 `config/init.lua` 拼成最终部署的 `init.lua`，
再在设备端部署锁内暂存、备份并逐个替换 `libdejavu.so`、`libdejavu_agent.so`
和 `config/init.lua`。替换失败时会尝试回滚，回滚失败会保留备份。

部署成功后默认重启目标进程。用 `./dejavu deploy-agent -p <进程名> --no-restart`
或 `NO_RESTART=1 make -C zygisk deploy-agent` 可稍后手动重启目标。Loader、
Zygisk provider 或模块安装状态变化仍需要重启 Zygote。

## 7. Lua 管理 API

原始 `ActivityThread.handleBindApplication` 返回且取得应用 ClassLoader 后，
Agent 执行 `config/init.lua` 初始化持久 Lua 会话，再执行可选的进程启动脚本，
最后启动实时 RPC。此时 `Application.onCreate` 可能已经运行。CLI 发送的 Lua
也使用这个会话。详见[进程启动脚本](early-hooks.md)。

```lua
local id = hook.install(class_name, method_name, jni_signature, c_source)
local ok = hook.deoptimize(class_name, method_name, jni_signature)
local text = hook.list()
local changed = hook.remove(id)
local removed = hook.uninstall(id)
local count = hook.clear()
hook.log("message")
```

### 7.1 `hookx` 高层封装

`hookx` 是构建在现有 `hook.install(...)` 之上的纯 Lua helper library。
它在 Lua 层生成符合 Hook C ABI v1 的 C source，再调用底层 API 安装 hook，
因此不会修改 ABI，也不会改变 `hook.install/remove/uninstall/clear/list/log`
的语义。返回值仍然是底层 hook id，所以生命周期管理仍然使用现有 `hook.*`
接口。

```lua
local sig = hookx.sig{
    args = {"String", "int"},
    ret = "boolean",
}

local trace_id = hookx.trace("android.app.Activity", "onResume", "()V")
local bypass_id = hookx.force_return_bool("com.example.Guard", "isSafe", "()Z", true)
local rewrite_id = hookx.replace_arg_int("com.example.Target", "compute", "(I)I", 0, 42)
```

可用 helper：

- `hookx.trace(class, method, sig[, opts])`
- `hookx.replace_arg_int(class, method, sig, index, new_value)`
- `hookx.force_return_int(class, method, sig, value)`
- `hookx.force_return_bool(class, method, sig, value)`
- `hookx.force_return_void(class, method, sig)`
- `hookx.log_string_arg(class, method, sig, index)`
- `hookx.log_result_int(class, method, sig)`
- `hookx.log_bytes_arg(class, method, sig, index[, opts])`（支持 `opts.max_bytes`，默认 64，最大 256）
- `hookx.log_result_bytes(class, method, sig[, opts])`
- `hookx.sig{args=..., ret=...}`

`hookx.sig` 支持 `"boolean"`、`"byte"`、`"char"`、`"short"`、`"int"`、
`"long"`、`"float"`、`"double"`、`"void"`、`"String"`、`"byte[]"`，以及任意合法的
对象/数组 JNI descriptor，例如 `"Landroid/content/Context;"`、`"[I"`、
`"[Ljava/lang/String;"`。

更多可直接运行的配方见 [cookbook.md](cookbook.md)。

### 7.2 安装一个最小 hook

下面的 hook 只在日志中记录 `Activity.onResume`：

```lua
local source = [[
int before_hook(dejavu_hook_context *context) {
    (void)context;
    dejavu_hook_log("Activity.onResume entered");
    return DEJAVU_HOOK_OK;
}
]]

local id = hook.install(
    "android.app.Activity",
    "onResume",
    "()V",
    source)

hook.log("installed hook " .. id)
hook.log(hook.list())
```

`hook.install` 返回正整数 ID。C source 至少要定义 `before_hook` 或
`after_hook` 其中一个。类名使用 Java 点号形式，方法签名使用 JNI
descriptor。

### 7.3 管理 hook 生命周期

```lua
-- 快速逻辑禁用：保留 LSPlant 和 TinyCC 资源
assert(hook.remove(id))

-- 重新安装一个新 hook 时使用新的 ID
local id2 = hook.install("android.app.Activity", "onResume", "()V", source)

-- 物理卸载：恢复 Java 方法，等待 in-flight callback，并释放资源
assert(hook.uninstall(id2))
assert(not hook.uninstall(id2))

-- 一次性逻辑禁用全部用户 hook
local changed = hook.clear()

-- 当目标方法被 AOT/JIT 内联到调用方导致 hook 未触发时，可反优化调用方方法
local ok = hook.deoptimize("com.example.Caller", "run", "()V")
```

> 提示：在 Android 15（API 35+）上，部分短小方法或框架方法可能已被 ART AOT 内联到调用方，导致已安装成功的 Java hook 不触发；此时应先 `hook.install` 目标方法，再对调用方执行 `hook.deoptimize(...)` 强制后续调用回退解释执行。对 `native`、abstract/interface 或动态 `Proxy` 方法调用 `hook.deoptimize` 会安全返回 `false`（不抛 Lua 错误）；类/方法找不到或签名非法则会抛出 Lua 错误。此外，Android 15 上 `LSPlant` 使用 reflection fallback 替代 `GetMethodShorty` 属于正常路径。

- `hook.list()` 返回每个用户 hook 的一行：`id<TAB>active|disabled<TAB>...`。
- `remove` 和 `clear` 只改变逻辑状态，适合故障排查和快速回滚。
- `uninstall` 才会请求 LSPlant 恢复目标方法并释放编译模块。
- 内部 bootstrap hook 不能通过这些 API 卸载。

### 7.4 Native 函数 hook（ABI 1）

在目标进程里 hook **已加载模块导出的 native 函数**（Dobby inline hook +
TinyCC 编译的替换函数）：

```lua
local source = [[
long dejavu_native_target(int fd, void *buffer, unsigned long count) {
    dejavu_native_hit();
    return ((long (*)(int, void *, unsigned long))dejavu_native_original())(
        fd, buffer, count);
}
]]
local id = native.install("libc.so", "read", source)  -- 返回正整数 id
local hits = native.stats(id)
native.uninstall(id)
native.clear()
```

- 替换函数必须命名为 `dejavu_native_target`，签名与目标函数一致；
  preamble 提供 `dejavu_native_original()`（调用原函数）、
  `dejavu_native_hit()`（命中计数）和 `dejavu_native_log()`。
- 支持已加载模块符号（`dlopen(RTLD_NOLOAD)` + `dlsym` 以及 ELF 符号表回退）与绝对运行时地址（`native.install_address`），以及函数体中间指令安全插桩（`native.instrument` / `native.instrument_file`）；目标必须位于可执行映射，目前仅 arm64。
- native 安装在激活前发布原 trampoline，入口仅使用单条四字节跳转；无法安全
  分配近跳板时拒绝安装。卸载恢复入口和权限，已暴露的 JIT/context 保留到进程
  退出，供已进入的回调完成；反复安装会保留内存，重启目标可回收。
- 主动调用：`native.call(module, symbol, c_source, ...参数)` 可直接执行目标
  函数（C 源定义 `void dejavu_native_call(void)`，使用
  `DEJAVU_NATIVE_CALL_ADDRESS`、类型化参数访问器和
  `dejavu_native_call_return(v)`），适合确定性触发已安装的 native hook。
- 参数类型协议（nil/boolean/integer/number/string）与 `java.invoke` 共用；
  完整契约与限制见 `docs/native-hook-api.md`。

### 7.5 Java 主动调用

```lua
-- 静态方法：类名 + 方法 + JNI 签名
local text = java.invoke("java.lang.String", "valueOf", "(I)Ljava/lang/String;", 42)

-- 构造 + 实例方法 + 释放 handle
local handle = java.new("java.lang.StringBuilder", "(Ljava/lang/String;)V", "abc")
local value = java.invoke(handle, "toString", "()Ljava/lang/String;")
java.release(handle)
```

参数和返回值由 **JNI 签名驱动转换**：`Z`→boolean、`B/C/S/I/J`→integer、
`F/D`→number、`Ljava/lang/String;`↔string（UTF-8/UTF-16）、其他引用/数组↔
整数对象 handle（`nil` 为 null）。Java 异常会转成 Lua 错误；handle 是进程内
全局引用（最多 1024 个），目标进程重启后失效。返回值可以继续参与后续调用：
primitive/string 直接传入下一次调用，对象/数组 handle 可作 receiver 或引用
参数（用完 `java.release`）；`native.call` 的 int64 返回值也可传给
`native.call`/`java.invoke`。完整协议见 `docs/java-invoke-api.md`。

### 7.6 Agent helper（文件 / 模块符号）

```lua
fs.read(path); fs.write(path, data[, append]); fs.exists(path)
fs.remove(path); fs.list(dir); fs.stat(path)

local id = module.load('libz.so')
local symbols = module.symbols(id, 'inflate')
local address = module.resolve('libc.so', 'getpid')
module.loaded(); module.unload(id)

mem.read(addr, size); mem.write(addr, data)
mem.read_u8/u16/u32/u64(addr); mem.write_u8/u16/u32/u64(addr, value)
mem.dump(addr, size[, width]); mem.query(addr)
mem.protect(addr, size, 'rw-'); mem.maps([filter])
```

`fs.*` 以目标进程 UID 访问文件（非沙箱）；`module.symbols` 读取已加载库的
ELF `.dynsym`+`.symtab`（`name<TAB>TYPE<TAB>BIND<TAB>0x地址`），
`module.resolve` 支持隐藏 `LOCAL` 符号；`native.call`/`native.install` 对
导出符号失败时也会回退 ELF 符号表。`mem.*` 在访问前校验 `/proc/self/maps`
的映射与读写权限，`mem.dump` 输出 hex+ASCII，`mem.protect` 修改页权限并
返回旧权限（W+X/代码页修改可能被 SELinux 拒绝）。完整说明见
`docs/agent-helpers.md`。

### 7.7 设备侧 stream 服务（listen/read，v0.8.0+）

v0.8.0 起 Lua 会话可以自己开 TCP 服务，把手机内进程变成可被外部调用的
RPC/事件端点（事件上报仍用 `hook.stream_start`，两者独立）：

    local listener = hook.stream_listen("127.0.0.1:18766", 4)
    local connection
    local ok, result = pcall(function()
        connection = hook.stream_accept(listener, 5000)
        if connection == 0 then return "accept timed out" end
        assert(connection > 0, "stream accept failed")
        local payload = hook.stream_read(connection, 65536, 5000)
        if payload == nil then return "read timed out" end
        assert(hook.stream_write(connection, "reply:" .. payload) == 0, "stream write failed")
        return "sent"
    end)
    if connection and connection > 0 then hook.stream_close(connection) end
    hook.stream_close(listener)
    if not ok then error(result) end
    return result

- `hook.stream_listen(endpoint[, backlog])`：TCP 监听，返回正句柄，失败抛 Lua 错误。
  `127.0.0.1` 配合 `adb forward tcp:18766 tcp:18766` 最安全；绑定
  `0.0.0.0` 可给局域网 peer 访问（目标进程需要 INTERNET 权限）。
- `hook.stream_accept(listener[, timeout_ms])`：返回连接句柄，0 表示超时，
  -1 表示错误；`timeout_ms` 默认 5000，允许 0–10000 ms，负值或超限会抛 Lua 错误。
- `hook.stream_read(handle[, capacity[, timeout_ms]])`：读取一条按帧记录
  （4 字节网络序长度 + payload，与 `hook.stream_write` 一致），返回 string；
  nil 表示超时；EOF/记录超过 capacity 会抛 Lua 错误。`capacity` 默认
  65536，上限 32 MiB。
- `hook.stream_write(handle, data)`：发送一条帧记录，返回 0 成功。
- `hook.stream_close(handle)`：关闭监听器或连接。

`stream_read` 的 `timeout_ms` 默认 1000，同样只允许 0–10000 ms。
`timeout_ms=0` 只尝试获取当前就绪的连接或帧；正数超时包含等待读锁的时间。
Lua 管理会话和 Agent RPC 执行线程是串行的，因此不能依靠另一条 RPC 来取消
当前等待。每次控制 eval 的 stream 等待共享 25 秒总期限，同线程再入不会重置
期限；临近期限时会缩短本次等待，耗尽后抛 Lua 错误，下一次 eval 重新计时。
需要无限等待的服务应放在有显式 owner 的 native/JIT worker 中，这些接口仍支持
负超时，并能由卸载流程关闭流来取消。Lua 句柄和各插件的句柄按 owner 隔离，
不能通过另一插件的句柄读写或关闭其连接。

Lua 打开的句柄由管理会话持有，目标进程退出/管理会话销毁时统一关闭。
对应 JIT/C 插件 ABI 为 `DejavuStreamInterfaceV2` 或
`dejavu_jit_stream_listen/accept/read`，详见 [plugin-api.md](plugin-api.md)。

设备回归（真机、Etsy 目标）：

    python3 zygisk/tests/device/stream_rpc_test.py --serial <serial>

## 8. TinyCC Hook C ABI

每个 C source 都会自动注入 ABI 头。入口固定为：

```c
int before_hook(dejavu_hook_context *context);
int after_hook(dejavu_hook_context *context);
```

成功返回 `DEJAVU_HOOK_OK`（0）。推荐所有 helper 调用都使用：

```c
DEJAVU_HOOK_TRY(expression);
```

该宏在 helper 失败时立即返回错误码。完整声明和所有符号见
[hook-c-api.md](hook-c-api.md)。

### 8.1 参数和返回值改写

参数索引从 0 开始，不包含 instance receiver。类型必须和 JNI descriptor
匹配：整数使用 `*_arg_int` 等 typed helper，浮点使用 `*_arg_float` 或
`*_arg_double`，对象使用 `*_arg_object`。

```lua
local source = [[
int before_hook(dejavu_hook_context *context) {
    int value = 0;
    DEJAVU_HOOK_TRY(dejavu_hook_get_arg_int(context, 0, &value));
    return dejavu_hook_set_arg_int(context, 0, value + 1);
}

int after_hook(dejavu_hook_context *context) {
    int result = 0;
    DEJAVU_HOOK_TRY(dejavu_hook_get_result_int(context, &result));
    return dejavu_hook_set_result_int(context, result + 1);
}
]]

local id = hook.install(
    "com.example.Target",
    "compute",
    "(I)I",
    source)
```

调用顺序是：复制参数、执行 before、调用原方法、执行 after、返回最终
结果。before 修改的是私有参数副本，不会污染其他调用线程。

### 8.2 提前返回

在 before 阶段设置 result 会跳过原始 Java 方法；after 仍然可以读取或
替换这个提前返回值：

```c
int before_hook(dejavu_hook_context *context) {
    int value = 0;
    DEJAVU_HOOK_TRY(dejavu_hook_get_arg_int(context, 0, &value));
    if (value < 0) {
        return dejavu_hook_return_int(context, 0);
    }
    return DEJAVU_HOOK_OK;
}
```

如果 before 返回错误，参数改写会被丢弃，原方法使用原始参数继续执行，
after 不执行。如果 after 返回错误，保留进入 after 前的 result。

### 8.3 String 读取和创建

String helper 使用 JNI Modified UTF-8。读取时由调用者提供缓冲区；`size`
是不含 C 结尾 NUL 的字节数：

```c
int before_hook(dejavu_hook_context *context) {
    char text[128];
    size_t size = 0;
    DEJAVU_HOOK_TRY(dejavu_hook_get_arg_string_mutf8(
        context, 0, text, sizeof(text), &size));

    if (size == 3 && text[0] == 'b' && text[1] == 'a' && text[2] == 'd') {
        DEJAVU_HOOK_TRY(dejavu_hook_set_arg_string_mutf8(
            context, 0, "good", 4));
    }
    return DEJAVU_HOOK_OK;
}
```

`dejavu_hook_new_string_mutf8` 会复制输入并返回当前 callback 有效的借用
JNI local reference：

```c
void *created = 0;
DEJAVU_HOOK_TRY(dejavu_hook_new_string_mutf8(
    context, "created", 7, &created));
DEJAVU_HOOK_TRY(dejavu_hook_set_result_object(context, created));
```

缓冲区容量不足返回 `DEJAVU_HOOK_ERROR_RANGE`，并通过 `size` 报告所需
字节数。输入缓冲区不会转移所有权。

### 8.4 对象类型检查

`dejavu_hook_is_instance_of` 接受 JNI 内部类名或常见点号类名，返回布尔
结果，不返回 class reference：

```c
int before_hook(dejavu_hook_context *context) {
    void *value = 0;
    int is_string = 0;
    DEJAVU_HOOK_TRY(dejavu_hook_get_arg_object(context, 0, &value));
    if (value == 0)
        return DEJAVU_HOOK_OK;
    DEJAVU_HOOK_TRY(dejavu_hook_is_instance_of(
        context, value, "java.lang.String", &is_string));
    return is_string ? DEJAVU_HOOK_OK : DEJAVU_HOOK_ERROR_TYPE;
}
```

空引用永远不是任何类型的 instance。类查找失败或 JNI 异常会转换为
`DEJAVU_HOOK_ERROR_JNI`，并清除 pending exception。

### 8.5 受控 Java 方法调用

`dejavu_hook_call` 使用完整 JNI descriptor 和固定标签参数，不使用 C
varargs。下面调用一个静态的 `(I)I` 方法：

```c
int before_hook(dejavu_hook_context *context) {
    dejavu_hook_value argument;
    argument.kind = DEJAVU_HOOK_VALUE_I64;
    argument.value.i64_value = 4;

    dejavu_hook_value result;
    result.kind = DEJAVU_HOOK_VALUE_VOID;

    DEJAVU_HOOK_TRY(dejavu_hook_call(
        context,
        DEJAVU_HOOK_CALL_STATIC,
        0,
        "com.example.Target",
        "helper",
        "(I)I",
        &argument,
        1,
        &result));

    if (result.kind != DEJAVU_HOOK_VALUE_I64)
        return DEJAVU_HOOK_ERROR_TYPE;
    return result.value.i64_value == 7
        ? DEJAVU_HOOK_OK
        : DEJAVU_HOOK_ERROR_ARGUMENT;
}
```

instance 调用时将 `flags` 设为 0，并传入当前 callback 借用的 receiver。
调用是同步的，只能在当前 callback 线程完成，不能保存 receiver、参数或
结果到后台线程。

### 8.6 void 方法

void 方法没有结果 getter，但可以在 before 中提前返回 void：

```c
int before_hook(dejavu_hook_context *context) {
    dejavu_hook_log("skip original void method");
    return dejavu_hook_return_void(context);
}
```

## 9. 引用、异常和并发规则

这些规则是 ABI 的一部分：

- `dejavu_hook_context *` 只在当前 before/after 调用期间有效。
- 参数、receiver、result 和 helper 返回的对象都是借用 JNI local reference。
- 引用只能在当前 callback、当前线程使用，不能保存或传给其他线程。
- C source 没有 `JNIEnv`，也没有手工 `DeleteLocalRef`；runtime 在 dispatch
  结束时清理临时引用。
- 原 Java 方法抛出异常时会跳过 `after`，并向调用方传播同一个异常对象。
  桥接层只解开 `Method.invoke` 新增的一层 `InvocationTargetException`，
  保留原异常的类型和 cause。
- helper 产生的 JNI 异常会被清除并返回 `DEJAVU_HOOK_ERROR_JNI`，不会把
  偶然的 pending exception 留给原方法。
- native `SIGSEGV`、错误函数指针、栈破坏和死循环无法转换成 Lua 错误，
  可能直接终止目标进程。C callback 是受信任代码。
- native callbacks 可以在多个 Java 线程并发执行；共享状态必须使用
  原子操作或用户自己的同步方案。
- 同一线程递归进入已 hook 方法时，会绕过 Dejavu callback 并调用原方法。

当前 hook 表使用 copy-on-write snapshot 加 in-flight drain。`remove`/
`clear` 是逻辑状态变化，`uninstall` 才会等待 callback 并做物理清理；这
是轻量方案，不承诺通用 RCU 的全部语义。

## 10. `dejavuctl` CLI 和 RPC

CLI 会发现目标 PID 和 endpoint，创建临时 `adb forward`，完成 token 认证，
执行 Lua 管理请求后自动移除 forward。一次性模式仍然是一条命令只发送一段
Lua。命令在主机执行：

```sh
ADB_SERIAL=c44d68aa \
  ./zygisk/scripts/dejavuctl \
  -p bin.mt.plus \
  -e 'return 6 * 7'
# 42
```

也可以发送 Lua 文件：

```sh
ADB_SERIAL=c44d68aa \
  ./zygisk/scripts/dejavuctl \
  zygisk/tests/device/live-control-smoke.lua \
  bin.mt.plus
```

常用选项：

```text
-p, --process PROCESS   目标进程，默认 bin.mt.plus
-s, --serial SERIAL     adb serial，也可使用 ADB_SERIAL
--wait SECONDS          等待 Agent endpoint，默认 5 秒
--timeout SECONDS       RPC 交换总期限，默认 40 秒
-e, --execute CODE      执行一段内联 Lua 代码后退出
-i, --repl              保持会话并按行执行 Lua，直到 exit/quit/EOF
--watch FILE            先执行一次 FILE，再在每次保存后自动重新执行
--reconnect             验证同一个 PID 的 Agent 通道
```

CLI 支持 `nil`、布尔、整数、浮点数和字符串结果。Lua 错误、目标不可用
和协议错误写入 stderr，并返回非零状态。主机上的 `dejavuctl` 按当前用户
共用一把 advisory lock，跨目标进程和设备串行化调用。

Zygisk 在进程特化前协商 Agent 端点。Agent 就绪后，由 root companion 主动
连接 Agent 的 Unix socket，验证监听者的 PID、UID 并完成令牌认证。

REPL 模式会复用同一轮 PID/endpoint 发现、临时 `adb forward`、token 认证
和主机侧串行化逻辑；每输入一行就发送一次 Lua，请求之间不并发。使用
`exit`、`quit`、EOF 或 `Ctrl-D` 退出：

```sh
ADB_SERIAL=c44d68aa \
  ./zygisk/scripts/dejavuctl --repl -p bin.mt.plus
dejavu> return hook.list()
dejavu> quit
```

Watch 模式会在进入时先执行一次当前文件内容，然后通过轮询 `mtime` / size
监视变化；每次保存后都会重新读取整个文件并发送。使用 `Ctrl-C` 优雅退出，
脚本会像一次性模式一样清理临时 `adb forward` 和本地 lock：

```sh
ADB_SERIAL=c44d68aa \
  ./zygisk/scripts/dejavuctl --watch /absolute/path/to/live-control.lua -p bin.mt.plus
```

请求超时或丢失回复时，脚本可能已经产生副作用，CLI 会报告“执行结果未知”，
不会自动重放。只有 companion 明确确认 Agent 尚未收到请求时，才允许一次重连重试。
REPL/watch 会为下一条命令恢复连接；再次执行上一条脚本前应先核对目标状态。
App 和 CLI 默认等待 40 秒，覆盖 Lua stream 等待的 25 秒预算及 companion 的
30 秒 relay 期限。缩短客户端超时不会取消目标里的 Lua 执行。

Agent 通道断开后，root companion 每隔 250 ms 尝试重新连接。
只要 PID 没有改变，Lua 状态和已安装 hook 会保留。
可以用以下命令验证连接：

```sh
ADB_SERIAL=c44d68aa \
  ./zygisk/scripts/dejavuctl --reconnect -p bin.mt.plus
```

`--repl` 与 `--watch` 遇到这类断线时会沿用同样的退避重连逻辑，并在终端上
提示是否仍连回原 PID。若只是 Agent 通道短暂断开，保存的 Lua 状态和已装
hook 继续可用；若应用重启导致 PID 变化，CLI 会重新附着到新的 Agent。

旧的文件控制路径仍可用于兼容性和故障隔离：

```sh
ADB_SERIAL=c44d68aa \
  ./zygisk/scripts/push-control.sh \
  zygisk/tests/device/live-control-smoke.lua \
  bin.mt.plus
```

## 11. 从零开始的 MT Manager 示例

下面流程假设设备序列号为 `c44d68aa`，目标进程为 `bin.mt.plus`：

```sh
# 1. 构建和打包
make android-arm64
make -C zygisk test
make -C zygisk package

# 2. 推送安装包，之后在 APatch Manager 中安装并重启
adb -s c44d68aa push \
  zygisk/dist/dejavu-zygisk-v0.8.2-arm64.zip \
  /sdcard/Download/

# 3. 设置作用域并启动 MT Manager
./dejavu -s c44d68aa targets add bin.mt.plus
adb -s c44d68aa shell monkey -p bin.mt.plus 1

# 4. 发送最小 live control
ADB_SERIAL=c44d68aa \
  ./zygisk/scripts/dejavuctl -p bin.mt.plus \
  -e 'hook.log("MT live control connected"); return hook.list()'

# 5. 检查日志
adb -s c44d68aa logcat -d -s DejavuZygisk:V DejavuAgent:V DejavuHook:V
```

仓库中的可复用测试脚本：

```text
zygisk/tests/device/mt-manager-init.lua       # Activity.onResume 示例
zygisk/tests/device/live-control-smoke.lua    # CLI 连通性
zygisk/tests/device/mt-manager-stress.lua     # 并发、helper、remove、uninstall
```

## 12. 验证和排错

每次源码或文档改动后至少运行：

```sh
make -C zygisk test
git diff --check
```

设备 smoke/stress：

```sh
ADB_SERIAL=c44d68aa make -C zygisk deploy-agent
ADB_SERIAL=c44d68aa \
  ./zygisk/scripts/dejavuctl -p bin.mt.plus \
  zygisk/tests/device/mt-manager-stress.lua
```

测试失败时检查 `DejavuAgent`、`DejavuZygisk` 和 `DejavuHook` 日志标签。

完整设备验收脚本 `zygisk/scripts/device-test.sh` 会以单个测试目标覆盖
`config/targets.txt`，并删除运行目录中已有的 `*.lua` 控制文件。退出后仍保留
测试目标列表。请在专用测试设备上运行，或在测试前备份作用域配置并在测试后恢复。
`./dejavu test` 调用的是同一个脚本。

### 没有 Agent 日志

1. 确认 API 位于 26-37、设备为 arm64。
2. 确认 APatch + ZygiskNext 或 Magisk + Zygisk 已启用。
3. 确认 `targets.txt` 使用的是实际进程名。
4. 首次安装或 Loader 改动后重启 Zygote。
5. 查看 `DejavuZygisk` 的 `target skipped`、`target selected` 日志。

### 注入失败或偶发注入不进去

当目标应用偶发无法注入、Manager/CLI 提示未注入或连接不上时，先彻底强停应用再冷启动一次，紧接着抓取完整注入链路日志：

```sh
adb logcat -c
adb shell am force-stop <package>
# 手动或通过 am start 启动目标应用，复现一次失败后执行：
adb logcat -d -s DejavuZygisk:V DejavuAgent:V DejavuLSPlant:V LSPlant:V DejavuHook:V
```

按日志阶段逐段定位：

1. **完全没有 `target selected`（或出现 `unable to open config/targets.txt`）**
   - 检查 `config/` 与 `config/targets.txt` 的权限及 SELinux 上下文（`zygote` 需要能读取 `system_file`）：
     ```sh
     adb shell su -c 'ls -ldZ /data/adb/modules/dejavu_zygisk/config /data/adb/modules/dejavu_zygisk/config/targets.txt'
     ```
     正常应为 `0755` / `0644` 且上下文为 `u:object_r:system_file:s0`；如异常可执行 `chmod 755 .../config && chmod 644 .../targets.txt && chcon -R u:object_r:system_file:s0 /data/adb/modules/dejavu_zygisk/config`。
   - 确认目标进程确实已重启（Android 15 后台常驻/预热进程不会重新走 `preAppSpecialize`，修改 Scope 后必须先 `am force-stop` 再启动）。
   - 确认 `targets.txt` 填的是精确进程名（多进程应用需注意主进程与 `:push` 等子进程的区别）。
2. **有 `target selected`，但出现 `Agent creation failed` / `lsplant::Init failed`**
   - 查看紧随其后的 `DejavuAgent`、`DejavuLSPlant`、`LSPlant` 日志。
   - 注意：`ART symbol probe miss` 仅表示按 Android 版本链探测旧符号未命中并自动降级，**不代表错误**；只有同时出现 `lsplant::Init failed` 或 `LSPlant` 的 `Failed to init ...` 才是真正缺失必选 ART 符号。若在定制 ROM / 新版 ART APEX 上命中后者，反馈问题时请附上该日志与设备机型、Android 版本及补丁级别。
   - 若出现 `failed to read config/init.lua` 或 `unable to load Agent`，检查模块目录下 `lib/arm64-v8a/libdejavu_agent.so`、`libdejavu.so` 与 `config/init.lua` 是否完整且上下文正常。
3. **有 `target selected` 且已加载 Agent，但没有 `Agent control listener ready` 或报 `target Agent is not connected`**
   - 检查 `DejavuZygisk` 是否有 `connectCompanion failed` / `failed to negotiate Agent listener` / `companion Agent connection denied`。
   - 检查 `DejavuHook` / `DejavuAgent` 是否有 `unable to resolve app ClassLoader after handleBindApplication` 或 `Lua control initialization failed`（`config/init.lua` 报错会阻止控制监听启动；`config/early-hooks/<process>.lua` 阻塞也会延后 RPC 就绪）。
   - 若目标应用开启了多开/隐私空间或多进程，检查 `adb shell su -c 'pidof <process>; ls -lt /data/adb/modules/dejavu_zygisk/run'`，确认连接的是当前存活的主进程 PID。

### `target process is not running`

先启动目标应用，再确认：

```sh
adb shell pidof bin.mt.plus
adb shell ps -A | grep bin.mt.plus
```

### `RPC endpoint is not ready`

检查 `DejavuAgent` 日志中的应用绑定、Lua 初始化和 RPC 连接状态。先等待
应用完成启动。若目标进程早于 Agent 更新启动，重启目标应用后再试。

### Lua 或 C 编译失败

- 检查类名、方法名和 JNI descriptor 是否对应。
- C source 必须定义至少一个 callback。
- 不要包含目标进程中不存在的头文件或未导出的外部符号。
- 每个 helper 都检查返回码；优先使用 `DEJAVU_HOOK_TRY`。

### 目标应用崩溃

先通过 CLI 逻辑禁用 hook：

```sh
ADB_SERIAL=c44d68aa \
  ./zygisk/scripts/dejavuctl -p bin.mt.plus \
  -e 'return hook.clear()'
```

然后检查参数类型、对象引用生命周期、递归调用和外部符号声明。错误
函数指针、越界内存和阻塞 callback 无法由 Lua 层恢复。

### APatch WebUI 打不开

确认 APatch Manager 的模块卡片显示 `WebUI`，并确认模块目录存在：

```sh
adb shell su -c 'nsenter -t 1 -m -- \
  ls -l /data/adb/modules/dejavu_zygisk/webroot/index.html'
```

若 bridge 不可用，可用 Manager 或 `./dejavu targets` 设置作用域。已配置的
Zygisk Loader 和 Agent 可继续工作。

## 13. 设计边界

当前版本刻意保持小巧：

- 不在 Lua 中执行并行 callback。
- 不提供 native fault recovery、callback 强制超时或跨线程 JNI handle。
- 不把 raw `JNIEnv`、`jmethodID` 或 reflective `Method` 暴露给 TinyCC C。
- 不承诺物理卸载后所有极晚到达的 ART bridge 调用都消失；内部 tombstone
  会保留必要的原方法引用。

需要更强隔离时，应增加独立 native worker 或版本化 ABI，而不是在现有
callback 中偷偷引入后台线程和长期 JNI 引用。
