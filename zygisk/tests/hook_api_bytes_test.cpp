#include <cassert>
#include <cstdio>
#include <cstring>
#include <string>

#include "hook_api_runtime_internal.h"

namespace dejavu_hook_internal {

int mark_context_error(dejavu_hook_context *context, int status) {
    if (context != nullptr && context->helper_status == DEJAVU_HOOK_OK) {
        context->helper_status = status;
    }
    return status;
}

int check_context(dejavu_hook_context *context) {
    if (context == nullptr || context->env == nullptr || context->signature == nullptr ||
        context->jni == nullptr) {
        return mark_context_error(context, DEJAVU_HOOK_ERROR_ARGUMENT);
    }
    return DEJAVU_HOOK_OK;
}

int check_argument(dejavu_hook_context *context, unsigned int index, char *kind, jobject *boxed) {
    const int status = check_context(context);
    if (status != DEJAVU_HOOK_OK || index >= context->signature->parameters.size() ||
        context->arguments == nullptr) {
        return mark_context_error(context, DEJAVU_HOOK_ERROR_ARGUMENT);
    }
    *kind = context->signature->parameters[index];
    *boxed = context->env->GetObjectArrayElement(
        context->arguments, static_cast<jsize>(context->argument_offset + index));
    if (context->env->ExceptionCheck()) {
        context->env->ExceptionClear();
        return mark_context_error(context, DEJAVU_HOOK_ERROR_JNI);
    }
    return DEJAVU_HOOK_OK;
}

void clear_local(JNIEnv *env, jobject value) {
    if (env != nullptr && value != nullptr) {
        env->DeleteLocalRef(value);
    }
}

int replace_result(dejavu_hook_context *context, jobject result) {
    context->result = result;
    context->result_owned = true;
    context->result_set = true;
    return DEJAVU_HOOK_OK;
}

} // namespace dejavu_hook_internal

int main() {
    JNIEnv env;
    DejavuHookJniApi jni_api{};
    DejavuHookSignature sig{};
    sig.parameters = {'L', 'I'};
    sig.result = 'L';

    int args_tag = 100;
    int arr_tag = 101;

    dejavu_hook_context ctx{};
    ctx.env = &env;
    ctx.phase = DEJAVU_HOOK_PHASE_BEFORE;
    ctx.arguments = &args_tag;
    ctx.signature = &sig;
    ctx.jni = &jni_api;

    env.bytes = std::string("\x00\x11\x22\x33\x44\x55\x66\x77", 8);
    env.arg_elements[0] = &arr_tag;

    // 1. byte_array_length & chunked read_byte_array (including offset, EOF, out-of-range)
    size_t len = 0;
    assert(dejavu_hook_byte_array_length(&ctx, &arr_tag, &len) == DEJAVU_HOOK_OK);
    assert(len == 8);

    unsigned char chunk[3] = {};
    size_t copied = 0;
    assert(dejavu_hook_read_byte_array(&ctx, &arr_tag, 2, chunk, sizeof(chunk), &copied) ==
           DEJAVU_HOOK_OK);
    assert(copied == 3 && chunk[0] == 0x22 && chunk[1] == 0x33 && chunk[2] == 0x44);

    assert(dejavu_hook_read_byte_array(&ctx, &arr_tag, 6, chunk, sizeof(chunk), &copied) ==
           DEJAVU_HOOK_OK);
    assert(copied == 2 && chunk[0] == 0x66 && chunk[1] == 0x77);

    // EOF (offset == length) returns 0 copied and OK
    assert(dejavu_hook_read_byte_array(&ctx, &arr_tag, 8, chunk, sizeof(chunk), &copied) ==
           DEJAVU_HOOK_OK);
    assert(copied == 0);

    // Out-of-range offset returns ERROR_RANGE
    assert(dejavu_hook_read_byte_array(&ctx, &arr_tag, 9, chunk, sizeof(chunk), &copied) ==
           DEJAVU_HOOK_ERROR_RANGE);
    ctx.helper_status = DEJAVU_HOOK_OK;

    // 2. write_byte_array in-place mutation + bounds/overflow guard
    const unsigned char patch[3] = {0xaa, 0xbb, 0xcc};
    assert(dejavu_hook_write_byte_array(&ctx, &arr_tag, 3, patch, sizeof(patch)) == DEJAVU_HOOK_OK);
    assert(static_cast<unsigned char>(env.bytes[3]) == 0xaa &&
           static_cast<unsigned char>(env.bytes[4]) == 0xbb &&
           static_cast<unsigned char>(env.bytes[5]) == 0xcc);
    assert(dejavu_hook_write_byte_array(&ctx, &arr_tag, 6, patch, sizeof(patch)) ==
           DEJAVU_HOOK_ERROR_RANGE);
    assert(dejavu_hook_write_byte_array(&ctx, &arr_tag, 1, patch, static_cast<size_t>(-1)) ==
           DEJAVU_HOOK_ERROR_RANGE);
    ctx.helper_status = DEJAVU_HOOK_OK;

    // 3. new_byte_array
    void *created = nullptr;
    const unsigned char payload[4] = {0xde, 0xad, 0xbe, 0xef};
    assert(dejavu_hook_new_byte_array(&ctx, payload, sizeof(payload), &created) == DEJAVU_HOOK_OK);
    assert(created == &env.created_array_tag && env.created_bytes.size() == 4 &&
           std::memcmp(env.created_bytes.data(), payload, 4) == 0);
    // Empty byte[] allowed even with NULL data
    assert(dejavu_hook_new_byte_array(&ctx, nullptr, 0, &created) == DEJAVU_HOOK_OK);
    assert(env.created_bytes.empty());

    // 4. get_arg_bytes: probe (capacity == 0), too-small (ERROR_RANGE), exact fit, primitive arg
    size_t total = 0;
    assert(dejavu_hook_get_arg_bytes(&ctx, 0, nullptr, 0, &total) == DEJAVU_HOOK_OK);
    assert(total == 8);

    unsigned char small_buf[4] = {};
    assert(dejavu_hook_get_arg_bytes(&ctx, 0, small_buf, sizeof(small_buf), &total) ==
           DEJAVU_HOOK_ERROR_RANGE);
    assert(total == 8);
    ctx.helper_status = DEJAVU_HOOK_OK;

    unsigned char full_buf[8] = {};
    assert(dejavu_hook_get_arg_bytes(&ctx, 0, full_buf, sizeof(full_buf), &total) ==
           DEJAVU_HOOK_OK);
    assert(total == 8 && std::memcmp(full_buf, env.bytes.data(), 8) == 0);

    // Primitive arg index 1 ('I') rejected with ERROR_TYPE
    assert(dejavu_hook_get_arg_bytes(&ctx, 1, full_buf, sizeof(full_buf), &total) ==
           DEJAVU_HOOK_ERROR_TYPE);
    ctx.helper_status = DEJAVU_HOOK_OK;

    // 5. set_arg_bytes (valid in BEFORE, rejected in AFTER)
    assert(dejavu_hook_set_arg_bytes(&ctx, 0, payload, sizeof(payload)) == DEJAVU_HOOK_OK);
    assert(env.last_set_element == &env.created_array_tag);

    ctx.phase = DEJAVU_HOOK_PHASE_AFTER;
    assert(dejavu_hook_set_arg_bytes(&ctx, 0, payload, sizeof(payload)) == DEJAVU_HOOK_ERROR_PHASE);
    ctx.helper_status = DEJAVU_HOOK_OK;

    // 6. get_result_bytes & set_result_bytes / return_bytes
    ctx.result = &arr_tag;
    assert(dejavu_hook_get_result_bytes(&ctx, full_buf, sizeof(full_buf), &total) ==
           DEJAVU_HOOK_OK);
    assert(total == 8);

    ctx.phase = DEJAVU_HOOK_PHASE_BEFORE;
    assert(dejavu_hook_get_result_bytes(&ctx, full_buf, sizeof(full_buf), &total) ==
           DEJAVU_HOOK_ERROR_PHASE);
    ctx.helper_status = DEJAVU_HOOK_OK;

    assert(dejavu_hook_return_bytes(&ctx, payload, sizeof(payload)) == DEJAVU_HOOK_OK);
    assert(ctx.result_set && ctx.result == &env.created_array_tag);

    // 7. Type checks: null and non-byte[] rejected with ERROR_TYPE
    assert(dejavu_hook_byte_array_length(&ctx, nullptr, &len) == DEJAVU_HOOK_ERROR_TYPE);
    env.byte_array_value = false;
    assert(dejavu_hook_byte_array_length(&ctx, &arr_tag, &len) == DEJAVU_HOOK_ERROR_TYPE);
    env.byte_array_value = true;
    ctx.helper_status = DEJAVU_HOOK_OK;

    // 8. JNI exception paths clear pending exceptions
    env.failure = JNIEnv::Failure::new_array;
    assert(dejavu_hook_new_byte_array(&ctx, payload, sizeof(payload), &created) ==
           DEJAVU_HOOK_ERROR_JNI);
    assert(!env.pending_exception);
    env.failure = JNIEnv::Failure::none;

    std::puts("OK: Hook C ABI byte[] read, write, allocate, arg/result and error contracts");
    return 0;
}
