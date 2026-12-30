"""Orquestador de la oficina de agentes (Hermes Kanban).

Lee órdenes JSON de ordenes\\, las valida,
crea la tarea en Kanban y, si la orden pide revisión, el bucle de corrección
(máx. 3 vueltas con CAMBIOS). Lo registra todo en registro.jsonl y lecciones.md.

Uso:
  python -I orquestador.py              procesa todas las órdenes de ordenes\\
  python -I orquestador.py --validar    solo valida, no crea nada en Hermes
  python -I orquestador.py ordenes\\x.json   procesa solo esa orden

Esquema de una orden:
  id                 texto [a-z0-9_-], 3-60 (es la idempotency-key de la 1.ª tarea)
  proyecto           texto
  de                 "aria" o "diego" (cualquier otro origen se rechaza)
  para               perfil de Hermes que hace el trabajo
  accion             qué hay que hacer (texto)
  entradas           lista de rutas relativas a la carpeta de trabajo (OFICINA_DIR) (deben existir)
  salida             ruta relativa a la carpeta de trabajo (OFICINA_DIR) del archivo resultado
  criterios          lista de textos que el revisor comprobará
  revision           null, "auditor" o {"para": "auditor"}
  aprobacion_humana  true/false: si es true, el resultado espera a Diego en pendiente_diego\\

Campos opcionales (12-12-2026):
  cadena             lista de pasos que van detrás de 'para'. Cada paso es un perfil ("ideas") o
                     {"para": "ideas", "accion": "...", "salida": "..."}. Cada paso recibe como entradas las
                     entradas de la orden y las salidas de todos los pasos anteriores. Salida por defecto:
                     <carpeta de 'salida'>/NN_<perfil>.md. El revisor NO es un paso: revisa el último paso
                     que no sea aria (si pide CAMBIOS, ese paso se rehace, máx. 3 vueltas).
  programacion       "diaria HH:MM" (hora de Madrid, la del PC) o "al cambiar" (cuando cambia alguna
                     entrada). Solo se usa con --programadas, que lee las órdenes de programadas\\.
  {fecha}            en cualquier texto se cambia por la fecha del día (AAAA-MM-DD).
  "?ruta"            una entrada que empieza por ? es opcional: si no existe, se quita.

  python -I orquestador.py --programadas   lanza las órdenes de programadas\\ a las que les toque
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

HERMES = shutil.which("hermes") or "hermes"
RAIZ = Path(__file__).resolve().parent
# Único sitio donde trabajan los agentes. Se cambia con la variable de entorno OFICINA_DIR.
OFICINA = Path(os.environ.get("OFICINA_DIR") or RAIZ.parent / "trabajo").resolve()
ORDENES = RAIZ / "ordenes"
PENDIENTE = RAIZ / "pendiente_diego"
CUERPOS = RAIZ / "cuerpos"
REGISTRO = RAIZ / "registro.jsonl"
LECCIONES = RAIZ / "lecciones.md"

MAX_VUELTAS = 3          # solo cuentan los CAMBIOS del revisor
MAX_FALLOS_TECNICOS = 2  # una tarea que acaba mal sin ser 'blocked' se reintenta como mucho 2 veces
ESPERA_S = 15
TOPE_ESPERA_S = 2100     # dos intentos de 900 s y margen

PROGRAMADAS = RAIZ / "programadas"
ESTADO_PROG = PROGRAMADAS / "estado.json"
CERROJO = RAIZ / "orquestador.lock"
CERROJO_CADUCA_S = 8 * 3600  # un cerrojo más viejo que esto se considera abandonado

CAMPOS = {"id", "proyecto", "de", "para", "accion", "entradas", "salida", "criterios", "revision", "aprobacion_humana"}
OPCIONALES = {"cadena", "programacion"}
PROG_OK = re.compile(r"^(diaria ([01]\d|2[0-3]):[0-5]\d|al cambiar)$")
ORIGENES = {"aria", "diego"}
ID_OK = re.compile(r"^[a-z0-9][a-z0-9_-]{2,59}$")
PERFIL_OK = re.compile(r"^[a-z0-9_-]{1,32}$")


class Parada(Exception):
    """Algo que necesita a Diego: se para la orden sin reintentar."""


# ---------- registro ----------
def registrar(orden_id, evento, **datos):
    linea = {"hora": time.strftime("%Y-%m-%d %H:%M:%S"), "orden": orden_id, "evento": evento, **datos}
    with open(REGISTRO, "a", encoding="utf-8") as f:
        f.write(json.dumps(linea, ensure_ascii=False) + "\n")
    print(f"[{orden_id}] {evento}" + (f": {datos}" if datos else ""))


def leccion(orden_id, vuelta, veredicto, fallos):
    with open(LECCIONES, "a", encoding="utf-8") as f:
        f.write(f"\n## {orden_id} · vuelta {vuelta}: {veredicto} ({time.strftime('%Y-%m-%d %H:%M')})\n"
                f"{fallos or '(sin fallos listados)'}\n")


# ---------- Hermes ----------
def hermes(*args):
    r = subprocess.run([HERMES, "kanban", *args], capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise RuntimeError(f"hermes kanban {' '.join(args[:2])} falló: {r.stderr.strip()[:400]}")
    return r.stdout


def hermes_json(*args):
    return json.loads(hermes(*args, "--json"))


def perfiles():
    return {l.split()[0] for l in hermes("assignees").splitlines()[1:] if l.split() and PERFIL_OK.match(l.split()[0])}


# ---------- validación ----------
def dentro_de_oficina(ruta_txt):
    """Devuelve la ruta absoluta si está dentro de la carpeta de trabajo (OFICINA_DIR); si no, lanza ValueError."""
    if not isinstance(ruta_txt, str) or not ruta_txt.strip():
        raise ValueError("ruta vacía")
    p = Path(ruta_txt)
    if p.is_absolute() or p.drive or ruta_txt.startswith(("\\\\", "//")):
        p = p.resolve()
    else:
        p = (OFICINA / p).resolve()
    if p != OFICINA.resolve() and OFICINA.resolve() not in p.parents:
        raise ValueError(f"ruta fuera de {OFICINA}: {ruta_txt}")
    return p


def poner_fecha(obj, fecha):
    """Cambia {fecha} en todos los textos de la orden."""
    if isinstance(obj, str):
        return obj.replace("{fecha}", fecha)
    if isinstance(obj, list):
        return [poner_fecha(x, fecha) for x in obj]
    if isinstance(obj, dict):
        return {k: poner_fecha(v, fecha) for k, v in obj.items()}
    return obj


def quitar_opcionales(orden):
    """Las entradas '?ruta' se quedan si existen (sin el ?) y se quitan si no."""
    if not isinstance(orden.get("entradas"), list):
        return orden
    entradas = []
    for e in orden["entradas"]:
        if isinstance(e, str) and e.startswith("?"):
            try:
                if dentro_de_oficina(e[1:]).is_file():
                    entradas.append(e[1:])
            except ValueError:
                entradas.append(e)  # validar() dará el error de ruta
        else:
            entradas.append(e)
    return {**orden, "entradas": entradas}


def pasos_de(orden):
    """Convierte una orden con cadena en una lista de órdenes simples (sin cadena)."""
    base = {k: v for k, v in orden.items() if k not in OPCIONALES}
    cadena = orden.get("cadena") or []
    if not cadena:
        return [base]
    carpeta = Path(orden["salida"]).parent
    pasos = [dict(base, revision=None)]
    previas = list(orden["entradas"]) + [orden["salida"]]
    for i, p in enumerate(cadena, 1):
        p = {"para": p} if isinstance(p, str) else dict(p)
        salida = p.get("salida") or str(carpeta / f"{i:02d}_{p['para']}.md")
        accion = p.get("accion") or (
            f"Eres el paso {i + 1} de la cadena de la orden {orden['id']}. Objetivo de toda la cadena: "
            f"{orden['accion'].strip()}\nLee las entradas (lo que han hecho los pasos anteriores) y haz solo "
            f"tu parte, según tu papel en la oficina. Si te falta información, escríbelo en tu salida en vez "
            f"de inventarlo.")
        pasos.append(dict(base, id=f"{orden['id']}-{i}-{p['para']}", para=p["para"], accion=accion,
                          entradas=list(previas), salida=salida, revision=None))
        previas.append(salida)
    revisado = max((i for i, p in enumerate(pasos) if p["para"] != "aria"), default=0)
    pasos[revisado]["revision"] = orden["revision"]
    return pasos


def validar_extra(orden, conocidos):
    """Comprueba cadena y programacion (los dos son opcionales)."""
    errores = []
    prog = orden.get("programacion")
    if prog is not None and (not isinstance(prog, str) or not PROG_OK.match(prog)):
        errores.append("programacion debe ser 'diaria HH:MM' o 'al cambiar'")
    cadena = orden.get("cadena")
    if cadena is None:
        return errores
    if not isinstance(cadena, list) or not cadena:
        return errores + ["cadena debe ser una lista no vacía"]
    for p in cadena:
        para = p if isinstance(p, str) else (p.get("para") if isinstance(p, dict) else None)
        if not isinstance(para, str) or para not in conocidos:
            errores.append(f"paso de la cadena no válido o perfil inexistente: {p}")
        if isinstance(p, dict) and set(p) - {"para", "accion", "salida"}:
            errores.append(f"campos desconocidos en un paso de la cadena: {sorted(set(p) - {'para', 'accion', 'salida'})}")
    if errores:
        return errores
    salidas = []
    for paso in pasos_de(orden):
        try:
            salidas.append(dentro_de_oficina(paso["salida"]))
        except ValueError as ex:
            errores.append(str(ex))
        rev = revisor(paso)
        if rev is not None and rev == paso["para"]:
            errores.append(f"el revisor no puede revisar su propio paso ({rev})")
    if len(set(salidas)) != len(salidas):
        errores.append("dos pasos de la cadena tienen la misma salida")
    return errores


def validar(orden, conocidos):
    errores = []
    faltan = CAMPOS - set(orden)
    sobran = set(orden) - CAMPOS - OPCIONALES
    if faltan:
        errores.append(f"faltan campos: {sorted(faltan)}")
    if sobran:
        errores.append(f"campos desconocidos: {sorted(sobran)}")
    if errores:
        return errores
    if not isinstance(orden["id"], str) or not ID_OK.match(orden["id"]):
        errores.append("id no válido (solo a-z, 0-9, _ y -, de 3 a 60)")
    if orden["de"] not in ORIGENES:
        errores.append(f"origen '{orden['de']}' no permitido: solo aria o diego")
    if orden["para"] not in conocidos:
        errores.append(f"perfil '{orden['para']}' no existe en Hermes")
    for campo in ("proyecto", "accion"):
        if not isinstance(orden[campo], str) or not orden[campo].strip():
            errores.append(f"{campo} vacío")
    if not isinstance(orden["entradas"], list):
        errores.append("entradas debe ser una lista")
    else:
        for e in orden["entradas"]:
            try:
                if not dentro_de_oficina(e).is_file():
                    errores.append(f"la entrada no existe: {e}")
            except ValueError as ex:
                errores.append(str(ex))
    try:
        salida = dentro_de_oficina(orden["salida"])
        if isinstance(orden["entradas"], list) and any(
                dentro_de_oficina(e) == salida for e in orden["entradas"] if isinstance(e, str)):
            errores.append("la salida no puede ser una de las entradas")
    except ValueError as ex:
        errores.append(str(ex))
    if not isinstance(orden["criterios"], list) or not orden["criterios"] or \
            not all(isinstance(c, str) and c.strip() for c in orden["criterios"]):
        errores.append("criterios debe ser una lista de textos no vacía")
    rev = revisor(orden)
    if rev is not None and rev not in conocidos:
        errores.append(f"revisor '{rev}' no existe en Hermes")
    if rev is not None and rev == orden["para"]:
        errores.append("el revisor no puede ser el mismo que hace el trabajo")
    if not isinstance(orden["aprobacion_humana"], bool):
        errores.append("aprobacion_humana debe ser true o false")
    if not errores:
        errores += validar_extra(orden, conocidos)
    return errores


def revisor(orden):
    r = orden.get("revision")
    if r in (None, "", False):
        return None
    if isinstance(r, dict):
        r = r.get("para")
    return r if isinstance(r, str) else "?"


# ---------- tareas ----------
def rel(p):
    return str(Path(p).resolve().relative_to(OFICINA.resolve()))


def cuerpo_trabajo(orden, vuelta, fallos):
    entradas = "\n".join(f"- {rel(dentro_de_oficina(e))}" for e in orden["entradas"]) or "- (ninguna)"
    criterios = "\n".join(f"{i}) {c}" for i, c in enumerate(orden["criterios"], 1))
    texto = (f"Orden {orden['id']} (proyecto {orden['proyecto']}, de {orden['de']}).\n\n"
             f"{orden['accion'].strip()}\n\n"
             f"Archivos de entrada (solo lectura):\n{entradas}\n\n"
             f"Guarda el resultado en: {rel(dentro_de_oficina(orden['salida']))}\n"
             f"No modifiques ningún otro archivo. Trabaja solo dentro de tu carpeta.\n\n"
             f"Se revisará con estos criterios:\n{criterios}")
    if fallos:
        texto += (f"\n\nVUELTA {vuelta}. El revisor encontró estos fallos en la versión anterior. Corrígelos y "
                  f"sobrescribe el archivo de salida:\n{fallos}")
    return texto


def ruta_revision(orden, vuelta):
    return OFICINA / "revisiones" / f"{orden['id']}_v{vuelta}.md"


def cuerpo_revision(orden, vuelta):
    entradas = ", ".join(rel(dentro_de_oficina(e)) for e in orden["entradas"]) or "(ninguna)"
    criterios = "\n".join(f"{i}) {c}" for i, c in enumerate(orden["criterios"], 1))
    return (f"Revisa {rel(dentro_de_oficina(orden['salida']))} (orden {orden['id']}). Entradas de referencia: {entradas}.\n"
            f"Criterios:\n{criterios}\n\n"
            f"Tu primera línea de respuesta debe ser exactamente \"VEREDICTO: APROBADO\" o \"VEREDICTO: CAMBIOS\". "
            f"Si es CAMBIOS, lista debajo cada fallo. Guarda el mismo texto en {rel(ruta_revision(orden, vuelta))} "
            f"(sobrescribiendo si existe) y no modifiques ningún otro archivo.")


def crear(orden, titulo, perfil, cuerpo, clave, padre=None):
    CUERPOS.mkdir(exist_ok=True)
    ruta = CUERPOS / f"{clave}.txt"
    ruta.write_text(cuerpo, encoding="utf-8")
    args = ["create", titulo, "--assignee", perfil, "--workspace", f"dir:{OFICINA}",
            "--body-file", str(ruta), "--idempotency-key", clave, "--max-retries", "2", "--max-runtime", "900"]
    if padre:
        args += ["--parent", padre]
    data = hermes_json(*args)
    tid = data.get("id") or (data.get("task") or {}).get("id")
    if not tid:
        raise Parada(f"Hermes no devolvió id al crear {clave}")
    registrar(orden["id"], "tarea_creada", tarea=tid, perfil=perfil, clave=clave, padre=padre)
    return tid


def esperar(orden, tid):
    inicio = time.time()
    while True:
        data = hermes_json("show", tid)
        estado = data["task"]["status"]
        if estado in ("done", "blocked", "archived"):
            registrar(orden["id"], "tarea_terminada", tarea=tid, estado=estado)
            return data
        if time.time() - inicio > TOPE_ESPERA_S:
            raise Parada(f"{tid} sigue en '{estado}' tras {TOPE_ESPERA_S} s")
        time.sleep(ESPERA_S)


def trabajar(orden, titulo, perfil, cuerpo, clave, padre=None):
    """Crea y espera una tarea. 'blocked' para; otros finales malos son fallos técnicos (no gastan vuelta)."""
    for intento in range(MAX_FALLOS_TECNICOS + 1):
        k = clave if intento == 0 else f"{clave}-r{intento}"
        data = esperar(orden, crear(orden, titulo, perfil, cuerpo, k, padre))
        estado = data["task"]["status"]
        if estado == "done":
            return data
        if estado == "blocked":
            raise Parada(f"la tarea {data['task']['id']} ha quedado en blocked")
        registrar(orden["id"], "fallo_tecnico", tarea=data["task"]["id"], estado=estado, intento=intento + 1)
    raise Parada(f"{MAX_FALLOS_TECNICOS + 1} fallos técnicos seguidos en {clave}")


def leer_veredicto(data, archivo):
    """Primero la salida del worker; si no trae VEREDICTO, el archivo de revisión."""
    lineas = None
    for ev in reversed(data.get("events", [])):
        if ev.get("kind") == "worker_result":
            ls = (ev.get("payload") or {}).get("last_output", "").strip().splitlines()
            if ls and ls[0].strip().upper().startswith("VEREDICTO:"):
                lineas = ls
                break
    if lineas is None and archivo.is_file():
        ls = archivo.read_text(encoding="utf-8", errors="replace").strip().splitlines()
        if ls and ls[0].strip().upper().startswith("VEREDICTO:"):
            lineas = ls
    if not lineas:
        return None, ""
    v = lineas[0].split(":", 1)[1].strip().upper().strip("*` .")
    return v, "\n".join(lineas[1:]).strip()


def huellas(orden):
    return {e: hashlib.sha256(dentro_de_oficina(e).read_bytes()).hexdigest() for e in orden["entradas"]}


# ---------- una orden ----------
def mover(origen, carpeta):
    destino = ORDENES / carpeta
    destino.mkdir(parents=True, exist_ok=True)
    shutil.move(str(origen), destino / origen.name)


def procesar(archivo, conocidos, solo_validar=False):
    try:
        orden = json.loads(archivo.read_text(encoding="utf-8-sig"))  # acepta archivos con BOM (PowerShell 5)
        if not isinstance(orden, dict):
            raise ValueError("la orden debe ser un objeto JSON")
    except (ValueError, OSError) as e:
        registrar(archivo.stem, "rechazada", motivo=f"JSON no válido: {e}")
        if not solo_validar:
            mover(archivo, "rechazadas")
        return "rechazada"
    oid = orden.get("id") if isinstance(orden.get("id"), str) else archivo.stem
    orden = quitar_opcionales(poner_fecha(orden, time.strftime("%Y-%m-%d")))
    errores = validar(orden, conocidos)
    if errores:
        registrar(oid, "rechazada", motivos=errores)
        if not solo_validar:
            mover(archivo, "rechazadas")
        return "rechazada"
    registrar(oid, "validada", para=orden["para"], revision=revisor(orden), aprobacion_humana=orden["aprobacion_humana"])
    if solo_validar:
        return "valida"

    try:
        resultado = ejecutar(orden)
    except Parada as p:
        registrar(oid, "parada", motivo=str(p))
        mover(archivo, "paradas")
        return "parada"
    if resultado == "pendiente_diego":
        mover(archivo, "esperando_diego")
    else:
        mover(archivo, "procesadas" if resultado == "aprobada" else "sin_aprobar")
    return resultado


def ejecutar(orden, destino=None):
    """Ejecuta la orden (y su cadena, si la tiene). destino: carpeta de pendiente_diego a usar."""
    pasos = pasos_de(orden)
    vuelta, veredicto, revisado = 1, "SIN REVISIÓN", None
    for paso in pasos:
        if len(pasos) > 1:
            registrar(orden["id"], "paso", perfil=paso["para"], salida=paso["salida"])
        resultado, v, ver = bucle(paso)
        if resultado == "sin_aprobar":
            registrar(orden["id"], "sin_aprobar", paso=paso["id"], vueltas=v)
            return "sin_aprobar"
        if revisor(paso):
            vuelta, veredicto, revisado = v, ver, paso

    if orden["aprobacion_humana"]:
        carpeta = destino or PENDIENTE / orden["id"]
        carpeta.mkdir(parents=True, exist_ok=True)
        for paso in pasos:
            s = dentro_de_oficina(paso["salida"])
            shutil.copy(s, carpeta / s.name)
        if revisado:
            shutil.copy(ruta_revision(revisado, vuelta), carpeta / f"revision_v{vuelta}.md")
        (carpeta / "orden.json").write_text(json.dumps({**orden, "estado": "pendiente_diego", "vueltas": vuelta,
                                                        "veredicto": veredicto}, ensure_ascii=False, indent=2),
                                            encoding="utf-8")
        registrar(orden["id"], "pendiente_diego", carpeta=str(carpeta), vueltas=vuelta)
        return "pendiente_diego"
    registrar(orden["id"], "aprobada", vueltas=vuelta)
    return "aprobada"


def bucle(orden):
    """Trabajo + revisión de una orden simple. Devuelve (resultado, vuelta, veredicto)."""
    oid, rev = orden["id"], revisor(orden)
    salida = dentro_de_oficina(orden["salida"])
    salida.parent.mkdir(parents=True, exist_ok=True)
    inicial = huellas(orden)
    fallos, vuelta = "", 1
    while True:
        clave = oid if vuelta == 1 else f"{oid}-v{vuelta}"
        trabajo = trabajar(orden, f"{orden['proyecto']}: {oid} (vuelta {vuelta})", orden["para"],
                           cuerpo_trabajo(orden, vuelta, fallos), clave)
        if huellas(orden) != inicial:
            raise Parada("una de las entradas ha cambiado durante el trabajo")
        if not salida.is_file():
            raise Parada(f"{orden['para']} terminó pero no existe {rel(salida)}")
        if rev is None:
            veredicto, fallos = "SIN REVISIÓN", ""
            break
        ruta_revision(orden, vuelta).parent.mkdir(exist_ok=True)
        revision = trabajar(orden, f"Revisar {oid} (vuelta {vuelta})", rev, cuerpo_revision(orden, vuelta),
                            f"{oid}-rev-v{vuelta}", padre=trabajo["task"]["id"])
        veredicto, fallos = leer_veredicto(revision, ruta_revision(orden, vuelta))
        registrar(oid, "veredicto", vuelta=vuelta, veredicto=veredicto)
        leccion(oid, vuelta, veredicto or "SIN VEREDICTO", fallos)
        if veredicto is None:
            raise Parada("no se puede leer el veredicto del revisor")
        if veredicto == "APROBADO":
            break
        if veredicto != "CAMBIOS":
            raise Parada(f"veredicto desconocido: {veredicto}")
        if vuelta == MAX_VUELTAS:
            return "sin_aprobar", vuelta, veredicto
        vuelta += 1
    return "ok", vuelta, veredicto


# ---------- órdenes programadas ----------
def tomar_cerrojo():
    try:
        if CERROJO.exists() and time.time() - CERROJO.stat().st_mtime > CERROJO_CADUCA_S:
            CERROJO.unlink()
        fd = os.open(CERROJO, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.write(fd, str(os.getpid()).encode())
        os.close(fd)
        return True
    except FileExistsError:
        return False


def toca(orden, registro, ahora):
    prog, hoy = orden["programacion"], ahora.strftime("%Y-%m-%d")
    if prog.startswith("diaria"):
        hh, mm = map(int, prog.split()[1].split(":"))
        return ahora.hour * 60 + ahora.minute >= hh * 60 + mm and registro.get("ultima_fecha") != hoy
    return registro.get("huellas") != huellas(orden)


def programadas(conocidos):
    if not tomar_cerrojo():
        print("Ya hay otro orquestador trabajando: no se lanza nada.")
        return
    try:
        estado = json.loads(ESTADO_PROG.read_text(encoding="utf-8")) if ESTADO_PROG.is_file() else {}
        for archivo in sorted(PROGRAMADAS.glob("*.json")):
            if archivo == ESTADO_PROG:
                continue
            ahora = datetime.now()
            fecha = ahora.strftime("%Y-%m-%d")
            try:
                plantilla = json.loads(archivo.read_text(encoding="utf-8-sig"))
            except ValueError as e:
                registrar(archivo.stem, "rechazada", motivo=f"JSON no válido: {e}")
                continue
            orden = quitar_opcionales(poner_fecha(plantilla, fecha))
            errores = validar(orden, conocidos)
            if not errores and "programacion" not in orden:
                errores = ["una orden de programadas\\ necesita 'programacion'"]
            if errores:
                registrar(orden.get("id", archivo.stem), "rechazada", motivos=errores)
                continue
            base = orden["id"]
            if not toca(orden, estado.get(base, {}), ahora):
                continue
            marca = fecha if orden["programacion"].startswith("diaria") else ahora.strftime("%Y-%m-%d_%H%M")
            estado[base] = {"ultima_fecha": fecha, "huellas": huellas(orden), "hora": ahora.strftime("%H:%M")}
            ESTADO_PROG.write_text(json.dumps(estado, ensure_ascii=False, indent=2), encoding="utf-8")
            corrida = {**orden, "id": f"{base}-{marca}"}
            registrar(corrida["id"], "programada", programacion=orden["programacion"])
            try:
                print(f"{archivo.name}: {ejecutar(corrida, destino=PENDIENTE / base / marca)}")
            except Parada as p:
                registrar(corrida["id"], "parada", motivo=str(p))
    finally:
        CERROJO.unlink(missing_ok=True)


def main():
    for c in (ORDENES, PENDIENTE, CUERPOS, PROGRAMADAS):
        c.mkdir(parents=True, exist_ok=True)
    if "--programadas" in sys.argv:
        programadas(perfiles() - {"default"})
        return
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    solo_validar = "--validar" in sys.argv
    archivos = [Path(a).resolve() for a in args] or sorted(ORDENES.glob("*.json"))
    if not archivos:
        print(f"No hay órdenes en {ORDENES}")
        return
    conocidos = perfiles() - {"default"}
    for a in archivos:
        if a.parent != ORDENES.resolve():
            print(f"{a} no está en {ORDENES}: se ignora")
            continue
        print(f"{a.name}: {procesar(a, conocidos, solo_validar)}")


if __name__ == "__main__":
    main()
