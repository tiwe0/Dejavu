/* Freestanding callback compiled against the runtime's actual Hook ABI. */
int after_hook(dejavu_hook_context *context) {
    long long value = 0;
    void *object = 0;
    unsigned char buf[16];
    unsigned long n = 0;
    if (dejavu_hook_get_result_i64(context, &value) != DEJAVU_HOOK_OK)
        return DEJAVU_HOOK_OK;
    if (value >= 0) {
        if (dejavu_hook_get_arg_object(context, 0, &object) == DEJAVU_HOOK_OK && object != 0) {
            (void)dejavu_hook_byte_array_length(context, object, &n);
            (void)dejavu_hook_read_byte_array(context, object, 0, buf, sizeof(buf), &n);
            (void)dejavu_hook_write_byte_array(context, object, 0, buf, n);
            (void)dejavu_hook_emit_bytes(context, "bytes", object);
        }
        (void)dejavu_hook_get_arg_bytes(context, 0, buf, sizeof(buf), &n);
        (void)dejavu_hook_set_arg_bytes(context, 0, buf, n);
        (void)dejavu_hook_get_result_bytes(context, buf, sizeof(buf), &n);
        (void)dejavu_hook_new_byte_array(context, buf, n, &object);
        return dejavu_hook_return_bytes(context, buf, n);
    }
    return DEJAVU_HOOK_OK;
}
