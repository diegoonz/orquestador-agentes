// Oficina Hermes: sala 3D estilo juguete con las sillas de los agentes.
// La sala se guarda en datos/sala.json; el estado sale de Hermes Kanban (solo lectura).
import * as THREE from "three";

// ---------- Colores de la escena (los de la interfaz están en styles.css) ----------
const C = {
  cielo: 0xbfe3f5, cesped: 0x7cc86a, rocaNaranja: 0xf28c5a, rocaMorada: 0x6b4fa0,
  suelo: 0xe9c99a, pared: 0xf0694a, zocalo: 0xc9533a, alfombra: 0xf7a58c,
  madera: 0xc98b55, maderaOscura: 0x8f5d35, crema: 0xf4e3be, dorado: 0xe8b04b,
  oscuro: 0x2a2420, verde: 0x3fb67a, rojo: 0xe2483d, ambar: 0xf2a93b,
  hoja: 0x58b368, rosa: 0xe85a8f, azul: 0x2f6be0, turquesa: 0x1fa38f,
};
// Color de cada silla según el agente (las nuevas sin perfil salen en crema).
const COLOR_AGENTE = { aria: C.dorado, auditor: C.azul, redactor: C.rosa, seguimiento: C.turquesa };
const COLORES_EXTRA = [0x9b6bd6, 0xf28c5a, 0x5fb3d9, 0x8bc34a];
const LIMITE = 6.5;        // la sala va de -6,5 a 6,5 en X y Z (las paredes están en 6,85)
const PASO = 0.25;         // rejilla al mover muebles

// ---------- Estado de la app ----------
let sala = null;           // lo que hay en sala.json
let estado = { agentes: {} };
let editando = false;
let seleccionado = null;   // objeto de la sala seleccionado
let cambiosSinGuardar = false;
const mallas = new Map();  // id -> THREE.Group

// ---------- Escena, cámara y luces ----------
const lienzo = document.getElementById("escena");
const render = new THREE.WebGLRenderer({ canvas: lienzo, antialias: true });
render.setPixelRatio(Math.min(window.devicePixelRatio, 2));
render.shadowMap.enabled = true;
render.shadowMap.type = THREE.PCFSoftShadowMap;
render.outputColorSpace = THREE.SRGBColorSpace;

const escena = new THREE.Scene();
escena.background = new THREE.Color(C.cielo);
escena.fog = new THREE.Fog(C.cielo, 30, 60);

const camara = new THREE.PerspectiveCamera(40, 1, 0.1, 200);
escena.add(new THREE.HemisphereLight(0xfff4e0, 0x8a7a9a, 1.6));
const sol = new THREE.DirectionalLight(0xfff0d8, 2.2);
sol.position.set(8, 16, 10);
sol.castShadow = true;
sol.shadow.mapSize.set(2048, 2048);
Object.assign(sol.shadow.camera, { left: -10, right: 10, top: 10, bottom: -10, near: 1, far: 40 });
sol.shadow.bias = -0.0005;
escena.add(sol);

const mat = (color, extra = {}) => new THREE.MeshStandardMaterial({ color, roughness: 0.75, flatShading: true, ...extra });
function caja(w, h, d, color, x = 0, y = 0, z = 0) {
  const m = new THREE.Mesh(new THREE.BoxGeometry(w, h, d), mat(color));
  m.position.set(x, y, z); m.castShadow = m.receiveShadow = true; return m;
}
function cilindro(rArriba, rAbajo, h, color, lados = 16, x = 0, y = 0, z = 0) {
  const m = new THREE.Mesh(new THREE.CylinderGeometry(rArriba, rAbajo, h, lados), mat(color));
  m.position.set(x, y, z); m.castShadow = m.receiveShadow = true; return m;
}

// ---------- Textos dibujados en un canvas (carteles y etiquetas) ----------
function texturaTexto(dibujar, ancho, alto) {
  const cv = document.createElement("canvas"); cv.width = ancho; cv.height = alto;
  dibujar(cv.getContext("2d"), ancho, alto);
  const t = new THREE.CanvasTexture(cv); t.colorSpace = THREE.SRGBColorSpace; t.anisotropy = 4; return t;
}
function pildora(ctx, x, y, w, h, r) {
  ctx.beginPath(); ctx.roundRect(x, y, w, h, r); ctx.fill();
}

// ---------- Decorado fijo: isla, sala, paredes, cartel, nubes ----------
const paredFondo = new THREE.Group(), paredIzq = new THREE.Group();
function decorado() {
  const isla = new THREE.Group();
  isla.add(cilindro(9, 9, 0.5, C.cesped, 12, 0, -0.25, 0));
  isla.add(cilindro(9, 6.5, 1.4, C.rocaNaranja, 12, 0, -1.2, 0));
  isla.add(cilindro(6.5, 0.6, 4.5, C.rocaMorada, 12, 0, -4.15, 0));
  escena.add(isla);

  const suelo = caja(13.4, 0.2, 13.4, C.suelo, 0, 0.1, 0);
  escena.add(suelo);
  for (let i = -6; i <= 6; i += 1.34) escena.add(caja(0.02, 0.01, 13.4, 0xd9b483, i, 0.205, 0)); // juntas de la tarima

  // Cada pared es un grupo para poder esconderla cuando la cámara pasa por detrás
  paredFondo.add(caja(13.4, 4, 0.3, C.pared, 0, 2.2, -6.85), caja(13.4, 0.25, 0.34, C.zocalo, 0, 0.32, -6.83));
  paredIzq.add(caja(0.3, 4, 13.4, C.pared, -6.85, 2.2, 0), caja(0.34, 0.25, 13.4, C.zocalo, -6.83, 0.32, 0));
  escena.add(paredFondo, paredIzq);

  // Ventanas redondas en la pared izquierda, como las del vídeo
  for (const z of [-3, 3]) {
    const v = new THREE.Mesh(new THREE.CircleGeometry(0.75, 20), mat(0xcfeefc, { emissive: 0x9fd8f5, emissiveIntensity: 0.4 }));
    v.position.set(-6.69, 2.5, z); v.rotation.y = Math.PI / 2; paredIzq.add(v);
    const aro = new THREE.Mesh(new THREE.TorusGeometry(0.78, 0.08, 8, 24), mat(C.crema));
    aro.position.copy(v.position); aro.rotation.y = Math.PI / 2; paredIzq.add(aro);
  }

  const alfombra = cilindro(3.1, 3.1, 0.03, C.alfombra, 32, 0, 0.215, 0);
  alfombra.castShadow = false; escena.add(alfombra);

  // Cartel grande en la pared del fondo
  const cartel = new THREE.Mesh(new THREE.PlaneGeometry(4.6, 0.9), new THREE.MeshBasicMaterial({ transparent: true, map: texturaTexto((ctx, w, h) => {
    ctx.fillStyle = "#fff4dc"; ctx.font = "bold 150px Bahnschrift, Segoe UI"; ctx.textAlign = "center"; ctx.textBaseline = "middle";
    ctx.shadowColor = "rgba(0,0,0,.25)"; ctx.shadowOffsetY = 8; ctx.fillText(sala.nombre.toUpperCase(), w / 2, h / 2 + 6);
  }, 1024, 200) }));
  cartel.position.set(0, 3.65, -6.69); paredFondo.add(cartel);

  arbol(7.3, 5.6, C.rosa, 1.1); arbol(-7.6, 6.4, C.hoja, 0.9); arbol(7.6, -6.6, C.hoja, 1.25);
  globo(10, 6.5, -4); globo(-11, 8, -9, 0.7);
  for (let i = 0; i < 7; i++) nube((Math.random() - 0.5) * 50, 4 + Math.random() * 8, -12 - Math.random() * 20);
}

function arbol(x, z, color, escala = 1) {
  const g = new THREE.Group();
  g.add(cilindro(0.15, 0.22, 1.4, C.maderaOscura, 6, 0, 0.7, 0));
  const copa = new THREE.Mesh(new THREE.IcosahedronGeometry(1, 0), mat(color)); copa.position.y = 2; copa.castShadow = true;
  g.add(copa); g.position.set(x, 0, z); g.scale.setScalar(escala); escena.add(g);
}
const animables = [];
function globo(x, y, z, escala = 1) {
  const g = new THREE.Group();
  const colores = [C.pared, C.crema, C.pared, C.crema, C.pared, C.crema];
  colores.forEach((c, i) => {
    const gajo = new THREE.Mesh(new THREE.SphereGeometry(1.2, 6, 10, (i * Math.PI) / 3, Math.PI / 3), mat(c));
    g.add(gajo);
  });
  g.add(caja(0.5, 0.4, 0.5, C.madera, 0, -1.8, 0));
  g.position.set(x, y, z); g.scale.setScalar(escala); escena.add(g);
  animables.push((t) => { g.position.y = y + Math.sin(t * 0.6 + x) * 0.3; });
}
function nube(x, y, z) {
  const g = new THREE.Group();
  for (let i = 0; i < 4; i++) {
    const b = new THREE.Mesh(new THREE.IcosahedronGeometry(0.8 + Math.random() * 0.6, 1), mat(0xffffff, { roughness: 1 }));
    b.position.set(i * 0.9, Math.random() * 0.4, Math.random() * 0.4); g.add(b);
  }
  g.position.set(x, y, z); escena.add(g);
  animables.push((t, dt) => { g.position.x += dt * 0.4; if (g.position.x > 30) g.position.x = -30; });
}

// ---------- Muebles de la sala (los que se pueden mover) ----------
const FABRICAS = {
  mesa() {
    const g = new THREE.Group();
    g.add(cilindro(1.25, 1.25, 0.12, C.madera, 24, 0, 0.86, 0));
    g.add(cilindro(0.12, 0.12, 0.7, C.maderaOscura, 8, 0, 0.5, 0));
    g.add(cilindro(0.55, 0.6, 0.08, C.maderaOscura, 16, 0, 0.24, 0));
    g.add(caja(0.5, 0.03, 0.35, C.oscuro, 0.3, 0.935, 0.2)); // un portátil cerrado encima
    return g;
  },
  silla(o) {
    const g = new THREE.Group();
    const color = colorSilla(o);
    const alto = o.jefe ? 1.05 : 0.75;
    g.add(caja(0.62, 0.12, 0.62, color, 0, 0.52, 0));
    g.add(caja(0.62, alto, 0.12, color, 0, 0.52 + alto / 2, -0.28));
    for (const [x, z] of [[-0.25, -0.25], [0.25, -0.25], [-0.25, 0.25], [0.25, 0.25]]) g.add(cilindro(0.04, 0.04, 0.42, C.oscuro, 6, x, 0.31, z));
    if (o.jefe) g.add(caja(0.3, 0.12, 0.14, C.crema, 0, 0.52 + alto + 0.02, -0.28)); // remate de la silla de la jefa
    // Aro en el suelo que enseña el estado del agente
    const aro = new THREE.Mesh(new THREE.RingGeometry(0.5, 0.62, 32), new THREE.MeshBasicMaterial({ color: C.crema, transparent: true, opacity: 0 }));
    aro.rotation.x = -Math.PI / 2; aro.position.y = 0.24; aro.name = "aro"; g.add(aro);
    const etiqueta = new THREE.Sprite(new THREE.SpriteMaterial({ depthTest: false, transparent: true }));
    etiqueta.name = "etiqueta"; etiqueta.position.y = 1.65; etiqueta.scale.set(1.5, 0.375, 1); etiqueta.renderOrder = 10;
    g.add(etiqueta);
    return g;
  },
  planta() {
    const g = new THREE.Group();
    g.add(cilindro(0.32, 0.25, 0.5, C.crema, 10, 0, 0.45, 0));
    const hojas = new THREE.Mesh(new THREE.IcosahedronGeometry(0.55, 0), mat(C.hoja)); hojas.position.y = 1.1; hojas.castShadow = true;
    g.add(hojas); return g;
  },
  lampara() {
    const g = new THREE.Group();
    g.add(cilindro(0.015, 0.015, 0.8, C.oscuro, 4, 0, 4.4, 0));
    const bola = new THREE.Mesh(new THREE.SphereGeometry(0.32, 16, 12), new THREE.MeshStandardMaterial({ color: 0xfff1c8, emissive: 0xffd98a, emissiveIntensity: 1.4 }));
    bola.position.y = 3.85; g.add(bola);
    const luz = new THREE.PointLight(0xffd59a, 7, 8, 1.4); luz.position.y = 3.6; g.add(luz);
    return g;
  },
  estanteria() {
    const g = new THREE.Group();
    g.add(caja(1.8, 2.2, 0.45, C.madera, 0, 1.3, 0));
    const libros = [C.pared, C.azul, C.dorado, C.turquesa, C.rosa, C.crema];
    for (let fila = 0; fila < 3; fila++) {
      g.add(caja(1.6, 0.05, 0.42, C.maderaOscura, 0, 0.55 + fila * 0.65, 0.03));
      for (let i = 0; i < 6; i++) g.add(caja(0.18, 0.42, 0.3, libros[(i + fila * 2) % 6], -0.6 + i * 0.24, 0.8 + fila * 0.65, 0.08));
    }
    return g;
  },
  pantalla() {
    const g = new THREE.Group();
    g.add(caja(3.2, 1.8, 0.12, C.oscuro, 0, 2.3, 0));
    const p = new THREE.Mesh(new THREE.PlaneGeometry(3, 1.6), new THREE.MeshBasicMaterial());
    p.position.set(0, 2.3, 0.065); p.name = "monitor"; g.add(p);
    return g;
  },
};

function colorSilla(o) {
  if (!o.perfil) return C.crema;
  if (COLOR_AGENTE[o.perfil]) return COLOR_AGENTE[o.perfil];
  let h = 0; for (const ch of o.perfil) h = (h * 31 + ch.charCodeAt(0)) >>> 0;
  return COLORES_EXTRA[h % COLORES_EXTRA.length];
}

function crearObjeto(o) {
  const g = FABRICAS[o.tipo](o);
  g.userData.obj = o;
  g.traverse((m) => { if (m.isMesh) m.userData.raiz = g; });
  colocar(g);
  escena.add(g); mallas.set(o.id, g);
  if (o.tipo === "silla") pintarSilla(g);
  if (o.tipo === "pantalla") pintarPantalla(g);
  return g;
}
function colocar(g) {
  const o = g.userData.obj;
  g.position.set(o.x, 0, o.z); g.rotation.y = THREE.MathUtils.degToRad(o.rot);
}
function rehacer(o) {
  const viejo = mallas.get(o.id);
  if (viejo) { escena.remove(viejo); mallas.delete(o.id); }
  return crearObjeto(o);
}

// Estado de un agente según sus tareas en Kanban
function estadoAgente(perfil) {
  const a = estado.agentes[perfil];
  if (!perfil) return { clave: "vacia", texto: "Silla libre" };
  if (!a) return { clave: "desconocido", texto: "Sin perfil en Hermes" };
  const c = a.cuenta || {};
  if (c.blocked) return { clave: "blocked", texto: "Bloqueada" };
  if (c.running) return { clave: "running", texto: "Trabajando" };
  if (c.ready || c.todo) return { clave: "ready", texto: "Tarea pendiente" };
  return { clave: "libre", texto: "Esperando" };
}
const COLOR_ESTADO = { blocked: C.rojo, running: C.verde, ready: C.ambar };

function pintarSilla(g) {
  const o = g.userData.obj;
  const e = estadoAgente(o.perfil);
  const nombre = o.perfil ? (estado.agentes[o.perfil]?.titulo || o.perfil) : "Libre";
  const etiqueta = g.getObjectByName("etiqueta");
  etiqueta.material.map?.dispose();
  etiqueta.material.map = texturaTexto((ctx, w, h) => {
    ctx.fillStyle = o.perfil ? "#2a2420" : "rgba(42,36,32,.55)"; pildora(ctx, 4, 4, w - 8, h - 8, (h - 8) / 2);
    ctx.fillStyle = "#" + new THREE.Color(COLOR_ESTADO[e.clave] ?? (o.perfil ? 0xcbbca6 : 0x8a7f72)).getHexString();
    ctx.beginPath(); ctx.arc(46, h / 2, 14, 0, Math.PI * 2); ctx.fill();
    ctx.fillStyle = "#fff8ec"; ctx.font = "600 54px Bahnschrift, Segoe UI"; ctx.textBaseline = "middle";
    ctx.fillText((o.jefe ? "★ " : "") + nombre, 76, h / 2 + 2);
  }, 512, 128);
  etiqueta.material.needsUpdate = true;
  const aro = g.getObjectByName("aro");
  aro.material.color.setHex(COLOR_ESTADO[e.clave] ?? C.crema);
  aro.material.opacity = COLOR_ESTADO[e.clave] ? 0.9 : 0;
  g.userData.latido = e.clave === "running";
}

function pintarPantalla(g) {
  const monitor = g.getObjectByName("monitor");
  const total = { done: 0, running: 0, ready: 0, blocked: 0 };
  for (const a of Object.values(estado.agentes)) for (const [k, v] of Object.entries(a.cuenta || {})) {
    if (k === "todo") total.ready += v; else if (k in total) total[k] += v;
  }
  monitor.material.map?.dispose();
  monitor.material.map = texturaTexto((ctx, w, h) => {
    ctx.fillStyle = "#2a2420"; ctx.fillRect(0, 0, w, h);
    ctx.fillStyle = "#fff8ec"; ctx.font = "600 44px Bahnschrift, Segoe UI"; ctx.fillText("TABLERO DE HOY", 40, 70);
    ctx.fillStyle = "#cbbca6"; ctx.font = "28px Bahnschrift, Segoe UI";
    ctx.fillText(new Date().toLocaleTimeString("es-ES", { hour: "2-digit", minute: "2-digit" }), w - 120, 68);
    const filas = [["Hechas", total.done, "#f4e3be"], ["Trabajando", total.running, "#3fb67a"], ["Pendientes", total.ready, "#f2a93b"], ["Bloqueadas", total.blocked, "#e2483d"]];
    filas.forEach(([t, n, col], i) => {
      const x = 40 + i * 240;
      ctx.fillStyle = col; ctx.font = "bold 120px Bahnschrift, Segoe UI"; ctx.fillText(String(n), x, 250);
      ctx.fillStyle = "#cbbca6"; ctx.font = "30px Bahnschrift, Segoe UI"; ctx.fillText(t, x, 300);
    });
    ctx.fillStyle = "#fff8ec"; ctx.font = "26px Bahnschrift, Segoe UI";
    ctx.fillText("Agentes en Hermes: " + Object.keys(estado.agentes).filter((p) => p !== "default").length, 40, 390);
  }, 1024, 546);
  monitor.material.needsUpdate = true;
}

function repintarTodo() {
  for (const g of mallas.values()) {
    if (g.userData.obj.tipo === "silla") pintarSilla(g);
    if (g.userData.obj.tipo === "pantalla") pintarPantalla(g);
  }
  document.getElementById("num-puestos").textContent = sala.objetos.filter((o) => o.tipo === "silla" && o.perfil).length;
}

// ---------- Cámara orbital hecha a mano (arrastrar gira, rueda acerca) ----------
const orbita = { tita: 0.62, fi: 1.0, radio: 19, objetivo: new THREE.Vector3(0, 0.8, 0) };
const meta = { ...orbita, objetivo: orbita.objetivo.clone() };
function vistaGeneral() { Object.assign(meta, { tita: 0.62, fi: 1.0, radio: 19 }); meta.objetivo.set(0, 0.8, 0); }
function enfocar(g) {
  meta.objetivo.set(g.position.x, 1, g.position.z);
  meta.radio = 9; meta.fi = 0.95;
}
function actualizarCamara(dt) {
  const k = 1 - Math.exp(-dt * 6);
  orbita.tita += (meta.tita - orbita.tita) * k; orbita.fi += (meta.fi - orbita.fi) * k;
  orbita.radio += (meta.radio - orbita.radio) * k; orbita.objetivo.lerp(meta.objetivo, k);
  const { tita, fi, radio, objetivo } = orbita;
  camara.position.set(objetivo.x + radio * Math.sin(fi) * Math.sin(tita), objetivo.y + radio * Math.cos(fi), objetivo.z + radio * Math.sin(fi) * Math.cos(tita));
  camara.lookAt(objetivo);
}

// ---------- Ratón: seleccionar, arrastrar, girar ----------
const rayo = new THREE.Raycaster();
const puntero = new THREE.Vector2();
const planoSuelo = new THREE.Plane(new THREE.Vector3(0, 1, 0), 0);
let gesto = null; // { tipo: 'orbita'|'mover', x, y, movido, desfase }
let encima = null;

function tocado(ev) {
  puntero.set((ev.clientX / innerWidth) * 2 - 1, -(ev.clientY / innerHeight) * 2 + 1);
  rayo.setFromCamera(puntero, camara);
  const hits = rayo.intersectObjects([...mallas.values()], true);
  for (const h of hits) {
    const g = h.object.userData.raiz;
    if (!g) continue;
    if (!editando && g.userData.obj.tipo !== "silla") continue; // fuera de edición solo cuentan las sillas
    return g;
  }
  return null;
}
function puntoSuelo(ev) {
  puntero.set((ev.clientX / innerWidth) * 2 - 1, -(ev.clientY / innerHeight) * 2 + 1);
  rayo.setFromCamera(puntero, camara);
  return rayo.ray.intersectPlane(planoSuelo, new THREE.Vector3());
}

lienzo.addEventListener("pointerdown", (ev) => {
  try { lienzo.setPointerCapture(ev.pointerId); } catch { /* sin captura también funciona */ }
  const g = ev.button === 0 ? tocado(ev) : null;
  if (g && editando) {
    seleccionar(g);
    const p = puntoSuelo(ev);
    gesto = { tipo: "mover", g, desfase: p ? new THREE.Vector3(g.position.x - p.x, 0, g.position.z - p.z) : new THREE.Vector3() };
  } else {
    gesto = { tipo: "orbita", x: ev.clientX, y: ev.clientY, movido: 0, g };
  }
});
lienzo.addEventListener("pointermove", (ev) => {
  if (gesto?.tipo === "orbita") {
    const dx = ev.clientX - gesto.x, dy = ev.clientY - gesto.y;
    gesto.movido += Math.abs(dx) + Math.abs(dy); gesto.x = ev.clientX; gesto.y = ev.clientY;
    meta.tita -= dx * 0.006; meta.fi = THREE.MathUtils.clamp(meta.fi - dy * 0.005, 0.35, 1.38);
    return;
  }
  if (gesto?.tipo === "mover") {
    const p = puntoSuelo(ev); if (!p) return;
    const o = gesto.g.userData.obj;
    o.x = THREE.MathUtils.clamp(Math.round((p.x + gesto.desfase.x) / PASO) * PASO, -LIMITE, LIMITE);
    o.z = THREE.MathUtils.clamp(Math.round((p.z + gesto.desfase.z) / PASO) * PASO, -LIMITE, LIMITE);
    colocar(gesto.g); marcarCambios(); return;
  }
  const g = tocado(ev);
  if (g !== encima) { resaltar(encima, false); encima = g; resaltar(g, true); }
  lienzo.style.cursor = g ? "pointer" : "grab";
});
lienzo.addEventListener("pointerup", () => {
  if (gesto?.tipo === "orbita" && gesto.movido < 6) {
    if (gesto.g) { seleccionar(gesto.g); if (!editando) enfocar(gesto.g); }
    else if (!editando) { cerrarPanel(); }
    else seleccionar(null);
  }
  gesto = null;
});
lienzo.addEventListener("wheel", (ev) => { ev.preventDefault(); meta.radio = THREE.MathUtils.clamp(meta.radio * (1 + Math.sign(ev.deltaY) * 0.1), 6, 30); }, { passive: false });

function resaltar(g, si) {
  if (!g) return;
  g.traverse((m) => { if (m.isMesh && m.material.emissive && m.name !== "monitor") m.material.emissive.setHex(si ? 0x3a2a10 : 0x000000); });
  if (g === seleccionado && !si) resaltar(g, true);
}

// ---------- Panel lateral ----------
const panel = document.getElementById("panel");
const contenido = document.getElementById("panel-contenido");
const ESTADOS_ES = { done: "hechas", running: "trabajando", ready: "listas", todo: "por hacer", blocked: "bloqueadas", review: "en revisión", scheduled: "programadas", triage: "sin clasificar", archived: "archivadas" };
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

function seleccionar(g) {
  if (seleccionado && seleccionado !== g) { const viejo = seleccionado; seleccionado = null; resaltar(viejo, false); }
  seleccionado = g;
  if (!g) { cerrarPanel(); return; }
  resaltar(g, true);
  abrirPanel();
}
function cerrarPanel() {
  panel.hidden = true;
  if (seleccionado) { const g = seleccionado; seleccionado = null; resaltar(g, false); }
}
function abrirPanel() {
  const o = seleccionado.userData.obj;
  panel.hidden = false;
  if (editando) return panelEdicion(o);
  if (!o.perfil) {
    contenido.innerHTML = `<h2>Silla libre</h2><p class="rol">Todavía no hay ningún agente en esta silla. Entra en «Editar sala» para asignarle un perfil de Hermes.</p>`;
    return;
  }
  const a = estado.agentes[o.perfil];
  const e = estadoAgente(o.perfil);
  const chips = a ? Object.entries(a.cuenta).map(([k, v]) => `<span class="chip ${esc(k)}"><b>${Number(v)}</b>${esc(ESTADOS_ES[k] || k)}</span>`).join("") : "";
  const tareas = a?.recientes?.length
    ? `<ul class="tareas">${a.recientes.map((t) => `<li><span class="punto ${esc(t.estado)}"></span><div>${esc(t.titulo)}<small>${esc(t.id)} · ${esc(ESTADOS_ES[t.estado] || t.estado)}${t.fecha ? " · " + new Date(t.fecha * 1000).toLocaleString("es-ES", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" }) : ""}</small></div></li>`).join("")}</ul>`
    : `<p class="vacio">Sin tareas todavía.</p>`;
  contenido.innerHTML = `
    ${o.jefe ? '<span class="jefe">Jefa de la oficina</span>' : ""}
    <h2>${esc(a?.titulo || o.perfil)}</h2>
    <p class="rol">${esc(a?.rol || (a ? "" : "Este perfil no aparece en Hermes."))}</p>
    <h3>Estado · ${esc(e.texto)}</h3>
    <div class="chips">${chips || '<span class="vacio">Sin tareas.</span>'}</div>
    <h3>Últimas tareas</h3>${tareas}`;
}
function panelEdicion(o) {
  const nombres = { silla: "Silla", mesa: "Mesa", planta: "Planta", lampara: "Lámpara", estanteria: "Estantería", pantalla: "Pantalla" };
  let extra = "";
  if (o.tipo === "silla") {
    const ocupados = new Set(sala.objetos.filter((x) => x.tipo === "silla" && x.perfil && x !== o).map((x) => x.perfil));
    const opciones = Object.keys(estado.agentes).filter((p) => p !== "default" && !ocupados.has(p));
    if (o.perfil && !opciones.includes(o.perfil)) opciones.unshift(o.perfil);
    extra = `
      <label class="campo">Agente en esta silla
        <select id="sel-perfil"><option value="">Libre (sin agente)</option>${opciones.map((p) => `<option ${p === o.perfil ? "selected" : ""}>${esc(p)}</option>`).join("")}</select>
      </label>
      <label class="campo-check"><input type="checkbox" id="chk-jefe" ${o.jefe ? "checked" : ""}> Silla de la jefa (solo puede haber una)</label>`;
  }
  contenido.innerHTML = `<h2>${nombres[o.tipo]}</h2><p class="rol">Arrástrala por el suelo para moverla.</p>${extra}
    <div class="fila-botones"><button id="btn-girar">Girar 45°</button><button id="btn-borrar" class="peligro">Quitar</button></div>`;
  document.getElementById("btn-girar").onclick = () => girar(45);
  document.getElementById("btn-borrar").onclick = borrar;
  document.getElementById("sel-perfil")?.addEventListener("change", (ev) => { o.perfil = ev.target.value || null; refrescarSilla(o); });
  document.getElementById("chk-jefe")?.addEventListener("change", (ev) => {
    if (ev.target.checked) for (const x of sala.objetos) if (x.jefe && x !== o) { x.jefe = false; rehacer(x); }
    o.jefe = ev.target.checked; refrescarSilla(o);
  });
}
function refrescarSilla(o) {
  const g = rehacer(o); seleccionado = g; resaltar(g, true); marcarCambios(); repintarTodo();
}

// ---------- Edición ----------
const rejilla = new THREE.GridHelper(12, 48, 0x8f5d35, 0xb88a5c);
rejilla.position.y = 0.23; rejilla.material.transparent = true; rejilla.material.opacity = 0.35; rejilla.visible = false;
escena.add(rejilla);
const btnEditar = document.getElementById("btn-editar");
const barra = document.getElementById("barra-edicion");

function modoEdicion(si) {
  editando = si;
  btnEditar.textContent = si ? "Salir de edición" : "Editar sala";
  btnEditar.classList.toggle("activo", si);
  barra.hidden = !si; rejilla.visible = si;
  cerrarPanel();
  if (si) { meta.fi = 0.62; meta.radio = 20; meta.objetivo.set(0, 0, 0); } else vistaGeneral();
}
btnEditar.onclick = async () => {
  if (editando && cambiosSinGuardar && !(await preguntarGuardar())) return;
  modoEdicion(!editando);
};
document.getElementById("btn-vista").onclick = () => { cerrarPanel(); vistaGeneral(); };
document.getElementById("panel-cerrar").onclick = cerrarPanel;
document.getElementById("btn-guardar").onclick = guardar;
document.getElementById("btn-descartar").onclick = async () => { await cargarSala(); cambiosSinGuardar = false; avisar("Cambios descartados"); };
barra.querySelectorAll("[data-nuevo]").forEach((b) => b.onclick = () => anadir(b.dataset.nuevo));

function anadir(tipo) {
  const hueco = buscarHueco();
  const o = { id: tipo + "_" + Date.now().toString(36), tipo, x: hueco.x, z: hueco.z, rot: 0 };
  if (tipo === "silla") { o.perfil = null; o.jefe = false; }
  sala.objetos.push(o);
  seleccionar(crearObjeto(o)); marcarCambios(); repintarTodo();
}
function buscarHueco() {
  for (let r = 3.5; r <= 5.5; r += 1) for (let a = 0; a < 16; a++) {
    const x = Math.round((Math.cos(a / 16 * Math.PI * 2) * r) / PASO) * PASO, z = Math.round((Math.sin(a / 16 * Math.PI * 2) * r) / PASO) * PASO;
    if (sala.objetos.every((o) => Math.hypot(o.x - x, o.z - z) > 1)) return { x, z };
  }
  return { x: 0, z: 4 };
}
function girar(grados) {
  if (!seleccionado) return;
  const o = seleccionado.userData.obj; o.rot = (o.rot + grados + 360) % 360; colocar(seleccionado); marcarCambios();
}
function borrar() {
  if (!seleccionado) return;
  const o = seleccionado.userData.obj;
  sala.objetos = sala.objetos.filter((x) => x !== o);
  escena.remove(seleccionado); mallas.delete(o.id); seleccionado = null; cerrarPanel(); marcarCambios(); repintarTodo();
}
function marcarCambios() { cambiosSinGuardar = true; }

addEventListener("keydown", (ev) => {
  if (ev.target.closest("select, input")) return;
  const k = ev.key.toLowerCase();
  if (k === "escape") { cerrarPanel(); return; }
  if (k === "v") { cerrarPanel(); vistaGeneral(); }
  if (k === "e") btnEditar.click();
  if (!editando) return;
  if (k === "r") girar(ev.shiftKey ? -45 : 45);
  if (k === "delete" || k === "supr") borrar();
  if (k === "s" && ev.ctrlKey) { ev.preventDefault(); guardar(); }
});
addEventListener("beforeunload", (ev) => { if (cambiosSinGuardar) ev.preventDefault(); });

function preguntarGuardar() {
  return new Promise((ok) => {
    const aviso = document.getElementById("aviso");
    aviso.className = "aviso"; aviso.hidden = false;
    aviso.innerHTML = `Hay cambios sin guardar. <button id="a-g">Guardar</button> <button id="a-d">Descartar</button> <button id="a-c">Seguir editando</button>`;
    aviso.querySelector("#a-g").onclick = async () => { aviso.hidden = true; ok(await guardar()); };
    aviso.querySelector("#a-d").onclick = async () => { aviso.hidden = true; await cargarSala(); cambiosSinGuardar = false; ok(true); };
    aviso.querySelector("#a-c").onclick = () => { aviso.hidden = true; ok(false); };
  });
}

// ---------- Servidor ----------
async function api(ruta, opciones) {
  const r = await fetch(ruta, opciones);
  const datos = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(datos.error || `Error ${r.status}`);
  return datos;
}
async function cargarSala() {
  sala = await api("/api/sala");
  for (const g of mallas.values()) escena.remove(g);
  mallas.clear();
  sala.objetos.forEach(crearObjeto);
  document.getElementById("nombre-sala").textContent = sala.nombre;
  repintarTodo();
}
async function guardar() {
  try {
    await api("/api/sala", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(sala) });
    cambiosSinGuardar = false; avisar("Sala guardada"); return true;
  } catch (e) { avisar("No se pudo guardar: " + e.message, true); return false; }
}
async function cargarEstado() {
  try {
    estado = await api("/api/estado"); repintarTodo();
    if (seleccionado && !panel.hidden && !editando) abrirPanel();
  } catch (e) { avisar("No puedo leer Hermes: " + e.message, true); }
}
let temporizadorAviso;
function avisar(texto, error = false) {
  const a = document.getElementById("aviso");
  a.textContent = texto; a.className = "aviso" + (error ? " error" : ""); a.hidden = false;
  clearTimeout(temporizadorAviso); temporizadorAviso = setTimeout(() => (a.hidden = true), error ? 6000 : 2200);
}

// ---------- Bucle de dibujo ----------
function ajustar() {
  render.setSize(innerWidth, innerHeight, false);
  camara.aspect = innerWidth / innerHeight; camara.updateProjectionMatrix();
}
addEventListener("resize", ajustar);
const reloj = new THREE.Clock();
function dibujar() {
  const dt = Math.min(reloj.getDelta(), 0.05), t = reloj.elapsedTime;
  actualizarCamara(dt);
  paredFondo.visible = camara.position.z > -6.5;   // si la cámara está detrás de la pared, no la pintamos
  paredIzq.visible = camara.position.x > -6.5;
  for (const f of animables) f(t, dt);
  for (const g of mallas.values()) if (g.userData.obj.tipo === "pantalla") {
    // Pantalla de pared: se esconde si la cámara la mira por detrás (salvo editando, para poder moverla)
    const frente = new THREE.Vector3(Math.sin(g.rotation.y), 0, Math.cos(g.rotation.y));
    g.visible = editando || camara.position.clone().sub(g.position).dot(frente) > 0;
  }
  for (const g of mallas.values()) if (g.userData.latido) {
    const aro = g.getObjectByName("aro"); aro.material.opacity = 0.5 + Math.sin(t * 4) * 0.4; aro.scale.setScalar(1 + Math.sin(t * 4) * 0.06);
  }
  render.render(escena, camara);
  requestAnimationFrame(dibujar);
}

(async function iniciar() {
  ajustar();
  try { await cargarSala(); } catch (e) { sala = { nombre: "Oficina", objetos: [] }; avisar("No puedo cargar la sala: " + e.message, true); }
  decorado();
  dibujar();
  cargarEstado();
  setInterval(cargarEstado, 30000);
  setInterval(() => fetch("/api/ping").catch(() => {}), 15000);
})();
