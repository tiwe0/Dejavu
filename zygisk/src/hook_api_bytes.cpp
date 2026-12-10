#include "hook_api_runtime_internal.h"

#include <algorithm>
#include <cstdint>
#include <limits>

using namespace dejavu_hook_internal;

namespace {

int verify_byte_array_and_length(dejavu_hook_context *context, void *array_object,
                                 jsize *length_out) {
    if (array_object == nullptr) {
        return mark_context_error(context, DEJAVU_HOOK_ERROR_TYPE);
    }
    JNIEnv *env = context->env;
    jclass byte_array_class = env->FindClass("[B");
    if (env->ExceptionCheck() || byte_array_class == nullptr) {
        env->ExceptionClear();
        clear_local(env, byte_array_class);
        return mark_context_error(context, DEJAVU_HOOK_ERROR_JNI);
    }
    const jboolean is_bytes =
        env->IsInstanceOf(static_cast<jobject>(array_object), byte_array_class);
    const bool instance_threw = env->ExceptionCheck() == JNI_TRUE;
    if (instance_threw) {
        env->ExceptionClear();
    }
    clear_local(env, byte_array_class);
    if (instance_threw) {
        return mark_context_error(context, DEJAVU_HOOK_ERROR_JNI);
    }
    if (is_bytes != JNI_TRUE) {
        return mark_context_error(context, DEJAVU_HOOK_ERROR_TYPE);
    }
    const jsize length = env->GetArrayLength(static_cast<jbyteArray>(array_object));
    if (env->ExceptionCheck() || length < 0) {
        env->ExceptionClear();
        return mark_context_error(context, DEJAVU_HOOK_ERROR_JNI);
    }
    *length_out = length;
    return DEJAVU_HOOK_OK;
}

int copy_full_byte_array(dejavu_hook_context *context, void *array_object, void *buffer,
                         size_t capacity, size_t *size) {
    if (size == nullptr || (capacity != 0 && buffer == nullptr)) {
        return mark_context_error(context, DEJAVU_HOOK_ERROR_ARGUMENT);
    }
    jsize length = 0;
    const int status = verify_byte_array_and_length(context, array_object, &length);
    if (status != DEJAVU_HOOK_OK) {
        return status;
    }
    const size_t total = static_cast<size_t>(length);
    *size = total;
    if (capacity == 0) {
        return DEJAVU_HOOK_OK;
    }
    if (capacity < total) {
        return mark_context_error(context, DEJAVU_HOOK_ERROR_RANGE);
    }
    if (length > 0) {
        context->env->GetByteArrayRegion(static_cast<jbyteArray>(array_object), 0, length,
                                         static_cast<jbyte *>(buffer));
        if (context->env->ExceptionCheck()) {
            context->env->ExceptionClear();
            return mark_context_error(context, DEJAVU_HOOK_ERROR_JNI);
        }
    }
    return DEJAVU_HOOK_OK;
}

jbyteArray create_byte_array(dejavu_hook_context *context, const void *data, size_t size) {
    if (size != 0 && data == nullptr) {
        mark_context_error(context, DEJAVU_HOOK_ERROR_ARGUMENT);
        return nullptr;
    }
    if (size > static_cast<size_t>(std::numeric_limits<jsize>::max())) {
        mark_context_error(context, DEJAVU_HOOK_ERROR_RANGE);
        return nullptr;
    }
    JNIEnv *env = context->env;
    const jsize length = static_cast<jsize>(size);
    jbyteArray array = env->NewByteArray(length);
    if (env->ExceptionCheck() || array == nullptr) {
        env->ExceptionClear();
        clear_local(env, array);
        mark_context_error(context, DEJAVU_HOOK_ERROR_JNI);
        return nullptr;
    }
    if (length > 0) {
        env->SetByteArrayRegion(array, 0, length, static_cast<const jbyte *>(data));
        if (env->ExceptionCheck()) {
            env->ExceptionClear();
            clear_local(env, array);
            mark_context_error(context, DEJAVU_HOOK_ERROR_JNI);
            return nullptr;
        }
    }
    return array;
}

} // namespace

extern "C" int dejavu_hook_byte_array_length(dejavu_hook_context *context, void *array_object,
                                             size_t *length) {
    if (check_context(context) != DEJAVU_HOOK_OK || length == nullptr) {
        return mark_context_error(context, DEJAVU_HOOK_ERROR_ARGUMENT);
    }
    jsize array_length = 0;
    const int status = verify_byte_array_and_length(context, array_object, &array_length);
    if (status != DEJAVU_HOOK_OK) {
        return status;
    }
    *length = static_cast<size_t>(array_length);
    return DEJAVU_HOOK_OK;
}

extern "C" int dejavu_hook_read_byte_array(dejavu_hook_context *context, void *array_object,
                                           size_t offset, void *buffer, size_t capacity,
                                           size_t *copied) {
    if (check_context(context) != DEJAVU_HOOK_OK || copied == nullptr ||
        (capacity != 0 && buffer == nullptr)) {
        return mark_context_error(context, DEJAVU_HOOK_ERROR_ARGUMENT);
    }
    *copied = 0;
    jsize array_length = 0;
    const int status = verify_byte_array_and_length(context, array_object, &array_length);
    if (status != DEJAVU_HOOK_OK) {
        return status;
    }
    const size_t total = static_cast<size_t>(array_length);
    if (offset > total) {
        return mark_context_error(context, DEJAVU_HOOK_ERROR_RANGE);
    }
    const size_t to_copy = std::min(total - offset, capacity);
    if (to_copy > 0) {
        context->env->GetByteArrayRegion(static_cast<jbyteArray>(array_object),
                                         static_cast<jsize>(offset), static_cast<jsize>(to_copy),
                                         static_cast<jbyte *>(buffer));
        if (context->env->ExceptionCheck()) {
            context->env->ExceptionClear();
            return mark_context_error(context, DEJAVU_HOOK_ERROR_JNI);
        }
    }
    *copied = to_copy;
    return DEJAVU_HOOK_OK;
}

extern "C" int dejavu_hook_write_byte_array(dejavu_hook_context *context, void *array_object,
                                            size_t offset, const void *data, size_t size) {
    if (check_context(context) != DEJAVU_HOOK_OK || (size != 0 && data == nullptr)) {
        return mark_context_error(context, DEJAVU_HOOK_ERROR_ARGUMENT);
    }
    jsize array_length = 0;
    const int status = verify_byte_array_and_length(context, array_object, &array_length);
    if (status != DEJAVU_HOOK_OK) {
        return status;
    }
    const size_t total = static_cast<size_t>(array_length);
    if (offset > total || size > total - offset) {
        return mark_context_error(context, DEJAVU_HOOK_ERROR_RANGE);
    }
    if (size > 0) {
        context->env->SetByteArrayRegion(static_cast<jbyteArray>(array_object),
                                         static_cast<jsize>(offset), static_cast<jsize>(size),
                                         static_cast<const jbyte *>(data));
        if (context->env->ExceptionCheck()) {
            context->env->ExceptionClear();
            return mark_context_error(context, DEJAVU_HOOK_ERROR_JNI);
        }
    }
    return DEJAVU_HOOK_OK;
}

extern "C" int dejavu_hook_new_byte_array(dejavu_hook_context *context, const void *data,
                                          size_t size, void **value) {
    if (check_context(context) != DEJAVU_HOOK_OK || value == nullptr) {
        return mark_context_error(context, DEJAVU_HOOK_ERROR_ARGUMENT);
    }
    jbyteArray result = create_byte_array(context, data, size);
    if (result == nullptr) {
        return context->helper_status;
    }
    *value = result;
    return DEJAVU_HOOK_OK;
}

extern "C" int dejavu_hook_get_arg_bytes(dejavu_hook_context *context, unsigned int index,
                                         void *buffer, size_t capacity, size_t *size) {
    char kind = '\0';
    jobject value = nullptr;
    const int status = check_argument(context, index, &kind, &value);
    if (status != DEJAVU_HOOK_OK) {
        return status;
    }
    if (kind != 'L') {
        clear_local(context->env, value);
        return mark_context_error(context, DEJAVU_HOOK_ERROR_TYPE);
    }
    const int copy_status = copy_full_byte_array(context, value, buffer, capacity, size);
    clear_local(context->env, value);
    return copy_status;
}

extern "C" int dejavu_hook_set_arg_bytes(dejavu_hook_context *context, unsigned int index,
                                         const void *data, size_t size) {
    if (check_context(context) != DEJAVU_HOOK_OK || context->phase != DEJAVU_HOOK_PHASE_BEFORE ||
        index >= context->signature->parameters.size() || context->arguments == nullptr) {
        return mark_context_error(context,
                                  context != nullptr && context->phase != DEJAVU_HOOK_PHASE_BEFORE
                                      ? DEJAVU_HOOK_ERROR_PHASE
                                      : DEJAVU_HOOK_ERROR_ARGUMENT);
    }
    if (context->signature->parameters[index] != 'L') {
        return mark_context_error(context, DEJAVU_HOOK_ERROR_TYPE);
    }
    jbyteArray value = create_byte_array(context, data, size);
    if (value == nullptr) {
        return context->helper_status;
    }
    context->env->SetObjectArrayElement(
        context->arguments, static_cast<jsize>(context->argument_offset + index), value);
    clear_local(context->env, value);
    if (context->env->ExceptionCheck()) {
        context->env->ExceptionClear();
        return mark_context_error(context, DEJAVU_HOOK_ERROR_JNI);
    }
    return DEJAVU_HOOK_OK;
}

extern "C" int dejavu_hook_get_result_bytes(dejavu_hook_context *context, void *buffer,
                                            size_t capacity, size_t *size) {
    if (check_context(context) != DEJAVU_HOOK_OK) {
        return DEJAVU_HOOK_ERROR_ARGUMENT;
    }
    if (context->phase != DEJAVU_HOOK_PHASE_AFTER) {
        return mark_context_error(context, DEJAVU_HOOK_ERROR_PHASE);
    }
    if (context->signature->result != 'L') {
        return mark_context_error(context, DEJAVU_HOOK_ERROR_TYPE);
    }
    return copy_full_byte_array(context, context->result, buffer, capacity, size);
}

extern "C" int dejavu_hook_set_result_bytes(dejavu_hook_context *context, const void *data,
                                            size_t size) {
    if (check_context(context) != DEJAVU_HOOK_OK) {
        return DEJAVU_HOOK_ERROR_ARGUMENT;
    }
    if (context->signature->result != 'L') {
        return mark_context_error(context, DEJAVU_HOOK_ERROR_TYPE);
    }
    jbyteArray value = create_byte_array(context, data, size);
    return value == nullptr ? context->helper_status : replace_result(context, value);
}
