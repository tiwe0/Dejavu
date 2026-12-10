cmake_minimum_required(VERSION 3.31)
project(dejavu_zygisk LANGUAGES C CXX ASM)

if(NOT ANDROID)
    message(FATAL_ERROR "The Zygisk module must be cross-compiled for Android")
endif()
if(NOT ANDROID_ABI STREQUAL "arm64-v8a")
    message(FATAL_ERROR "Only arm64-v8a is supported")
endif()

set(CMAKE_C_STANDARD 17)
set(CMAKE_CXX_STANDARD 23)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_POSITION_INDEPENDENT_CODE ON)
set(cxx_DIR "${CMAKE_CURRENT_SOURCE_DIR}/cmake/cxx" CACHE PATH "" FORCE)

set(LSPLANT_BUILD_SHARED OFF CACHE BOOL "" FORCE)
set(DEX_BUILDER_BUILD_SHARED OFF CACHE BOOL "" FORCE)
add_subdirectory(
    third_party/LSPlant/lsplant/src/main/jni
    ${CMAKE_CURRENT_BINARY_DIR}/lsplant
    EXCLUDE_FROM_ALL
)

# Compile the pinned, maintained source patch; an imported Prefab archive would
# silently bypass native-hook publication and permission fixes.
set(DOBBY_DEBUG OFF CACHE BOOL "" FORCE)
set(DOBBY_BUILD_EXAMPLE OFF CACHE BOOL "" FORCE)
set(DOBBY_BUILD_TEST OFF CACHE BOOL "" FORCE)
set(NearBranch ON CACHE BOOL "" FORCE)
set(Plugin.SymbolResolver OFF CACHE BOOL "" FORCE)
add_subdirectory(third_party/Dobby ${CMAKE_CURRENT_BINARY_DIR}/dobby EXCLUDE_FROM_ALL)

set(JIT_PRELUDE_GENERATED_DIR ${CMAKE_CURRENT_BINARY_DIR}/generated/jit-prelude)
add_custom_command(
    OUTPUT ${JIT_PRELUDE_GENERATED_DIR}/jit_prelude_generated.h
    COMMAND ${CMAKE_COMMAND}
        -DINPUT=${CMAKE_CURRENT_SOURCE_DIR}/../include/dejavu_jit.h
        -DOUTPUT=${JIT_PRELUDE_GENERATED_DIR}/jit_prelude_generated.h
        -P ${CMAKE_CURRENT_SOURCE_DIR}/scripts/generate-jit-prelude.cmake
    DEPENDS
        ${CMAKE_CURRENT_SOURCE_DIR}/../include/dejavu_jit.h
        ${CMAKE_CURRENT_SOURCE_DIR}/scripts/generate-jit-prelude.cmake
    VERBATIM
)
add_custom_target(jit_prelude_generated
    DEPENDS ${JIT_PRELUDE_GENERATED_DIR}/jit_prelude_generated.h)

set(LUA_RPC_GENERATED_DIR ${CMAKE_CURRENT_BINARY_DIR}/generated/lua-rpc)
add_custom_command(
    OUTPUT ${LUA_RPC_GENERATED_DIR}/lua_rpc_bootstrap_generated.h
    COMMAND ${CMAKE_COMMAND}
        -DINPUT=${CMAKE_CURRENT_SOURCE_DIR}/config/rpc.lua
        -DOUTPUT=${LUA_RPC_GENERATED_DIR}/lua_rpc_bootstrap_generated.h
        -P ${CMAKE_CURRENT_SOURCE_DIR}/scripts/generate-lua-rpc.cmake
    DEPENDS config/rpc.lua scripts/generate-lua-rpc.cmake
    VERBATIM
)

set(LUA_RESOURCES_GENERATED_DIR ${CMAKE_CURRENT_BINARY_DIR}/generated/lua-resources)
add_custom_command(
    OUTPUT ${LUA_RESOURCES_GENERATED_DIR}/lua_resources_bootstrap_generated.h
    COMMAND ${CMAKE_COMMAND}
        -DINPUT=${CMAKE_CURRENT_SOURCE_DIR}/config/resources.lua
        -DOUTPUT=${LUA_RESOURCES_GENERATED_DIR}/lua_resources_bootstrap_generated.h
        -P ${CMAKE_CURRENT_SOURCE_DIR}/scripts/generate-lua-resources.cmake
    DEPENDS config/resources.lua scripts/generate-lua-resources.cmake
    VERBATIM
)

set(HOOK_BRIDGE_GENERATED_DIR ${CMAKE_CURRENT_BINARY_DIR}/generated/hook-bridge)
add_custom_command(
    OUTPUT ${HOOK_BRIDGE_GENERATED_DIR}/hook_bridge_dex.h
    COMMAND
        ${CMAKE_COMMAND} -E env
        DEJAVU_RUN_DEVICE_STRESS=$<IF:$<BOOL:${DEJAVU_RUN_DEVICE_STRESS}>,1,0>
        ${CMAKE_CURRENT_SOURCE_DIR}/scripts/generate-hook-bridge.sh
        ${HOOK_BRIDGE_GENERATED_DIR}
    DEPENDS
        java/io/dejavu/bridge/HookBridge.java
        tests/device/java/io/dejavu/bridge/HookStress.java
        scripts/generate-hook-bridge.sh
    VERBATIM
)

add_library(dejavu_agent SHARED
    ${LUA_RPC_GENERATED_DIR}/lua_rpc_bootstrap_generated.h
    ${LUA_RESOURCES_GENERATED_DIR}/lua_resources_bootstrap_generated.h
    ${HOOK_BRIDGE_GENERATED_DIR}/hook_bridge_dex.h
    src/aarch64_adrp_add.cpp
    src/art_elf_resolver.cpp
    src/agent.cpp
    src/agent_startup_scripts.cpp
    src/control_channel.cpp
    src/dejavu_runtime.cpp
    src/hook_api_java_call.cpp
    src/hook_api_primitives.cpp
    src/hook_api_runtime.cpp
    src/hook_api_stream.cpp
    src/hook_api_bytes.cpp
    src/hook_api_strings.cpp
    src/hook_event_sink.cpp
    src/hook_compile_diagnostics.cpp
    src/hook_control.cpp
    src/hook_dispatch.cpp
    src/hook_manager.cpp
    src/hook_signature.cpp
    src/lsplant_backend.cpp
    src/lsplant_runtime.cpp
    src/native_hook_manager.cpp
    src/mapping_protection.cpp
    src/java_invoker.cpp
    src/plugin_manager.cpp
    src/rpc_service.cpp
    src/lua_rpc_bindings.cpp
    ../router/third_party/cJSON/cJSON.c
    src/sha256.cpp
    src/stream_service.cpp
    src/root_helper_client.cpp
    src/agent_helpers.cpp
)

add_library(dejavu_zygisk SHARED
    src/control_channel.cpp
    src/module.cpp
    src/target_config.cpp
)

add_library(kcp_static STATIC third_party/kcp/ikcp.c)
target_include_directories(kcp_static PRIVATE third_party/kcp)
target_compile_options(kcp_static PRIVATE -w)

add_library(xz_embedded_static STATIC
    third_party/xz-embedded/xz_crc32.c
    third_party/xz-embedded/xz_crc64.c
    third_party/xz-embedded/xz_sha256.c
    third_party/xz-embedded/xz_dec_bcj.c
    third_party/xz-embedded/xz_dec_lzma2.c
    third_party/xz-embedded/xz_dec_stream.c
)
target_include_directories(xz_embedded_static PUBLIC third_party/xz-embedded)
target_compile_definitions(xz_embedded_static
    PUBLIC
        DEJAVU_WITH_XZ_EMBEDDED=1
        XZ_USE_CRC64
        XZ_DEC_CONCATENATED
    PRIVATE
        XZ_USE_SHA256
        XZ_DEC_ANY_CHECK
        XZ_DEC_ARM64
        XZ_DEC_ARM
        XZ_DEC_ARMTHUMB
)
target_compile_options(xz_embedded_static PRIVATE
    -w
    -fvisibility=hidden
    -ffunction-sections
    -fdata-sections
)

target_include_directories(dejavu_agent PRIVATE
    include
    ../include
    third_party/kcp
    third_party/xz-embedded
    third_party/Dobby/source
    ../router/third_party/cJSON
    ${HOOK_BRIDGE_GENERATED_DIR}
    ${JIT_PRELUDE_GENERATED_DIR}
    ${LUA_RPC_GENERATED_DIR}
    ${LUA_RESOURCES_GENERATED_DIR}
)
add_dependencies(dejavu_agent jit_prelude_generated)
target_link_libraries(dejavu_agent PRIVATE kcp_static xz_embedded_static)
target_include_directories(dejavu_zygisk PRIVATE
    include
    ../include
)
target_compile_definitions(dejavu_agent PRIVATE
    DEJAVU_WITH_LSPLANT=1
    DEJAVU_RUN_DEVICE_SMOKE=$<IF:$<BOOL:${DEJAVU_RUN_DEVICE_SMOKE}>,1,0>
    DEJAVU_RUN_DEVICE_STRESS=$<IF:$<BOOL:${DEJAVU_RUN_DEVICE_STRESS}>,1,0>
)
target_compile_options(dejavu_agent PRIVATE
    -Wall
    -Wextra
    -Werror
    -fvisibility=hidden
    -fvisibility-inlines-hidden
    -ffunction-sections
    -fdata-sections
    -fno-omit-frame-pointer
)
target_link_options(dejavu_agent PRIVATE
    -Wl,--gc-sections
    -Wl,--no-undefined
    -Wl,-z,max-page-size=16384
    -Wl,--version-script,${CMAKE_CURRENT_SOURCE_DIR}/config/agent-exports.map
)
target_link_libraries(dejavu_agent PRIVATE
    lsplant_static
    dobby_static
    log
    dl
    z
)
target_compile_options(dejavu_zygisk PRIVATE
    -Wall
    -Wextra
    -Werror
    -fvisibility=hidden
    -fvisibility-inlines-hidden
    -ffunction-sections
    -fdata-sections
    -fno-omit-frame-pointer
)
target_link_options(dejavu_zygisk PRIVATE
    -Wl,--gc-sections
    -Wl,--no-undefined
    -Wl,-z,max-page-size=16384
    -Wl,--version-script,${CMAKE_CURRENT_SOURCE_DIR}/config/exports.map
)
target_link_libraries(dejavu_zygisk PRIVATE log dl)
add_executable(dejavu_root_helper
    root_helper/root_helper.cpp
)
target_include_directories(dejavu_root_helper PRIVATE
    include
    ../include
)
target_compile_options(dejavu_root_helper PRIVATE
    -Wall
    -Wextra
    -Werror
    -fvisibility=hidden
)
target_link_options(dejavu_root_helper PRIVATE
    -Wl,--no-undefined
    -Wl,-z,max-page-size=16384
    -static-libstdc++
)
set_target_properties(dejavu_root_helper PROPERTIES
    OUTPUT_NAME dejavu-root-helper
    ANDROID_SUPPORT_FLEXIBLE_PAGE_SIZES ON
)

add_executable(dejavu_rpc_bridge
    rpc_bridge/rpc_bridge.cpp
    src/control_channel.cpp
    ../router/third_party/cJSON/cJSON.c
)
target_include_directories(dejavu_rpc_bridge PRIVATE include ../router/third_party/cJSON)
target_compile_options(dejavu_rpc_bridge PRIVATE
    -Wall -Wextra -Werror -ffunction-sections -fdata-sections
)
target_link_options(dejavu_rpc_bridge PRIVATE
    -Wl,--gc-sections -Wl,--no-undefined -Wl,-z,max-page-size=16384 -static-libstdc++
)
set_target_properties(dejavu_rpc_bridge PROPERTIES
    OUTPUT_NAME dejavu-rpc-bridge
    ANDROID_SUPPORT_FLEXIBLE_PAGE_SIZES ON
)

set_target_properties(dejavu_agent PROPERTIES
    OUTPUT_NAME dejavu_agent
    ANDROID_SUPPORT_FLEXIBLE_PAGE_SIZES ON
)
set_target_properties(dejavu_zygisk PROPERTIES
    OUTPUT_NAME dejavu_zygisk
    ANDROID_SUPPORT_FLEXIBLE_PAGE_SIZES ON
)

# The router is an independent executable, never linked into injected targets.
add_subdirectory(../router ${CMAKE_CURRENT_BINARY_DIR}/router)
