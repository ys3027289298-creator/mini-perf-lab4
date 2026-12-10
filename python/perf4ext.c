/* perf4ext：Base32 的 CPython 扩展入口。
 * 存在意义：ctypes 每次调用约 0.5 us 封送开销，3200 字节 1 us 的预算会被吃掉大半；
 * 扩展函数走 METH_O，开销约 0.1 us，且输出只分配一次、原地写、零拷贝。 */
#define PY_SSIZE_T_CLEAN
#include <Python.h>
#include "perf4.h"

static PyObject *b32encode(PyObject *self, PyObject *arg) {
    (void)self;
    Py_buffer view;
    if (PyObject_GetBuffer(arg, &view, PyBUF_SIMPLE) < 0) return NULL;
    Py_ssize_t m = (view.len + 4) / 5 * 8;
    PyObject *out = PyBytes_FromStringAndSize(NULL, m);
    if (!out) { PyBuffer_Release(&view); return NULL; }
    p4_base32_encode(view.buf, (size_t)view.len, PyBytes_AS_STRING(out), (size_t)m);
    PyBuffer_Release(&view);
    return out;
}

static PyMethodDef methods[] = {
    {"b32encode", b32encode, METH_O,
     "b32encode(data) -> bytes\n\nRFC 4648 Base32（带 '=' 填充），与 base64.b32encode 一致。"},
    {NULL, NULL, 0, NULL}
};

static struct PyModuleDef mod = {PyModuleDef_HEAD_INIT, "perf4ext", NULL, -1, methods};

PyMODINIT_FUNC PyInit_perf4ext(void) { return PyModule_Create(&mod); }
