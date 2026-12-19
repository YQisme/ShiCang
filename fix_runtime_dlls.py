"""Keep bundled OpenSSL DLLs consistent with the Python interpreter used to build."""
import ctypes
import shutil
import ssl
import sys
from pathlib import Path


def fix_openssl(bundle):
    kernel = ctypes.windll.kernel32
    kernel.GetModuleHandleW.argtypes = [ctypes.c_wchar_p]
    kernel.GetModuleHandleW.restype = ctypes.c_void_p
    kernel.GetModuleFileNameW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_ulong]
    kernel.GetModuleFileNameW.restype = ctypes.c_ulong
    for pattern in ("libssl-*.dll", "libcrypto-*.dll"):
        for destination in bundle.glob(pattern):
            module = kernel.GetModuleHandleW(destination.name)
            if not module:
                raise RuntimeError(f"Python SSL module not loaded: {destination.name}")
            buffer = ctypes.create_unicode_buffer(32768)
            length = kernel.GetModuleFileNameW(module, buffer, len(buffer))
            if not length or length == len(buffer):
                raise RuntimeError(f"Cannot resolve SSL runtime: {destination.name}")
            source = Path(buffer.value)
            if source.resolve() != destination.resolve():
                shutil.copy2(source, destination)
            print(f"Bundled {destination.name} from {ssl.OPENSSL_VERSION}")


if __name__ == "__main__":
    fix_openssl(Path(sys.argv[1]))
