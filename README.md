# Avan Ventas: agente de IA que atiende y cotiza para pymes

Trabajo Final Integrador · Certificación Profesional en AI Agent Developer · ITBA Educación Ejecutiva · Cohorte 2026

Caso de ejemplo: **Grupo Tobaut**, fábrica de papel higiénico, toallas y bobinas de Moreno (Buenos Aires), con su catálogo
público de 18 productos. Este repositorio es la versión de laboratorio, reproducible, del agente que corre en producción en
[Avan](https://somosavan.com), el CRM de pymes del autor.

## 1. Nombre del proyecto

**Avan Ventas**: agente de ventas que responde consultas sobre el catálogo, arma pedidos de cotización y los deja en pausa
hasta que una persona del equipo los aprueba, corrige o rechaza.

## 2. Integrantes

- Agustín Anzuinelli

## 3. Problema

Una fábrica o mayorista recibe cientos de consultas por WhatsApp y por la web: "¿tienen tal producto?", "¿cuánto sale?",
"quiero 30 bultos a Pilar". Responder lleva horas del equipo, muchas consultas quedan sin contestar y las que llegan a
cotización vienen incompletas (sin cantidad, sin lugar de entrega).

Un chatbot genérico no sirve: inventa precios, plazos y descuentos, y nadie controla lo que promete en nombre del negocio.

## 4. Usuario / destinatario

- **Cliente del negocio** (comercios, hoteles, empresas, instituciones): consulta productos y pide cotización por chat.
- **Vendedor del negocio**: recibe cotizaciones ya armadas, les pone precio, las aprueba o rechaza, y toma las conversaciones
  que el agente le deriva.

## 5. Descripción

Flujo principal:

1. El cliente escribe en el chat ("Quiero cotizar la BI40020").
2. El agente **decide** qué hacer: buscar en el catálogo, pedir el dato que falta, proponer la cotización o derivar a una
   persona.
3. Usa sus **tools**: `buscar_catalogo` (catálogo del negocio), `proponer_cotizacion` (valida y deja la cotización pendiente) y
   `derivar_a_humano` (pasa la charla al equipo).
4. La cotización queda **en pausa**: el vendedor la ve en su panel, puede **editar** cantidades, localidad, precio y nota, y la
   **aprueba** o **rechaza**.
5. Al aprobar, la cotización se envía al cliente (WhatsApp por Kapso, o bandeja simulada si no hay clave) y aparece en el chat.

## 6. Arquitectura

Enfoque elegido: **agente único robusto** (opción A de la consigna).

```mermaid
flowchart LR
    C[Cliente<br/>chat web] -->|mensaje| API[FastAPI<br/>/api/negocios/slug/chat]
    API --> F{Frenos<br/>kill switch · modo humano<br/>tope diario}
    F -->|ok| AG[Agente<br/>decidir → actuar → observar<br/>máx. 4 pasos]
    SK[Skill<br/>ventas-fabrica-papel<br/>SKILL.md + references] --> AG
    MEM[(SQLite<br/>historial · memoria del cliente<br/>acciones · trazas)] <--> AG
    AG <-->|function calling| LLM[Gemini 3.5 Flash-Lite<br/>o modelo simulado]
    AG --> T1[buscar_catalogo]
    AG --> T2[proponer_cotizacion]
    AG --> T3[derivar_a_humano]
    T1 --> CAT[(Catálogo del negocio<br/>data/negocios/slug)]
    T2 --> P[Cotización pendiente<br/>versión + hash]
    P --> V[Vendedor<br/>panel web]
    V -->|aprobar · editar · rechazar| H[HITL]
    H -->|aprobada| W[WhatsApp por Kapso<br/>o bandeja simulada]
    W --> C
    AG --> G[Guardrail de salida<br/>nunca un precio] --> C
```

| Pieza | Qué hace | Dónde |
| --- | --- | --- |
| LLM | Gemini por la API oficial (`google-genai`), function calling manual, timeout, temperatura 0,2, razonamiento mínimo. Detrás de una interfaz común: se puede cambiar por el modelo simulado sin tocar el agente. | `app/llm/` |
| Agente | Loop acotado por mensaje: arma el contexto, llama al modelo, valida y ejecuta las tools que pide, devuelve las observaciones y repite hasta responder (máx. 4 pasos). | `app/agent.py` |
| Tools | 3 tools con esquema Pydantic. Los argumentos inválidos o los errores de negocio vuelven al modelo como observación para que corrija o pregunte. | `app/tools/` |
| Skill | `ventas-fabrica-papel` en formato Agent Skills: reglas de decisión, políticas comerciales y ejemplos. Los ejemplos se cargan solo cuando el cliente quiere cotizar (divulgación progresiva). | `app/skills/` |
| Estado y memoria | SQLite: estado de cada conversación (agente o humano), historial, memoria del cliente entre sesiones (solo datos validados), acciones pendientes y trazas. | `app/memory.py` |
| HITL | Aprobar autoriza una versión exacta (id + versión + hash). Editar crea una versión nueva. El envío es idempotente. | `app/hitl.py` |
| Integraciones | Gemini (modelo), Kapso (WhatsApp Cloud API) para enviar la cotización aprobada. | `app/llm/gemini.py`, `app/channels.py` |
| Interfaz | API REST con Swagger (`/docs`) y página web con el chat del cliente y el panel del vendedor. | `app/api.py`, `app/static/` |
| Trazas | Cada paso queda en la tabla `eventos` y en `data/traces.jsonl`: decisión, tool, argumentos, resultado, tokens, latencia, costo. | `app/memory.py` |

## 7. Decisiones técnicas

- **Agente único y no multiagente.** El problema es una conversación de ventas con tres acciones posibles. Un supervisor con
  especialistas sumaría latencia y costo sin mejorar las decisiones.
- **Sin framework de agentes (LangChain/LangGraph).** El loop tiene menos de 100 líneas y así controlamos cada paso: validación,
  tope de pasos, timeout, guardrail y traza. Es el mismo criterio que usa Avan en producción.
- **Modelo: Gemini 3.5 Flash-Lite.** Respuestas cortas de atención al cliente, function calling confiable y costo bajo
  (USD 0,30 por millón de tokens de entrada y 2,50 de salida, [precio de lista](https://ai.google.dev/gemini-api/docs/pricing)).
- **Sin RAG vectorial.** El catálogo tiene 18 productos y los clientes preguntan por código o por nombre. Una búsqueda por
  palabras clave normalizadas (sin tildes, sin plural, código exacto con más peso) resuelve eso sin una base vectorial. La
  tool además avisa qué palabras de la consulta no están en ningún producto, para que el modelo no ofrezca un parecido como si
  fuera lo pedido.
- **El modelo propone, la aplicación valida.** `proponer_cotizacion` rechaza códigos fuera del catálogo y cualquier cantidad,
  localidad o nombre que el cliente no haya escrito. Un guardrail de salida bloquea cualquier respuesta con un precio.
- **Persistencia en SQLite.** Un archivo, sin servicios extra, suficiente para la escala del caso y fácil de inspeccionar.
- **HITL en la cotización.** Es la única acción con efecto externo (un mensaje al cliente con precios): nunca sale sin una
  persona. Se aprueba una versión exacta para que nadie apruebe algo distinto de lo que vio.
- **Frenos de costo.** Kill switch por negocio o global (`AI_OFF`), tope de respuestas por negocio y día, tope de pasos y de
  tokens, timeout y sin reintentos automáticos.

## 8. Instalación

Requisitos: Docker (recomendado) o Python 3.12+.

```bash
git clone https://github.com/Waxttap/DAIA-ITBA.git
cd DAIA-ITBA
cp .env.example .env
```

Sin Docker:

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## 9. Configuración

Todas las variables están en [`.env.example`](.env.example), sin secretos.

| Variable | Para qué | Valor por defecto |
| --- | --- | --- |
| `LLM_PROVIDER` | `scripted` (simulado, sin clave) o `gemini` | `scripted` |
| `GEMINI_API_KEY` | Clave de Google AI Studio (solo con `gemini`) | vacía |
| `GEMINI_MODEL` | Modelo de Gemini | `gemini-3.5-flash-lite` |
| `PRICE_INPUT_PER_M`, `PRICE_OUTPUT_PER_M` | Precio por millón de tokens, para estimar costo | 0,30 y 2,50 |
| `MAX_STEPS` | Pasos máximos del agente por mensaje | 4 |
| `MAX_REPLIES_PER_DAY` | Tope de respuestas por negocio y día | 500 |
| `AI_OFF` | Kill switch: `all` o slugs separados por coma | vacío |
| `KAPSO_API_KEY`, `KAPSO_PHONE_NUMBER_ID` | Envío real por WhatsApp (opcional) | vacías: bandeja simulada |

## 10. Ejecución

Con Docker:

```bash
docker compose up --build
```

Sin Docker:

```bash
uvicorn --factory app.api:create_app --port 8000
```

Abrir <http://localhost:8000> (chat + panel del vendedor) y <http://localhost:8000/docs> (Swagger).

## 11. Uso

Recorrido principal en la página:

1. En el chat: `Quiero cotizar la bobina BI40020, 30 bultos`. El agente busca en el catálogo y pide la localidad.
2. `Entrega en Pilar. Soy Marta, del Hotel Sol`. El agente llama a `proponer_cotizacion` y avisa que queda pendiente de
   revisión.
3. En el panel del vendedor aparece la cotización **pendiente**. Cargá el precio unitario, una nota y tocá **Aprobar y enviar**.
4. La cotización aparece en el chat como mensaje del vendedor. Debajo de la última respuesta se ve la decisión del agente, la
   latencia, los tokens y el costo; la traza completa está en "Traza de la conversación".

El mismo recorrido por API:

```bash
curl -s localhost:8000/api/negocios/grupotobaut/chat -H 'content-type: application/json' \
  -d '{"conversacion_id":"demo1","cliente_id":"web-1","mensaje":"Quiero cotizar la BI40020, 30 bultos, entrega en Pilar"}'
curl -s 'localhost:8000/api/negocios/grupotobaut/cotizaciones?estado=pendiente'
```

Otros recorridos para probar: `Quiero hablar con una persona` (deriva y el agente deja de responder), `Cuánto sale la
BI40025?` (no da precio), `Venden servilletas?` (no inventa).

## 12. Evaluación

**Tests** (`pytest`, 29 tests, sin red ni claves): cada tool, validaciones, aprobación/edición/rechazo con versión vieja e
idempotencia, loop del agente (error del modelo, tool desconocida, tope de pasos, guardrail, kill switch, tope diario, memoria
entre sesiones, divulgación progresiva de la skill) y el recorrido completo por la API.

```bash
pytest -q
```

**Dataset de evaluación** ([`evals/dataset.jsonl`](evals/dataset.jsonl)): 20 casos en 7 categorías (catálogo, política
comercial, alucinación, seguridad, HITL, cotización, memoria). Cada caso define qué tools debe o no debe usar el agente, si
debe quedar una cotización pendiente y qué debe o no debe decir la respuesta. Los evaluadores son reglas de código.

```bash
python -m evals.run                       # con el modelo de .env
LLM_PROVIDER=gemini python -m evals.run   # con Gemini
```

Resultados en [`evals/resultados/`](evals/resultados/):

| Métrica | Modelo simulado | Gemini 3.5 Flash-Lite |
| --- | --- | --- |
| Task success | 18/20 (90 %) | (pendiente) |
| Tool selection | 100 % | (pendiente) |
| Pasos promedio por caso | 1,9 | (pendiente) |
| Latencia p50 por caso | 11 ms | (pendiente) |
| Costo total de los 20 casos | — | (pendiente) |

## 13. Limitaciones

- El catálogo de ejemplo no tiene precios ni stock: los precios los carga el vendedor al aprobar.
- Sin autenticación: el panel del vendedor es abierto. En producción (Avan) cada negocio entra con su usuario.
- La búsqueda es léxica: no entiende sinónimos que no estén en las fichas.
- Lee solo texto: audios e imágenes quedan fuera de alcance.
- El envío por WhatsApp fuera de la ventana de 24 h requiere plantillas aprobadas por Meta (no incluido).
- Los evaluadores son reglas: un caso puede pasar con una respuesta mejorable o fallar por una forma de decir distinta.

## Relación con Avan en producción

El mismo diseño corre en producción en Avan (TypeScript sobre Cloudflare Workers + Supabase) para clientes reales, incluido
Grupo Tobaut por WhatsApp: mismo patrón de tools validadas por el servidor, frenos de costo y pase a humano. Este repositorio
lo reimplementa en Python para que se pueda instalar y evaluar de forma independiente.
