"""Identidad de la ventana de Oficina Hermes en la barra de tareas de Windows.

Edge en modo app pone su propia identidad
y su icono; aquí se sustituyen por los nuestros para que el acceso fijado y la
ventana abierta sean el mismo botón (y el icono no cambie ni desaparezca).
"""
import ctypes
import subprocess
import time
import uuid
from ctypes import wintypes

IDENTIDAD = "Diego.OficinaHermes"   # la misma que pone instalar.ps1 en los accesos directos
NOMBRE = "Oficina Hermes"


class PropertyKey(ctypes.Structure):
    _fields_ = [("guid", ctypes.c_ubyte * 16), ("pid", wintypes.DWORD)]


class PropVariant(ctypes.Structure):
    _fields_ = [("tipo", ctypes.c_ushort), ("reservado", ctypes.c_ushort * 3),
                ("puntero", ctypes.c_void_p), ("relleno", ctypes.c_void_p)]


HRESULT = ctypes.c_long
CLAVES = (ctypes.c_ubyte * 16).from_buffer_copy(uuid.UUID("9f4c2855-9f79-4b39-a8d0-e1d42de1d5f3").bytes_le)
IID_STORE = (ctypes.c_ubyte * 16).from_buffer_copy(uuid.UUID("886d8eeb-8cf2-4446-8d02-cdba1dbdcf99").bytes_le)
u32 = ctypes.windll.user32
ENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
u32.EnumWindows.argtypes = [ENUMPROC, wintypes.LPARAM]
u32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
u32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
u32.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT, ctypes.c_int, ctypes.c_int, wintypes.UINT]
u32.LoadImageW.restype = wintypes.HANDLE
u32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
u32.SendMessageW.restype = wintypes.LPARAM
iconos = {}


def buscar_ventana(titulo=NOMBRE):
    halladas = []

    def cb(hwnd, _):
        cls, tit = ctypes.create_unicode_buffer(256), ctypes.create_unicode_buffer(256)
        u32.GetClassNameW(hwnd, cls, 256)
        if cls.value == "Chrome_WidgetWin_1":
            u32.GetWindowTextW(hwnd, tit, 256)
            if tit.value == titulo:
                halladas.append(hwnd)
        return True

    u32.EnumWindows(ENUMPROC(cb), 0)
    return halladas


def aplicar(hwnd, icono, ejecutable, script):
    """Pone icono grande y pequeño, y la identidad + orden de relanzar del acceso fijado."""
    for variante, metrica in ((0, 49), (1, 11)):  # ICON_SMALL con SM_CXSMICON, ICON_BIG con SM_CXICON
        tam = u32.GetSystemMetrics(metrica)
        if tam not in iconos:
            iconos[tam] = u32.LoadImageW(None, str(icono), 1, tam, tam, 0x10)
        if iconos[tam]:
            u32.SendMessageW(hwnd, 0x80, variante, iconos[tam])

    ole = ctypes.windll.ole32
    inicializado = ole.CoInitializeEx(None, 2) in (0, 1)
    try:
        store = ctypes.c_void_p()
        obtener = ctypes.windll.shell32.SHGetPropertyStoreForWindow
        obtener.argtypes = [wintypes.HWND, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
        obtener.restype = HRESULT
        if obtener(hwnd, ctypes.byref(IID_STORE), ctypes.byref(store)) < 0:
            raise OSError("Windows no devolvió las propiedades de la ventana.")
        tabla = ctypes.cast(store, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        escribir = ctypes.WINFUNCTYPE(HRESULT, ctypes.c_void_p, ctypes.POINTER(PropertyKey),
                                     ctypes.POINTER(PropVariant))(tabla[6])
        liberar = ctypes.WINFUNCTYPE(wintypes.ULONG, ctypes.c_void_p)(tabla[2])
        try:
            comando = subprocess.list2cmdline([str(ejecutable), str(script)])
            # 2 = orden de relanzar, 3 = icono, 4 = nombre, 5 = identidad (AppUserModelID)
            for pid, valor in ((2, comando), (3, f"{icono},0"), (4, NOMBRE), (5, IDENTIDAD)):
                cadena = ctypes.create_unicode_buffer(valor)
                prop = PropVariant(31, (ctypes.c_ushort * 3)(), ctypes.cast(cadena, ctypes.c_void_p), None)
                if escribir(store, ctypes.byref(PropertyKey(CLAVES, pid)), ctypes.byref(prop)) < 0:
                    raise OSError(f"Windows rechazó la propiedad {pid}.")
        finally:
            liberar(store)
    finally:
        if inicializado:
            ole.CoUninitialize()


def identificar(icono, ejecutable, script, intentos=60):
    """Espera a que salga la ventana de Edge (hasta ~12 s) y la marca como nuestra."""
    for _ in range(intentos):
        ventanas = buscar_ventana()
        if ventanas:
            for h in ventanas:
                aplicar(h, icono, ejecutable, script)
            return True
        time.sleep(0.2)
    return False
