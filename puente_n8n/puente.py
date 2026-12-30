"""Puente local entre n8n y el orquestador de la oficina (orquestador).

- Solo escucha en 127.0.0.1 y solo atiende peticiones de 127.0.0.1 con Host 127.0.0.1/localhost.
- Exige la cabecera X-Puente-Token con el token de secretos\\puente_token.txt
  (se crea solo la primera vez; está fuera de git).
- No ejecuta comandos que lleguen por la red: solo una lista cerrada de acciones. Cada acción
  construye una orden JSON aquí dentro, la deja en orquestador\\ordenes\\<id>.json, la valida con
  `orquestador.py --validar` y lanza `orquestador.py ordenes\\<id>.json` en segundo plano.
  Nunca llama al orquestador sin archivo (eso procesaría también órdenes ajenas).
- n8n no espera con la petición abierta: /lanzar responde en segundos con el id y luego n8n
  pregunta /estado cada minuto.

Rutas:
  GET  /salud               estado del puente (token obligatorio)
  GET  /acciones            lista de acciones permitidas
  POST /lanzar              cuerpo {"accion": "prueba"}
  GET  /estado?id=<id>      cómo va una orden lanzada por el puente

Uso: python -I -X utf8 puente.py
"""
import ctypes
import hmac
import json
import os
import re
import secrets
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

HOST = "127.0.0.1"
PUERTO = int(os.environ.get("PUENTE_PUERTO", "8796"))

AQUI = Path(__file__).resolve().parent
TOKEN_ARCHIVO = AQUI.parent / "secretos" / "puente_token.txt"
LANZADAS = AQUI / "lanzadas.json"
LOGS = AQUI / "logs"
LOG_PUENTE = AQUI / "puente.log"

ORQ = AQUI.parent / "orquestador"
ORQ_PY = ORQ / "orquestador.py"
ORDENES = ORQ / "ordenes"
REGISTRO = ORQ / "registro.jsonl"
CERROJO = ORQ / "orquestador.lock"
CERROJO_CADUCA_S = 8 * 3600
PROGRAMADAS = ORQ / "programadas"
OFICINA = Path(os.environ.get("OFICINA_DIR") or AQUI.parent / "trabajo").resolve()

CARPETAS_FINALES = {          # carpeta de ordenes\ -> resultado
    "procesadas": "aprobada",
    "esperando_diego": "pendiente_diego",
    "paradas": "parada",
    "rechazadas": "rechazada",
    "sin_aprobar": "sin_aprobar",
}
ID_OK = re.compile(r"^[a-z0-9][a-z0-9_-]{2,59}$")
MAX_CUERPO = 4096
cerrojo_hilos = threading.Lock()


# ---------- utilidades ----------
def log(texto):
    with open(LOG_PUENTE, "a", encoding="utf-8") as f:
        f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {texto}\n")


def leer_token():
    TOKEN_ARCHIVO.parent.mkdir(parents=True, exist_ok=True)
    if not TOKEN_ARCHIVO.is_file() or not TOKEN_ARCHIVO.read_text(encoding="utf-8").strip():
        TOKEN_ARCHIVO.write_text(secrets.token_urlsafe(32), encoding="utf-8")
    return TOKEN_ARCHIVO.read_text(encoding="utf-8").strip()


def marca():
    return time.strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(2)


def proceso_vivo(pid):
    """True si el proceso sigue en marcha (Windows, sin dependencias)."""
    if not pid:
        return False
    k32 = ctypes.windll.kernel32
    h = k32.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return False
    try:
        codigo = ctypes.c_ulong()
        if not k32.GetExitCodeProcess(h, ctypes.byref(codigo)):
            return False
        return codigo.value == 259  # STILL_ACTIVE
    finally:
        k32.CloseHandle(h)


def cargar_lanzadas():
    if LANZADAS.is_file():
        return json.loads(LANZADAS.read_text(encoding="utf-8"))
    return {}


def guardar_lanzadas(datos):
    LANZADAS.write_text(json.dumps(datos, ensure_ascii=False, indent=2), encoding="utf-8")


def turno_de_noche_trabajando():
    return CERROJO.exists() and time.time() - CERROJO.stat().st_mtime < CERROJO_CADUCA_S


# ---------- órdenes (lista cerrada) ----------
def orden_prueba():
    """Orden barata: una línea del redactor y revisión del auditor (unos 6-12 min)."""
    oid = f"prueba-n8n-{marca()}"
    return {
        "id": oid,
        "proyecto": "n8n-prueba",
        "de": "diego",
        "para": "redactor",
        "accion": "Escribe una sola línea en español que anuncie que n8n ya habla con la Oficina. "
                  "Debe contener la palabra n8n.",
        "entradas": [],
        "salida": f"pruebas/n8n/{oid}.md",
        "criterios": ["Tiene una sola línea de texto", "Está en español", "Contiene la palabra n8n"],
        "revision": "auditor",
        "aprobacion_humana": False,
    }


def orden_desde_plantilla(nombre):
    """Copia una plantilla de programadas\\ como orden suelta, con id y carpeta de salida propios
    para no pisar lo que haga el turno de noche ese mismo día."""
    plantilla = json.loads((PROGRAMADAS / nombre).read_text(encoding="utf-8-sig"))
    m = marca()
    orden = {k: v for k, v in plantilla.items() if k != "programacion"}
    orden["id"] = f"{plantilla['id']}-n8n-{m}"[:60]
    orden["salida"] = plantilla["salida"].replace("{fecha}", f"n8n-{m}")
    return orden


ACCIONES = {
    "prueba": ("Prueba barata: redactor + auditor, una línea", orden_prueba),
    # Añade aquí tus acciones: "nombre": ("descripción", lambda: orden_desde_plantilla("plantilla.json")),
}


def lanzar(accion):
    if accion not in ACCIONES:
        return 400, {"error": f"acción no permitida: {accion!r}", "permitidas": sorted(ACCIONES)}
    with cerrojo_hilos:
        if turno_de_noche_trabajando():
            return 409, {"error": "el turno de noche (orquestador --programadas) está trabajando; prueba más tarde"}
        otras = sorted(f.stem for f in ORDENES.glob("*.json"))
        if otras:   # p. ej. un encargo en marcha: no se le carga más trabajo a los perfiles
            return 409, {"error": "hay otras órdenes sin terminar en orquestador\\ordenes; espera a que acaben",
                         "ordenes": otras}
        lanzadas = cargar_lanzadas()
        for oid, d in lanzadas.items():
            if proceso_vivo(d.get("pid")) and (ORDENES / f"{oid}.json").is_file():
                return 409, {"error": "ya hay una orden de n8n en marcha", "id": oid}

        orden = ACCIONES[accion][1]()
        oid = orden["id"]
        archivo = ORDENES / f"{oid}.json"
        if archivo.exists():
            return 409, {"error": "ya existe una orden con ese id", "id": oid}
        archivo.write_text(json.dumps(orden, ensure_ascii=False, indent=2), encoding="utf-8")

        base = [sys.executable, "-I", "-X", "utf8", str(ORQ_PY)]
        val = subprocess.run(base + ["--validar", str(archivo)], cwd=ORQ, capture_output=True, text=True,
                             encoding="utf-8", errors="replace", timeout=120)
        if ": valida" not in val.stdout:
            archivo.unlink(missing_ok=True)
            log(f"rechazada {oid}: {val.stdout.strip()[-300:]} {val.stderr.strip()[-300:]}")
            return 422, {"error": "el orquestador no valida la orden", "id": oid,
                         "salida": val.stdout.strip()[-800:], "stderr": val.stderr.strip()[-800:]}

        LOGS.mkdir(exist_ok=True)
        ruta_log = LOGS / f"{oid}.log"
        with open(ruta_log, "w", encoding="utf-8") as salida:
            p = subprocess.Popen(base + [str(archivo)], cwd=ORQ, stdin=subprocess.DEVNULL, stdout=salida,
                                 stderr=subprocess.STDOUT,
                                 creationflags=subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW)
        lanzadas[oid] = {"accion": accion, "pid": p.pid, "hora": time.strftime("%Y-%m-%d %H:%M:%S"),
                         "salida": orden["salida"], "log": str(ruta_log)}
        guardar_lanzadas(lanzadas)
        log(f"lanzada {oid} ({accion}) pid {p.pid}")
        return 202, {"id": oid, "accion": accion, "pid": p.pid, "salida": orden["salida"],
                     "consulta": f"/estado?id={oid}"}


def eventos_de(oid, maximo=20):
    if not REGISTRO.is_file():
        return []
    eventos = []
    for linea in REGISTRO.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            ev = json.loads(linea)
        except ValueError:
            continue
        o = ev.get("orden", "")
        if o == oid or o.startswith(oid + "-"):
            eventos.append(ev)
    return eventos[-maximo:]


def estado(oid):
    if not isinstance(oid, str) or not ID_OK.match(oid):
        return 400, {"error": "id no válido"}
    d = cargar_lanzadas().get(oid)
    if not d:
        return 404, {"error": "esa orden no la ha lanzado el puente"}
    donde = "ordenes" if (ORDENES / f"{oid}.json").is_file() else None
    for carpeta in CARPETAS_FINALES:
        if (ORDENES / carpeta / f"{oid}.json").is_file():
            donde = carpeta
    vivo = proceso_vivo(d["pid"])
    if donde in CARPETAS_FINALES:
        resultado, terminado = CARPETAS_FINALES[donde], True
    elif vivo:
        resultado, terminado = "en_curso", False
    else:
        resultado, terminado = "interrumpida", True   # el proceso murió sin mover la orden
    respuesta = {"id": oid, "accion": d["accion"], "terminado": terminado, "resultado": resultado,
                 "proceso_vivo": vivo, "lanzada": d["hora"], "eventos": eventos_de(oid)}
    salida = OFICINA / d["salida"]
    if terminado and salida.is_file():
        respuesta["salida"] = str(salida)
        respuesta["contenido"] = salida.read_text(encoding="utf-8", errors="replace")[:4000]
    if resultado == "pendiente_diego":
        respuesta["pendiente_diego"] = str(ORQ / "pendiente_diego" / oid)
    if terminado and Path(d["log"]).is_file():
        respuesta["log_final"] = Path(d["log"]).read_text(encoding="utf-8", errors="replace")[-1500:]
    return 200, respuesta


# ---------- servidor ----------
class Manejador(BaseHTTPRequestHandler):
    server_version = "PuenteOficina/1.0"
    token = ""

    def log_message(self, formato, *args):  # sin ruido en consola; el token nunca se registra
        log(f"{self.client_address[0]} {self.command} {urlparse(self.path).path} -> {args[1] if len(args) > 1 else ''}")

    def responder(self, codigo, datos):
        cuerpo = json.dumps(datos, ensure_ascii=False).encode("utf-8")
        self.send_response(codigo)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(cuerpo)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(cuerpo)

    def permitido(self):
        if self.client_address[0] != "127.0.0.1":
            self.responder(403, {"error": "solo local"})
            return False
        host = (self.headers.get("Host") or "").lower()
        if host not in (f"127.0.0.1:{PUERTO}", f"localhost:{PUERTO}"):
            self.responder(403, {"error": "host no permitido"})   # frena el DNS rebinding
            return False
        if self.headers.get("Origin"):
            self.responder(403, {"error": "no se aceptan peticiones de navegador"})
            return False
        if not hmac.compare_digest(self.headers.get("X-Puente-Token", ""), self.token):
            self.responder(401, {"error": "token incorrecto"})
            return False
        return True

    def do_GET(self):
        if not self.permitido():
            return
        url = urlparse(self.path)
        if url.path == "/salud":
            lanzadas = cargar_lanzadas()
            en_marcha = [o for o, d in lanzadas.items() if proceso_vivo(d.get("pid"))]
            self.responder(200, {"ok": True, "orquestador": ORQ_PY.is_file(),
                                 "turno_de_noche_trabajando": turno_de_noche_trabajando(),
                                 "n8n_en_marcha": en_marcha})
        elif url.path == "/acciones":
            self.responder(200, {k: v[0] for k, v in ACCIONES.items()})
        elif url.path == "/estado":
            codigo, datos = estado(parse_qs(url.query).get("id", [""])[0])
            self.responder(codigo, datos)
        else:
            self.responder(404, {"error": "ruta desconocida"})

    def do_POST(self):
        if not self.permitido():
            return
        if urlparse(self.path).path != "/lanzar":
            self.responder(404, {"error": "ruta desconocida"})
            return
        try:
            largo = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            largo = -1
        if largo <= 0 or largo > MAX_CUERPO:
            self.responder(400, {"error": "cuerpo vacío o demasiado grande"})
            return
        try:
            datos = json.loads(self.rfile.read(largo).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            self.responder(400, {"error": "JSON no válido"})
            return
        if not isinstance(datos, dict) or set(datos) != {"accion"} or not isinstance(datos["accion"], str):
            self.responder(400, {"error": 'el cuerpo debe ser exactamente {"accion": "..."}'})
            return
        try:
            codigo, respuesta = lanzar(datos["accion"].strip())
        except Exception as e:  # noqa: BLE001 - se devuelve el fallo a n8n en vez de tumbar el puente
            log(f"error lanzando {datos['accion']!r}: {e!r}")
            codigo, respuesta = 500, {"error": f"fallo interno: {e.__class__.__name__}: {e}"}
        self.responder(codigo, respuesta)

    def do_PUT(self):
        self.responder(405, {"error": "método no permitido"})

    do_DELETE = do_PATCH = do_PUT


def main():
    Manejador.token = leer_token()
    servidor = HTTPServer((HOST, PUERTO), Manejador)
    log(f"puente escuchando en http://{HOST}:{PUERTO}")
    print(f"Puente de la Oficina en http://{HOST}:{PUERTO} (token en {TOKEN_ARCHIVO})")
    servidor.serve_forever()


if __name__ == "__main__":
    main()
