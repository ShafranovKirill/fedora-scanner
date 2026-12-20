#!/usr/bin/python3 -I
"""Enumerate the A921 driver without opening the scanner or capturing prints."""
import argparse
import ctypes as c
import sys
from pathlib import Path

LIB = Path("/usr/lib64/fedora-scanner/libfprint-2.so.2")


class Array(c.Structure):
    _fields_ = [("pdata", c.POINTER(c.c_void_p)), ("len", c.c_uint)]


def bind(lib, name, result, *args):
    func = getattr(lib, name)
    func.argtypes = args
    func.restype = result
    return func


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--self-test", action="store_true", help="build-time symbol test only")
    args = parser.parse_args()
    lib = c.CDLL(LIB.name if args.self_test else str(LIB))
    create = bind(lib, "fp_context_new", c.c_void_p)
    devices = bind(lib, "fp_context_get_devices", c.POINTER(Array), c.c_void_p)
    driver = bind(lib, "fp_device_get_driver", c.c_char_p, c.c_void_p)
    stages = bind(lib, "fp_device_get_nr_enroll_stages", c.c_int, c.c_void_p)
    release = bind(lib, "g_object_unref", None, c.c_void_p)
    if args.self_test:
        return 0
    ctx = create()
    if not ctx:
        raise RuntimeError("Cannot initialize libfprint")
    try:
        found = devices(ctx).contents
        for i in range(found.len):
            if driver(found.pdata[i]) == b"fpc_a921":
                count = stages(found.pdata[i])
                if count != 20:
                    raise RuntimeError(f"Expected 20 enrollment stages, found {count}.")
                print(f"FPC A921 detected by fpc_a921. {count} stages. No fingerprint captured.")
                return 0
        print("FPC A921 not detected. Check lsusb -d 10a5:a921 and USB permissions.", file=sys.stderr)
        return 1
    finally:
        release(ctx)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, AttributeError, RuntimeError) as error:
        sys.exit(str(error))
