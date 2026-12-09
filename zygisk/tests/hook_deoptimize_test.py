#!/usr/bin/env python3
"""Compile and test verbatim HookManager::Impl::load_class, deoptimize, and lua_deoptimize."""
import os
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
PROJECT = ROOT.parent


def extract_function(source: str, signature: str) -> str:
    start = source.index(signature)
    body = source.index("{", start)
    depth = 1
    cursor = body + 1
    while depth:
        depth += (source[cursor] == "{") - (source[cursor] == "}")
        cursor += 1
    return source[start:cursor] + "\n"


HARNESS = r'''
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <iostream>
#include <string>
#include <vector>

#include <jni.h>
#include "dejavu.h"
#include "hook_signature.h"
#include "lsplant_backend.h"

struct FakeJniState {
    bool pending_exception = false;
    bool throw_on_deoptimize = false;
    bool deoptimize_return = true;
    bool is_proxy = false;
    bool only_static = false;
    bool method_missing = false;
    bool class_missing = false;
    bool reflect_fails = false;
    bool push_frame_fails = false;
    jint modifiers = 0x0001; // PUBLIC
    int backend_calls = 0;
    int push_frames = 0;
    int pop_frames = 0;
    int local_refs_allocated = 0;
    int local_refs_deleted = 0;
    int frame_refs_allocated = 0;
    std::string last_loaded_name;
    jboolean last_reflected_static = JNI_FALSE;
} g_jni;

static int kLoaderClassTag = 1;
static int kTargetClassTag = 2;
static int kProxyClassTag = 3;
static int kMemberClassTag = 4;
static int kReflectedTag = 5;
static int kStringTag = 6;
static int kLoadClassMid = 7;
static int kIsProxyMid = 8;
static int kGetModifiersMid = 9;
static int kTargetMid = 10;

struct JNIEnv {
    jboolean ExceptionCheck() { return g_jni.pending_exception ? JNI_TRUE : JNI_FALSE; }
    void ExceptionClear() { g_jni.pending_exception = false; }
    jint PushLocalFrame(jint) {
        if (g_jni.push_frame_fails) {
            g_jni.pending_exception = true;
            return JNI_ERR;
        }
        ++g_jni.push_frames;
        return JNI_OK;
    }
    jobject PopLocalFrame(jobject result) {
        ++g_jni.pop_frames;
        g_jni.frame_refs_allocated = 0;
        return result;
    }
    jclass FindClass(const char *name) {
        assert(!g_jni.pending_exception);
        if (std::strcmp(name, "java/lang/ClassLoader") == 0) {
            ++g_jni.local_refs_allocated;
            return &kLoaderClassTag;
        }
        if (std::strcmp(name, "java/lang/reflect/Proxy") == 0) {
            ++g_jni.frame_refs_allocated;
            return &kProxyClassTag;
        }
        if (std::strcmp(name, "java/lang/reflect/Member") == 0) {
            ++g_jni.frame_refs_allocated;
            return &kMemberClassTag;
        }
        g_jni.last_loaded_name = name;
        if (g_jni.class_missing) {
            g_jni.pending_exception = true;
            return nullptr;
        }
        ++g_jni.frame_refs_allocated;
        return &kTargetClassTag;
    }
    jmethodID GetMethodID(jclass cls, const char *name, const char *sig) {
        assert(!g_jni.pending_exception && cls != nullptr);
        if (cls == &kLoaderClassTag && std::strcmp(name, "loadClass") == 0)
            return &kLoadClassMid;
        if (cls == &kMemberClassTag && std::strcmp(name, "getModifiers") == 0)
            return &kGetModifiersMid;
        (void)sig;
        if (g_jni.only_static || g_jni.method_missing) {
            g_jni.pending_exception = true;
            return nullptr;
        }
        return &kTargetMid;
    }
    jmethodID GetStaticMethodID(jclass cls, const char *name, const char *sig) {
        assert(!g_jni.pending_exception && cls != nullptr);
        if (cls == &kProxyClassTag && std::strcmp(name, "isProxyClass") == 0)
            return &kIsProxyMid;
        (void)sig;
        if (g_jni.method_missing) {
            g_jni.pending_exception = true;
            return nullptr;
        }
        return &kTargetMid;
    }
    jstring NewStringUTF(const char *bytes) {
        assert(!g_jni.pending_exception && bytes != nullptr);
        g_jni.last_loaded_name = bytes;
        ++g_jni.local_refs_allocated;
        return &kStringTag;
    }
    jobject CallObjectMethod(jobject, jmethodID mid, ...) {
        assert(!g_jni.pending_exception && mid == &kLoadClassMid);
        if (g_jni.class_missing) {
            g_jni.pending_exception = true;
            return nullptr;
        }
        ++g_jni.frame_refs_allocated;
        return &kTargetClassTag;
    }
    jboolean CallStaticBooleanMethod(jclass cls, jmethodID mid, ...) {
        assert(!g_jni.pending_exception && cls == &kProxyClassTag && mid == &kIsProxyMid);
        return g_jni.is_proxy ? JNI_TRUE : JNI_FALSE;
    }
    jint CallIntMethod(jobject obj, jmethodID mid, ...) {
        assert(!g_jni.pending_exception && obj == &kReflectedTag && mid == &kGetModifiersMid);
        return g_jni.modifiers;
    }
    jobject ToReflectedMethod(jclass cls, jmethodID mid, jboolean is_static) {
        assert(!g_jni.pending_exception && cls == &kTargetClassTag && mid == &kTargetMid);
        g_jni.last_reflected_static = is_static;
        if (g_jni.reflect_fails) {
            g_jni.pending_exception = true;
            return nullptr;
        }
        ++g_jni.frame_refs_allocated;
        return &kReflectedTag;
    }
    void DeleteLocalRef(jobject ref) {
        if (ref == &kLoaderClassTag || ref == &kStringTag)
            ++g_jni.local_refs_deleted;
    }
};

static bool fake_backend_deoptimize(JNIEnv *env, jobject method) {
    assert(env != nullptr && method == &kReflectedTag);
    ++g_jni.backend_calls;
    if (g_jni.throw_on_deoptimize) {
        g_jni.pending_exception = true;
        return false;
    }
    return g_jni.deoptimize_return;
}

namespace {
void set_error(std::string *error, const char *message) {
    if (error != nullptr)
        error->assign(message != nullptr ? message : "unknown error");
}
void copy_error(char *error, size_t error_size, const std::string &message) {
    if (error != nullptr && error_size != 0)
        std::snprintf(error, error_size, "%s", message.c_str());
}
std::string value_string(const dejavu_value &value) {
    return value.string_value == nullptr ? std::string()
                                         : std::string(value.string_value, value.string_size);
}
} // namespace

struct HookManager {
    struct Impl {
        JNIEnv *env = nullptr;
        const DejavuLsplantBackend *backend = nullptr;
        jobject app_class_loader = nullptr;
        JNIEnv *current_env() { return env; }
        jobject load_class(JNIEnv *env, const std::string &name, jobject loader);
        bool deoptimize(JNIEnv *env, const std::string &class_name, const std::string &method_name,
                        const std::string &signature, jobject loader, bool *deoptimized,
                        std::string *error);
        static int lua_deoptimize(dejavu_control_session *, void *, const dejavu_value *, size_t,
                                  dejavu_value *, char *, size_t);
    };
};

#include "extracted_deoptimize.inl"

static dejavu_value str_val(const char *s, size_t n) {
    dejavu_value v{};
    v.type = DEJAVU_VALUE_STRING;
    v.string_value = s;
    v.string_size = n;
    return v;
}
static dejavu_value str_val(const char *s) {
    return str_val(s, std::strlen(s));
}

int main() {
    JNIEnv env;
    DejavuLsplantBackend backend{};
    backend.abi_version = 1;
    backend.deoptimize = fake_backend_deoptimize;
    int fake_loader = 42;
    HookManager::Impl mgr{};
    mgr.env = &env;
    mgr.backend = &backend;
    mgr.app_class_loader = &fake_loader;

    dejavu_value res{};
    char err[256]{};

    // 1. Concrete instance method with slash normalization & zero local-ref leak
    g_jni = {};
    dejavu_value args1[] = {str_val("com/example/Foo"), str_val("bar"), str_val("(I)V")};
    assert(HookManager::Impl::lua_deoptimize(nullptr, &mgr, args1, 3, &res, err, sizeof(err)) ==
           DEJAVU_OK);
    assert(res.type == DEJAVU_VALUE_BOOLEAN && res.boolean_value == 1);
    assert(g_jni.last_loaded_name == "com.example.Foo");
    assert(g_jni.last_reflected_static == JNI_FALSE);
    assert(g_jni.backend_calls == 1);
    assert(g_jni.local_refs_allocated == g_jni.local_refs_deleted);
    assert(g_jni.push_frames == 1 && g_jni.pop_frames == 1);

    // 2. Static method fallback
    g_jni = {};
    g_jni.only_static = true;
    assert(HookManager::Impl::lua_deoptimize(nullptr, &mgr, args1, 3, &res, err, sizeof(err)) ==
           DEJAVU_OK);
    assert(res.boolean_value == 1 && g_jni.last_reflected_static == JNI_TRUE);
    assert(g_jni.backend_calls == 1 && g_jni.local_refs_allocated == g_jni.local_refs_deleted);

    // 3. Abstract method safely returns false WITHOUT invoking LSPlant backend
    g_jni = {};
    g_jni.modifiers = 0x0401; // PUBLIC | ABSTRACT
    assert(HookManager::Impl::lua_deoptimize(nullptr, &mgr, args1, 3, &res, err, sizeof(err)) ==
           DEJAVU_OK);
    assert(res.boolean_value == 0 && g_jni.backend_calls == 0);
    assert(g_jni.local_refs_allocated == g_jni.local_refs_deleted);

    // 4. Native method safely returns false WITHOUT invoking LSPlant backend
    g_jni = {};
    g_jni.modifiers = 0x0109; // PUBLIC | STATIC | NATIVE
    assert(HookManager::Impl::lua_deoptimize(nullptr, &mgr, args1, 3, &res, err, sizeof(err)) ==
           DEJAVU_OK);
    assert(res.boolean_value == 0 && g_jni.backend_calls == 0);

    // 5. Dynamic Proxy class safely returns false WITHOUT invoking LSPlant backend
    g_jni = {};
    g_jni.is_proxy = true;
    assert(HookManager::Impl::lua_deoptimize(nullptr, &mgr, args1, 3, &res, err, sizeof(err)) ==
           DEJAVU_OK);
    assert(res.boolean_value == 0 && g_jni.backend_calls == 0);

    // 6. <clinit>, invalid signature, embedded NUL, bad arg count all rejected cleanly
    g_jni = {};
    dejavu_value clinit_args[] = {str_val("com.example.Foo"), str_val("<clinit>"), str_val("()V")};
    assert(HookManager::Impl::lua_deoptimize(nullptr, &mgr, clinit_args, 3, &res, err,
                                             sizeof(err)) != DEJAVU_OK);
    assert(std::strstr(err, "<clinit>") != nullptr);

    dejavu_value bad_sig[] = {str_val("com.example.Foo"), str_val("bar"), str_val("not-a-sig")};
    assert(HookManager::Impl::lua_deoptimize(nullptr, &mgr, bad_sig, 3, &res, err, sizeof(err)) !=
           DEJAVU_OK);

    const char nul_cls[] = {'a', '\0', 'b'};
    dejavu_value nul_args[] = {str_val(nul_cls, sizeof(nul_cls)), str_val("bar"), str_val("()V")};
    assert(HookManager::Impl::lua_deoptimize(nullptr, &mgr, nul_args, 3, &res, err, sizeof(err)) !=
           DEJAVU_OK);

    assert(HookManager::Impl::lua_deoptimize(nullptr, &mgr, args1, 2, &res, err, sizeof(err)) ==
           DEJAVU_ERROR_INVALID_ARGUMENT);

    // 7. Pending JNI exception before call is rejected cleanly
    g_jni = {};
    g_jni.pending_exception = true;
    assert(HookManager::Impl::lua_deoptimize(nullptr, &mgr, args1, 3, &res, err, sizeof(err)) !=
           DEJAVU_OK);
    assert(std::strstr(err, "pending JNI exception") != nullptr);

    // 8. Backend throwing exception clears it and reports error
    g_jni = {};
    g_jni.throw_on_deoptimize = true;
    assert(HookManager::Impl::lua_deoptimize(nullptr, &mgr, args1, 3, &res, err, sizeof(err)) !=
           DEJAVU_OK);
    assert(!g_jni.pending_exception && g_jni.push_frames == g_jni.pop_frames);

    // 9. Class missing / method missing clear exceptions and leak zero local refs
    g_jni = {};
    g_jni.class_missing = true;
    assert(HookManager::Impl::lua_deoptimize(nullptr, &mgr, args1, 3, &res, err, sizeof(err)) !=
           DEJAVU_OK);
    assert(!g_jni.pending_exception && g_jni.local_refs_allocated == g_jni.local_refs_deleted &&
           g_jni.push_frames == g_jni.pop_frames);

    g_jni = {};
    g_jni.method_missing = true;
    assert(HookManager::Impl::lua_deoptimize(nullptr, &mgr, args1, 3, &res, err, sizeof(err)) !=
           DEJAVU_OK);
    assert(!g_jni.pending_exception && g_jni.local_refs_allocated == g_jni.local_refs_deleted &&
           g_jni.push_frames == g_jni.pop_frames);

    // 10. Boot loader (loader == nullptr), reflection failure, and PushLocalFrame failure
    g_jni = {};
    mgr.app_class_loader = nullptr;
    dejavu_value boot_args[] = {str_val("java.lang.String"), str_val("length"), str_val("()I")};
    assert(HookManager::Impl::lua_deoptimize(nullptr, &mgr, boot_args, 3, &res, err, sizeof(err)) ==
           DEJAVU_OK);
    assert(res.boolean_value == 1 && g_jni.last_loaded_name == "java/lang/String");
    mgr.app_class_loader = &fake_loader;

    g_jni = {};
    g_jni.reflect_fails = true;
    assert(HookManager::Impl::lua_deoptimize(nullptr, &mgr, args1, 3, &res, err, sizeof(err)) !=
           DEJAVU_OK);
    assert(!g_jni.pending_exception && g_jni.push_frames == g_jni.pop_frames);

    g_jni = {};
    g_jni.push_frame_fails = true;
    assert(HookManager::Impl::lua_deoptimize(nullptr, &mgr, args1, 3, &res, err, sizeof(err)) !=
           DEJAVU_OK);
    assert(!g_jni.pending_exception && g_jni.push_frames == 0 && g_jni.pop_frames == 0);

    std::cout << "OK: hook.deoptimize and load_class safety contract\n";
    return 0;
}
'''


def main() -> None:
    cxx = os.environ.get("CXX", "c++")
    hook_manager = (ROOT / "src/hook_manager.cpp").read_text()
    hook_control = (ROOT / "src/hook_control.cpp").read_text()
    extracted = (
        extract_function(hook_manager, "jobject HookManager::Impl::load_class(")
        + "\n"
        + extract_function(hook_manager, "bool HookManager::Impl::deoptimize(")
        + "\n"
        + extract_function(hook_control, "int HookManager::Impl::lua_deoptimize(")
    )
    with tempfile.TemporaryDirectory(prefix="dejavu-deopt-test-") as td:
        tmp = Path(td)
        (tmp / "jni.h").write_text(
            "#pragma once\n"
            "using jboolean = unsigned char;\n"
            "using jint = int;\n"
            "using jobject = void *;\n"
            "using jclass = void *;\n"
            "using jstring = void *;\n"
            "using jmethodID = void *;\n"
            "constexpr jboolean JNI_FALSE = 0;\n"
            "constexpr jboolean JNI_TRUE = 1;\n"
            "constexpr jint JNI_OK = 0;\n"
            "constexpr jint JNI_ERR = -1;\n"
            "struct JNIEnv;\n"
            "struct JavaVM;\n"
        )
        (tmp / "extracted_deoptimize.inl").write_text(extracted)
        test_cpp = tmp / "test.cpp"
        test_cpp.write_text(HARNESS)
        binary = tmp / "hook_deoptimize_test"
        subprocess.run(
            [
                cxx,
                "-std=c++17",
                "-Wall",
                "-Wextra",
                "-Werror",
                f"-I{tmp}",
                f"-I{ROOT / 'include'}",
                f"-I{PROJECT / 'include'}",
                str(test_cpp),
                str(ROOT / "src/hook_signature.cpp"),
                "-o",
                str(binary),
            ],
            check=True,
        )
        subprocess.run([str(binary)], check=True, timeout=15)


if __name__ == "__main__":
    main()
