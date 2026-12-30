"""Oficina Hermes: servidor local de la sala 3D de agentes.

Sirve la carpeta web/, guarda la distribución de la sala en datos/sala.json
y lee el tablero Kanban de Hermes SOLO EN LECTURA (list, assignees).
No crea tareas, no arranca agentes y no toca el gateway.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

RAIZ = Path(__file__).resolve().parent
WEB = RAIZ / "web"
DATOS = RAIZ / "datos"
SALA = DATOS / "sala.json"
ICONO = RAIZ / "icono_v2.ico"
PUERTO = 8780
ORIGEN = f"http://127.0.0.1:{PUERTO}"
HERMES = shutil.which("hermes") or "hermes"
PERFILES_DIR = Path(os.environ.get("LOCALAPPDATA", "")) / "hermes" / "profiles"
EDGE = Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe")

NOMBRE_OK = re.compile(r"^[a-z0-9_-]{1,32}$")
TIPOS = {"silla", "mesa", "planta", "lampara", "estanteria", "pantalla"}
TIPOS_MIME = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
              ".css": "text/css; charset=utf-8", ".json": "application/json; charset=utf-8",
              ".png": "image/png", ".ico": "image/x-icon", ".svg": "image/svg+xml"}

SALA_INICIAL = {
    "version": 1,
    "nombre": "Oficina",
    "objetos": [
        {"id": "mesa1", "tipo": "mesa", "x": 0, "z": 0, "rot": 0},
        {"id": "s_aria", "tipo": "silla", "x": 0, "z": -1.9, "rot": 0, "perfil": "aria", "jefe": True},
        {"id": "s_auditor", "tipo": "silla", "x": 1.9, "z": 0, "rot": 270, "perfil": "auditor"},
        {"id": "s_redactor", "tipo": "silla", "x": 0, "z": 1.9, "rot": 180, "perfil": "redactor"},
        {"id": "s_seguimiento", "tipo": "silla", "x": -1.9, "z": 0, "rot": 90, "perfil": "seguimiento"},
        {"id": "lamp1", "tipo": "lampara", "x": 0, "z": 0, "rot": 0},
        {"id": "pant1", "tipo": "pantalla", "x": 0, "z": -6.5, "rot": 0},
        {"id": "pl1", "tipo": "planta", "x": -4, "z": -4, "rot": 0},
        {"id": "pl2", "tipo": "planta", "x": 4, "z": 3.8, "rot": 0},
        {"id": "est1", "tipo": "estanteria", "x": -4.4, "z": 1.5, "rot": 90},
    ],
}


# ---------- Hermes (solo lectura) ----------
_cache = {"t": 0.0, "datos": None}
_cerrojo = threading.Lock()


def hermes(*args, timeout=30):
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    r = subprocess.run([HERMES, "kanban", *args], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=timeout, env=env,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if r.returncode != 0:
        raise RuntimeError(r.stderr.strip()[:300] or "hermes falló")
    return r.stdout


def perfiles():
    """Nombres de la columna NAME de `hermes kanban assignees`."""
    nombres = []
    for linea in hermes("assignees").splitlines()[1:]:
        partes = linea.split()
        if partes and NOMBRE_OK.match(partes[0]):
            nombres.append(partes[0])
    return nombres


def rol_de(perfil):
    """Título y primera línea de 'Tu trabajo' del SOUL.md (no se lee nada más del perfil)."""
    soul = PERFILES_DIR / perfil / "SOUL.md"
    try:
        lineas = soul.read_text(encoding="utf-8").splitlines()
    except OSError:
        return {"titulo": perfil, "rol": ""}
    titulo = next((l[2:].strip() for l in lineas if l.startswith("# ")), perfil)
    rol = ""
    for i, l in enumerate(lineas):
        if l.strip().lower().startswith("## tu trabajo"):
            rol = next((x.strip("- ").strip() for x in lineas[i + 1:] if x.strip()), "")
            break
    return {"titulo": titulo, "rol": rol[:160]}


def estado():
    with _cerrojo:
        if _cache["datos"] and time.time() - _cache["t"] < 10:
            return _cache["datos"]
        agentes = {}
        # Una sola llamada para todo el tablero (una por perfil tardaba más de 20 s).
        todas = json.loads(hermes("list", "--json"))
        for p in perfiles():
            tareas = [t for t in todas if t.get("assignee") == p]
            cuenta = {}
            for t in tareas:
                cuenta[t.get("status", "?")] = cuenta.get(t.get("status", "?"), 0) + 1
            recientes = sorted(tareas, key=lambda t: t.get("completed_at") or t.get("started_at")
                               or t.get("created_at") or 0, reverse=True)[:5]
            agentes[p] = {
                **rol_de(p),
                "cuenta": cuenta,
                "recientes": [{"id": t["id"], "titulo": t.get("title", ""), "estado": t.get("status"),
                               "fecha": t.get("completed_at") or t.get("created_at")} for t in recientes],
            }
        datos = {"agentes": agentes, "hora": int(time.time())}
        _cache.update(t=time.time(), datos=datos)
        return datos


# ---------- Sala ----------
def leer_sala():
    try:
        return json.loads(SALA.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return SALA_INICIAL


def validar_sala(sala):
    if not isinstance(sala, dict) or not isinstance(sala.get("objetos"), list):
        raise ValueError("formato de sala no válido")
    if len(sala["objetos"]) > 200:
        raise ValueError("demasiados objetos")
    limpios = []
    for o in sala["objetos"]:
        if o.get("tipo") not in TIPOS:
            raise ValueError(f"tipo desconocido: {o.get('tipo')}")
        limpio = {"id": str(o.get("id", ""))[:40], "tipo": o["tipo"],
                  "x": max(-6.5, min(6.5, float(o.get("x", 0)))),
                  "z": max(-6.5, min(6.5, float(o.get("z", 0)))),
                  "rot": float(o.get("rot", 0)) % 360}
        if o["tipo"] == "silla":
            perfil = o.get("perfil") or None
            if perfil is not None and not NOMBRE_OK.match(str(perfil)):
                raise ValueError("nombre de perfil no válido")
            limpio["perfil"] = perfil
            limpio["jefe"] = bool(o.get("jefe"))
        limpios.append(limpio)
    return {"version": 1, "nombre": str(sala.get("nombre", "Oficina"))[:40], "objetos": limpios}


def guardar_sala(sala):
    DATOS.mkdir(exist_ok=True)
    if SALA.exists():
        shutil.copy(SALA, DATOS / "sala.anterior.json")
    tmp = SALA.with_suffix(".tmp")
    tmp.write_text(json.dumps(sala, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(SALA)


# ---------- HTTP ----------
class Manejador(BaseHTTPRequestHandler):
    ultimo_aviso = time.time()

    def log_message(self, *a):
        pass

    def responder(self, codigo, cuerpo, tipo="application/json; charset=utf-8"):
        datos = cuerpo if isinstance(cuerpo, bytes) else json.dumps(cuerpo, ensure_ascii=False).encode("utf-8")
        self.send_response(codigo)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(datos)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(datos)

    def do_GET(self):
        ruta = self.path.split("?", 1)[0]
        try:
            if ruta == "/api/ping":
                Manejador.ultimo_aviso = time.time()
                return self.responder(200, {"ok": True, "app": "oficina-hermes"})
            if ruta == "/api/sala":
                return self.responder(200, leer_sala())
            if ruta == "/api/estado":
                return self.responder(200, estado())
        except Exception as e:  # el error se enseña en la app, no rompe el servidor
            return self.responder(500, {"error": str(e)})
        archivo = (WEB / (ruta.lstrip("/") or "index.html")).resolve()
        if WEB.resolve() not in archivo.parents or not archivo.is_file():
            return self.responder(404, {"error": "no encontrado"})
        self.responder(200, archivo.read_bytes(), TIPOS_MIME.get(archivo.suffix, "application/octet-stream"))

    def do_POST(self):
        # Solo la propia app puede guardar (evita que otra web abierta escriba aquí).
        if self.headers.get("Origin") != ORIGEN or self.path != "/api/sala":
            return self.responder(403, {"error": "no permitido"})
        largo = int(self.headers.get("Content-Length") or 0)
        if largo > 200_000:
            return self.responder(413, {"error": "demasiado grande"})
        try:
            sala = validar_sala(json.loads(self.rfile.read(largo)))
            guardar_sala(sala)
            return self.responder(200, {"ok": True})
        except (ValueError, TypeError) as e:
            return self.responder(400, {"error": str(e)})


def suppress_errores(funcion):
    try:
        funcion()
    except Exception:
        pass


def ya_abierta():
    try:
        with urllib.request.urlopen(f"{ORIGEN}/api/ping", timeout=1) as r:
            return json.load(r).get("app") == "oficina-hermes"
    except Exception:
        return False


def abrir_ventana():
    if not EDGE.exists():
        import webbrowser
        webbrowser.open(ORIGEN)
        return
    subprocess.Popen([str(EDGE), f"--app={ORIGEN}", f"--user-data-dir={DATOS / 'edge-perfil'}",
                      "--no-first-run", "--window-size=1440,900"])
    threading.Thread(target=marcar_ventana, daemon=True).start()


def marcar_ventana():
    """Icono propio y misma identidad que el acceso fijado en la barra de tareas."""
    try:
        import icono_windows
        pythonw = Path(sys.executable).with_name("pythonw.exe")
        ok = icono_windows.identificar(ICONO, pythonw if pythonw.exists() else sys.executable, RAIZ / "servidor.pyw")
        registrar("ventana marcada" if ok else "no encontré la ventana de Edge para ponerle el icono")
    except Exception as e:  # sin icono la app sigue funcionando
        registrar(f"error al poner el icono: {e}")


def registrar(texto):
    DATOS.mkdir(exist_ok=True)
    with open(DATOS / "oficina.log", "a", encoding="utf-8") as f:
        f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + texto + "\n")


def main():
    if ya_abierta():
        abrir_ventana()
        return
    servidor = ThreadingHTTPServer(("127.0.0.1", PUERTO), Manejador)
    threading.Thread(target=lambda: suppress_errores(estado), daemon=True).start()  # precarga
    if "--sin-ventana" not in sys.argv:
        threading.Timer(0.5, abrir_ventana).start()
        threading.Thread(target=apagar_si_se_cierra, args=(servidor,), daemon=True).start()
    servidor.serve_forever()


def apagar_si_se_cierra(servidor):
    """La web pide /api/ping cada 15 s; si en 90 s no llega nada, la ventana está cerrada."""
    time.sleep(90)
    while time.time() - Manejador.ultimo_aviso < 90:
        time.sleep(15)
    servidor.shutdown()


if __name__ == "__main__":
    main()
