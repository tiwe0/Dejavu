#pragma once
#include <algorithm>
#include <cstddef>
#include <cstring>
#include <string>
using jboolean = unsigned char;
using jbyte = signed char;
using jchar = unsigned short;
using jshort = short;
using jint = int;
using jsize = int;
using jlong = long long;
using jfloat = float;
using jdouble = double;
using jobject = void *;
using jclass = void *;
using jstring = void *;
using jarray = void *;
using jbyteArray = void *;
using jobjectArray = void *;
using jmethodID = void *;
union jvalue {
    jboolean z;
    jbyte b;
    jchar c;
    jshort s;
    jint i;
    jlong j;
    jfloat f;
    jdouble d;
    jobject l;
};
constexpr jboolean JNI_TRUE = 1;
constexpr jboolean JNI_FALSE = 0;
struct JavaVM {};
struct JNIEnv {
    enum class Failure {
        none,
        find_class,
        string_length,
        string_region,
        array_length,
        array_region,
        new_array,
        set_element,
    };
    std::u16string text;
    std::string modified;
    std::string bytes;
    std::string created_bytes;
    jobject arg_elements[8] = {};
    jobject last_set_element = nullptr;
    size_t regions = 0;
    size_t largest_region = 0;
    size_t local_refs_deleted = 0;
    bool string_value = true;
    bool byte_array_value = true;
    Failure failure = Failure::none;
    size_t fail_region = 1;
    bool pending_exception = false;
    size_t cleared_exceptions = 0;
    int string_class_tag = 1;
    int byte_array_class_tag = 2;
    int created_array_tag = 3;
    jclass FindClass(const char *name) {
        if (failure == Failure::find_class) {
            pending_exception = true;
            return nullptr;
        }
        if (name != nullptr && std::strcmp(name, "[B") == 0) {
            return &byte_array_class_tag;
        }
        return &string_class_tag;
    }
    jboolean IsInstanceOf(jobject, jclass cls) {
        if (cls == &byte_array_class_tag) {
            return byte_array_value ? JNI_TRUE : JNI_FALSE;
        }
        return string_value ? JNI_TRUE : JNI_FALSE;
    }
    void DeleteLocalRef(jobject ref) {
        if (ref != nullptr) {
            ++local_refs_deleted;
        }
    }
    void ExceptionClear() {
        pending_exception = false;
        ++cleared_exceptions;
    }
    jboolean ExceptionCheck() {
        return pending_exception ? JNI_TRUE : JNI_FALSE;
    }
    jsize GetStringLength(jstring) {
        if (failure == Failure::string_length) {
            pending_exception = true;
            return 0;
        }
        return static_cast<jsize>(text.size());
    }
    void GetStringRegion(jstring, jsize start, jsize count, jchar *out) {
        ++regions;
        if (failure == Failure::string_region && regions == fail_region) {
            pending_exception = true;
            return;
        }
        largest_region = std::max(largest_region, static_cast<size_t>(count));
        std::memcpy(out, text.data() + start, static_cast<size_t>(count) * sizeof(jchar));
    }
    const char *GetStringUTFChars(jstring, void *) {
        return modified.c_str();
    }
    jsize GetStringUTFLength(jstring) {
        return static_cast<jsize>(modified.size());
    }
    void ReleaseStringUTFChars(jstring, const char *) {
    }
    jsize GetArrayLength(jarray) {
        if (failure == Failure::array_length) {
            pending_exception = true;
            return 0;
        }
        return static_cast<jsize>(bytes.size());
    }
    void GetByteArrayRegion(jbyteArray, jsize start, jsize len, jbyte *buf) {
        ++regions;
        if (failure == Failure::array_region && regions == fail_region) {
            pending_exception = true;
            return;
        }
        largest_region = std::max(largest_region, static_cast<size_t>(len));
        std::memcpy(buf, bytes.data() + start, static_cast<size_t>(len));
    }
    void SetByteArrayRegion(jbyteArray arr, jsize start, jsize len, const jbyte *buf) {
        ++regions;
        if (failure == Failure::array_region && regions == fail_region) {
            pending_exception = true;
            return;
        }
        std::string &target = (arr == &created_array_tag) ? created_bytes : bytes;
        std::memcpy(target.data() + start, buf, static_cast<size_t>(len));
    }
    jbyteArray NewByteArray(jsize len) {
        if (failure == Failure::new_array) {
            pending_exception = true;
            return nullptr;
        }
        created_bytes.assign(static_cast<size_t>(len), '\0');
        return &created_array_tag;
    }
    jobject GetObjectArrayElement(jobjectArray, jsize index) {
        return arg_elements[index];
    }
    void SetObjectArrayElement(jobjectArray, jsize index, jobject val) {
        if (failure == Failure::set_element) {
            pending_exception = true;
            return;
        }
        arg_elements[index] = val;
        last_set_element = val;
    }
};
