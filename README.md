# Orquestador de agentes

**EN** · A Python orchestrator that hands a job to AI agents, sends the result to an auditor and waits for human approval. It runs on top of [Hermes Agent](https://github.com/NousResearch/hermes-agent) by Nous Research, which provides the agents and the Kanban board. Everything in this repo sits on top of it.

**ES** · Orquestador en Python que reparte un encargo entre agentes de IA, hace que un auditor lo revise y espera la aprobación de una persona. Funciona sobre Hermes Agent, de Nous Research, que pone los agentes y el tablero Kanban.

```
n8n ──> puente ──> orquestador ──> agente ──> auditor ──> aprobación humana
                        ^                        │
                        └── cambios (máx. 3) ────┘
```

| Carpeta | Qué hace |
|---|---|
| `orquestador/` | Valida la orden, crea las tareas, corrige hasta 3 vueltas y lo registra todo |
| `puente_n8n/` | API local para n8n: solo escucha en `127.0.0.1`, exige token y tiene una lista cerrada de acciones |
| `oficina_3d/` | Sala 3D con three.js que muestra el estado de cada agente, en solo lectura |

## Usar
Hace falta Windows, Python 3 y Hermes Agent con dos perfiles: `redactor` y `auditor`.

1. Crea la carpeta `trabajo/` en la raíz, o indica otra con la variable `OFICINA_DIR`.
2. Copia `orquestador/ordenes/ejemplo.json.txt` como `ejemplo.json`.
3. `python -I orquestador/orquestador.py --validar` y, si está bien, sin `--validar`.
4. Sala 3D: `pythonw oficina_3d/servidor.pyw`.

## Estado
Experimental: es mi montaje personal, adaptado para publicarlo sin mis datos ni mis encargos. Desarrollado con ayuda de IA (Claude Code).

three.js se incluye en `oficina_3d/web/vendor` con su licencia MIT.
