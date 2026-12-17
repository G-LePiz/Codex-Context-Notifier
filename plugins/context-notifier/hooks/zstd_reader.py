"""Read Zstandard frames without writing transcripts to disk."""
import ctypes as c
import os
from pathlib import Path
import sys

SIZE = 256 * 1024


class Buffer(c.Structure):
    _fields_ = [("data",c.c_void_p),("size",c.c_size_t),("pos",c.c_size_t)]


def blocks(stream):
    try:
        from compression import zstd
    except ImportError:
        yield from native_blocks(stream)
        return
    try:
        with zstd.open(stream,"rb") as reader:
            while data := reader.read(SIZE):
                yield data
    except (zstd.ZstdError,EOFError) as exc:
        raise ValueError("Invalid compressed record") from exc


def native_blocks(stream):
    # Python before 3.14. Load only from the standard Git installation on Windows.
    if sys.platform=="win32":
        root = Path(os.environ.get("ProgramW6432") or os.environ["ProgramFiles"])/"Git"
        path = next((root/d/"bin/libzstd.dll" for d in ("ucrt64","mingw64")
                     if (root/d/"bin/libzstd.dll").is_file()),None)
        if not path:
            raise OSError("No Zstandard decoder")
        lib = c.CDLL(str(path),winmode=0x900)
    else:
        lib = c.CDLL("libzstd.so.1")
    lib.ZSTD_createDStream.restype = c.c_void_p
    for name,args in (("freeDStream",()),("initDStream",()),("DCtx_setParameter",(c.c_int,c.c_int)),
                      ("decompressStream",(c.POINTER(Buffer),c.POINTER(Buffer)))):
        fn = getattr(lib,"ZSTD_"+name)
        fn.argtypes = [c.c_void_p,*args]
        fn.restype = c.c_size_t
    lib.ZSTD_isError.argtypes = [c.c_size_t]
    ctx = lib.ZSTD_createDStream()
    if not ctx:
        raise OSError("Decoder unavailable")
    try:
        # ZSTD_d_windowLogMax limits the decoder window to 64 MiB.
        if lib.ZSTD_isError(lib.ZSTD_initDStream(ctx)) or lib.ZSTD_isError(lib.ZSTD_DCtx_setParameter(ctx,100,26)):
            raise ValueError()
        output = c.create_string_buffer(SIZE)
        remaining = 1
        while data := stream.read(SIZE):
            source = Buffer(c.cast(c.c_char_p(data),c.c_void_p),len(data),0)
            while source.pos<source.size:
                target = Buffer(c.addressof(output),SIZE,0)
                before = source.pos
                remaining = lib.ZSTD_decompressStream(ctx,c.byref(target),c.byref(source))
                if lib.ZSTD_isError(remaining) or (source.pos==before and not target.pos):
                    raise ValueError("Invalid Zstandard frame")
                if target.pos:
                    yield output[:target.pos]
        if remaining:
            raise ValueError("Truncated Zstandard frame")
    finally:
        lib.ZSTD_freeDStream(ctx)
