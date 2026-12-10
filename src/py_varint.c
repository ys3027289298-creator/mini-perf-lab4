/*
 * pvarint —— 批量变长编码的 CPython 扩展（验收热路径）。
 *
 * 背景：ctypes 批量接口要求输入是连续 uint64 缓冲；若上层只有
 * Python list[int]，先 array('Q', list) 转换在 1e6 规模就要上百毫秒，
 * 会吃掉 20ms/1e6、200ms/1e7 的预算。本扩展在一次 C 遍历里完成
 * PyLong -> uint64/int64 转换与 LEB128 发射，线格式直接复用
 * perf4.h 里的 p4_varint_emit_one / p4_zigzag_enc64，与 libperf4
 * 的批量解码、单值编解码完全同构。
 *
 * 构建由 Makefile 完成（python3-config 提供头文件与扩展后缀）；
 * 找不到 Python 开发头文件时 Makefile 会跳过本扩展，python/varint.py
 * 自动回退到 ctypes + array 缓冲路径，功能与正确性不变。
 */
#define PY_SSIZE_T_CLEAN
#include <Python.h>
#include "perf4.h"

#include <stdlib.h>

/* 保证 out 指向的缓冲在 k 之后至少还能写 10 字节；必要时扩容。 */
static int ensure_room(uint8_t **out, size_t *cap, size_t k) {
    if (k + 10 <= *cap) return 0;
    size_t nc = *cap ? *cap * 2 : 1024;
    while (k + 10 > nc) nc *= 2;
    uint8_t *no = (uint8_t *)PyMem_Realloc(*out, nc);
    if (no == NULL) return -1;
    *out = no;
    *cap = nc;
    return 0;
}

/* 转换一个 Python 整数并发射到 out+k；返回写入字节数；
 * 转换失败返回 (size_t)-1 且已设置 Python 异常。 */
static size_t emit_py_long(PyObject *o, int signed_flag,
                            uint8_t *out, size_t k) {
    if (signed_flag) {
        long long s = PyLong_AsLongLong(o);
        if (s == -1 && PyErr_Occurred()) return (size_t)-1;
        return p4_varint_emit_one(p4_zigzag_enc64((int64_t)s), out + k);
    }
    unsigned long long u = PyLong_AsUnsignedLongLong(o);
    if (u == (unsigned long long)-1 && PyErr_Occurred()) return (size_t)-1;
    return p4_varint_emit_one((uint64_t)u, out + k);
}

static PyObject *
pvarint_encode_ints(PyObject *self, PyObject *args, PyObject *kw) {
    static char *kwlist[] = {"values", "signed", NULL};
    PyObject *seq;
    int signed_flag = 0;
    (void)self;
    if (!PyArg_ParseTupleAndKeywords(args, kw, "O|p", kwlist,
                                    &seq, &signed_flag))
        return NULL;

    Py_ssize_t sized = PyObject_Size(seq);
    uint8_t *out;
    size_t cap;
    if (sized >= 0) {
        size_t n = (size_t)sized;
        if (n > (size_t)-1 / 10) {
            PyErr_SetString(PyExc_OverflowError, "整数个数过多");
            return NULL;
        }
        cap = n * 10;
        out = (uint8_t *)PyMem_Malloc(cap ? cap : 1);
        if (!out) return PyErr_NoMemory();
    } else {
        /* 生成器等无长度对象：清掉 TypeError，走迭代 + 动态缓冲。 */
        PyErr_Clear();
        cap = 1024;
        out = (uint8_t *)PyMem_Malloc(cap);
        if (!out) return PyErr_NoMemory();
    }

    size_t k = 0;
    int failed = 0;

    if (PyList_CheckExact(seq)) {
        Py_ssize_t len = PyList_GET_SIZE(seq);
        for (Py_ssize_t i = 0; i < len; i++) {
            if (ensure_room(&out, &cap, k) < 0) { failed = 1; break; }
            size_t w = emit_py_long(PyList_GET_ITEM(seq, i),
                                    signed_flag, out, k);
            if (w == (size_t)-1) { failed = 1; break; }
            k += w;
        }
    } else if (PyTuple_CheckExact(seq)) {
        Py_ssize_t len = PyTuple_GET_SIZE(seq);
        for (Py_ssize_t i = 0; i < len; i++) {
            if (ensure_room(&out, &cap, k) < 0) { failed = 1; break; }
            size_t w = emit_py_long(PyTuple_GET_ITEM(seq, i),
                                    signed_flag, out, k);
            if (w == (size_t)-1) { failed = 1; break; }
            k += w;
        }
    } else {
        PyObject *it = PyObject_GetIter(seq);
        if (it == NULL) { PyMem_Free(out); return NULL; }
        PyObject *o;
        while (!failed && (o = PyIter_Next(it)) != NULL) {
            if (ensure_room(&out, &cap, k) < 0) {
                Py_DECREF(o);
                failed = 1;
                break;
            }
            size_t w = emit_py_long(o, signed_flag, out, k);
            Py_DECREF(o);
            if (w == (size_t)-1) { failed = 1; break; }
            k += w;
        }
        Py_DECREF(it);
        if (!failed && PyErr_Occurred()) failed = 1;
    }

    if (failed) {
        PyMem_Free(out);
        if (!PyErr_Occurred()) PyErr_NoMemory();
        return NULL;
    }

    PyObject *res = PyBytes_FromStringAndSize((const char *)out, (Py_ssize_t)k);
    PyMem_Free(out);
    return res;
}

/* 把字节流解码成 Python list[int]（供交叉校验/便利使用；
 * 大批量读取走 python/varint.py 的 ctypes + array 路径，不逐值建对象）。 */
static PyObject *
pvarint_decode_list(PyObject *self, PyObject *args, PyObject *kw) {
    static char *kwlist[] = {"data", "signed", NULL};
    PyObject *data;
    int signed_flag = 0;
    (void)self;
    if (!PyArg_ParseTupleAndKeywords(args, kw, "O|p", kwlist,
                                    &data, &signed_flag))
        return NULL;

    Py_buffer view;
    if (PyObject_GetBuffer(data, &view, PyBUF_SIMPLE) != 0) return NULL;
    const uint8_t *p = (const uint8_t *)view.buf;
    size_t nb = (size_t)view.len;
    size_t terms = p4_varint_count_terms(p, nb);

    PyObject *list = PyList_New(0);
    if (list == NULL) { PyBuffer_Release(&view); return NULL; }

    int ok = 1;
    if (signed_flag) {
        int64_t *vals = (int64_t *)malloc(terms ? terms * sizeof(int64_t) : 1);
        if (vals == NULL) {
            Py_DECREF(list); PyBuffer_Release(&view);
            return PyErr_NoMemory();
        }
        size_t rc = p4_zigzag_decode_batch(p, nb, vals, terms);
        if (rc == (size_t)-1) {
            free(vals); Py_DECREF(list); PyBuffer_Release(&view);
            PyErr_SetString(PyExc_ValueError, "损坏的 zigzag/varint 流");
            return NULL;
        }
        for (size_t i = 0; i < rc; i++) {
            PyObject *o = PyLong_FromLongLong(vals[i]);
            if (o == NULL || PyList_Append(list, o) < 0) {
                Py_XDECREF(o); ok = 0; break;
            }
            Py_DECREF(o);
        }
        free(vals);
    } else {
        uint64_t *vals = (uint64_t *)malloc(terms ? terms * sizeof(uint64_t) : 1);
        if (vals == NULL) {
            Py_DECREF(list); PyBuffer_Release(&view);
            return PyErr_NoMemory();
        }
        size_t rc = p4_varint_decode_batch(p, nb, vals, terms);
        if (rc == (size_t)-1) {
            free(vals); Py_DECREF(list); PyBuffer_Release(&view);
            PyErr_SetString(PyExc_ValueError, "损坏的 varint 流");
            return NULL;
        }
        for (size_t i = 0; i < rc; i++) {
            PyObject *o = PyLong_FromUnsignedLongLong(vals[i]);
            if (o == NULL || PyList_Append(list, o) < 0) {
                Py_XDECREF(o); ok = 0; break;
            }
            Py_DECREF(o);
        }
        free(vals);
    }

    PyBuffer_Release(&view);
    if (!ok) { Py_DECREF(list); return NULL; }
    return list;
}

static PyMethodDef pvarint_methods[] = {
    {"encode_ints", (PyCFunction)pvarint_encode_ints,
     METH_VARARGS | METH_KEYWORDS,
     "encode_ints(values, signed=False) -> bytes\n"
     "一次 C 遍历把 list/tuple/可迭代整数编成 LEB128 字节流。"},
    {"decode_list", (PyCFunction)pvarint_decode_list,
     METH_VARARGS | METH_KEYWORDS,
     "decode_list(data, signed=False) -> list[int]\n"
     "把 LEB128（或 zigzag）字节流解码为 Python 整数列表。"},
    {NULL, NULL, 0, NULL}
};

static struct PyModuleDef pvarint_module = {
    PyModuleDef_HEAD_INIT,
    "pvarint",
    "流水表批量变长整数编码扩展（LEB128 / zigzag）",
    -1,
    pvarint_methods,
    NULL,   /* m_slots */
    NULL,   /* m_traverse */
    NULL,   /* m_clear */
    NULL    /* m_free */
};

PyMODINIT_FUNC PyInit_pvarint(void) {
    return PyModule_Create(&pvarint_module);
}
