# FinTrack v0.2.0

Dashboard financiero local con **Streamlit**, **FastAPI** y el motor de procesamiento existente. Recupera notificaciones bancarias de Gmail en modo de solo lectura. No representa el saldo bancario disponible ni todos los ingresos o gastos de una cuenta.

## Ejecutar

Requisitos: Linux, Python 3.13, entorno `.venv` y configuración OAuth existente. No se requiere base de datos.

```bash
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m pip check
```

Terminal 1 — backend, **un solo proceso/worker**:

```bash
source .venv/bin/activate
python -m uvicorn api.main:app --host 127.0.0.1 --port 8000
```

Terminal 2 — frontend:

```bash
source .venv/bin/activate
python -m streamlit run app.py --server.address=127.0.0.1 --server.port=8501
```

- Dashboard: http://127.0.0.1:8501
- Backend: http://127.0.0.1:8000/health
- Swagger: http://127.0.0.1:8000/docs
- ReDoc: http://127.0.0.1:8000/redoc

Detener cada terminal con `Ctrl+C`. Los movimientos se pierden al detener el backend. No usar `--workers` con más de un worker, no publicar los puertos ni escuchar en `0.0.0.0`. No se incluye autenticación interna: es un prototipo para una sola persona en su equipo local.

## Uso y validación manual

1. Iniciar ambos procesos y abrir el dashboard. Antes de sincronizar debe aparecer una invitación a conectar, sin tarjetas monetarias en cero.
2. Pulsar **Conectar Gmail** y completar OAuth en el navegador. No se abre OAuth al importar módulos, iniciar FastAPI o abrir la pantalla.
3. Seleccionar la etiqueta configurada en `PICHINCHA_LABEL`. Solo esa etiqueta tiene extractor compatible. Guayaquil, Valle y otros bancos no están implementados.
4. Pulsar **Sincronizar movimientos**. Esperar el resultado; la descarga completa puede tardar varios minutos. Ante un timeout, usar **Actualizar estado** antes de repetir la operación.
5. Comprobar el estado completo/parcial/fallido, etiqueta mostrada y fecha de los datos. Una recuperación parcial o fallida no reemplaza un conjunto anterior. Si la primera sincronización es parcial, los datos disponibles se muestran con advertencia.
6. Buscar un comercio o referencia, combinar dirección, operación, cuenta, fechas y montos. Comprobar que las métricas y gráficos cambian junto con los resultados.
7. Cambiar entre 10, 25, 50 y 100 filas y recorrer primera/anterior/siguiente/última página. Estas acciones no descargan mensajes de Gmail.
8. Seleccionar un movimiento en el expander de detalle. Las horas desconocidas aparecen como `—` o `No disponible`.
9. Revisar **Calidad de la información** y los diagnósticos seguros. Ante errores técnicos, revisar las categorías y volver a sincronizar explícitamente cuando corresponda.
10. Comparar las cifras reales con la validación anterior teniendo en cuenta que ahora se consulta la etiqueta completa. Los resultados históricos de 50 correos no están codificados como expectativas financieras.

## Arquitectura

```mermaid
flowchart LR
    U[Usuario] --> S[Streamlit]
    S -->|HTTP local| A[FastAPI /api/v1]
    A -->|Sincronización explícita| T[TransactionService]
    T --> G[GmailService y reintentos]
    G --> R[Gmail API: solo lectura]
    T --> P[Filter / Cleaner / Parser / Normalizer]
    T --> M[TransactionStore en memoria]
    A -->|Consultar / buscar / filtrar| M
```

- `api/`: aplicación, dependencias inyectables, routers y contratos Pydantic.
- `services/transaction_service.py`: flujo financiero existente; acepta `max_results=None`.
- `services/gmail_errors.py`: clasificación segura y política de reintentos de lecturas.
- `services/transaction_store.py`: instantáneas independientes, publicación atómica, versión UUID y bloqueo de operaciones Gmail.
- `services/transaction_query.py`: búsqueda, filtros, ordenamiento, paginación y agregados puros sobre memoria.
- `ui/api_client.py`: único punto HTTP del frontend, URL local y timeouts definidos.
- `ui/components/`: encabezado, barra lateral, filtros, métricas, gráficos y tabla/detalle.
- `app.py`: composición de una página y estado por sesión; sin caché financiera global.

El frontend no importa GmailService, TransactionParser ni TransactionNormalizer. La API reutiliza TransactionService y TransactionNormalizer para extracción y totales, sin modificar la clasificación ni las fórmulas financieras.

## API REST

| Método | Ruta | Función |
|---|---|---|
| GET | `/health` | Disponibilidad y versión |
| GET | `/api/v1/status` | Conexión, sincronización y bancos compatibles |
| GET | `/docs` | Swagger |
| GET | `/redoc` | ReDoc |
| POST | `/api/v1/gmail/connect` | OAuth explícito; enviar JSON `{}` |
| GET | `/api/v1/gmail/profile` | Perfil básico ya obtenido, sin tokens |
| GET | `/api/v1/gmail/labels` | Etiquetas y señal de compatibilidad |
| GET | `/api/v1/gmail/status` | Estado de conexión |
| POST | `/api/v1/transactions/sync` | Recuperación completa explícita de la etiqueta |
| GET | `/api/v1/transactions/sync/status` | Estado, progreso y último intento |
| POST | `/api/v1/transactions/sync/cancel` | Solicitar cancelación cooperativa |
| GET | `/api/v1/transactions` | Movimientos paginados |
| GET | `/api/v1/transactions/filter` | Filtros combinables |
| GET | `/api/v1/transactions/search` | Búsqueda y filtros combinables |
| GET | `/api/v1/transactions/summary` | Totales sobre todas las coincidencias |
| GET | `/api/v1/transactions/statistics` | Estadísticas del conjunto almacenado |
| GET | `/api/v1/transactions/analytics` | Agregados sobre todas las coincidencias |
| GET | `/api/v1/transactions/diagnostics` | Diagnósticos sanitizados y contadores |
| GET | `/api/v1/transactions/{email_id}` | Detalle de un movimiento |

Las rutas estáticas se declaran antes del detalle dinámico. Los montos `Decimal` se serializan como **cadenas**. Los gráficos convierten a números únicamente para dibujar; los cálculos, totales y la tabla mantienen precisión decimal.

### Ejemplos

Conectar y sincronizar (estos comandos sí requieren Gmail real; no se ejecutan en las pruebas):

```bash
curl -X POST http://127.0.0.1:8000/api/v1/gmail/connect \
  -H 'Content-Type: application/json' -d '{}'

curl -X POST http://127.0.0.1:8000/api/v1/transactions/sync \
  -H 'Content-Type: application/json' \
  -d '{"label_name":"PICHINCHA TRANSACCIONES"}'

curl 'http://127.0.0.1:8000/api/v1/transactions?page=2&page_size=25'
curl 'http://127.0.0.1:8000/api/v1/transactions/filter?direction=SALIDA&operation_type=PAGO_TARJETA&min_amount=5'
curl 'http://127.0.0.1:8000/api/v1/transactions/search?q=cafe&date_from=2026-12-01&page_size=25'
curl 'http://127.0.0.1:8000/api/v1/transactions/analytics?group_by=month'
```

Ejemplo de consulta válida sin coincidencias, después de sincronizar:

```json
{
  "data": [],
  "pagination": {
    "page": 1, "page_size": 25, "total_items": 0,
    "total_pages": 0, "has_next": false, "has_previous": false
  },
  "summary": {
    "total_transactions": 0, "valid_transactions": 0,
    "review_transactions": 0, "excluded_from_totals": 0,
    "income": "0.00", "outgoing": "0.00", "internal": "0.00",
    "outgoing_not_known_as_internal": "0.00", "card_payments": "0.00",
    "notified_difference": "0.00"
  },
  "version": "identificador-del-conjunto"
}
```

Una consulta **antes** de sincronizar devuelve HTTP 409, no un falso resumen en cero:

```json
{"error":{"code":"NO_DATA","message":"Todavía no hay una sincronización disponible."}}
```

Otros códigos: 401 autorización, 404 etiqueta/movimiento inexistente, 409 operación en progreso o versión obsoleta, 422 parámetros no válidos/etiqueta incompatible, 502 error de recuperación. Los errores no incluyen respuestas originales de Google ni valores privados de validación.

### Búsqueda, filtros y ordenamiento

Parámetros compartidos por consulta, búsqueda, filtros, resumen y analítica:

- `q`: palabras normalizadas sin distinción de mayúsculas o acentos; **todas** deben coincidir parcialmente en el conjunto de campos buscables.
- `bank`, `direction`, `transaction_type`, `operation_type`, `account_relationship`, `currency`, `extraction_status`, `payment_method`, `origin_account`, `destination_account`: coincidencia normalizada exacta.
- `merchant`: coincidencia parcial normalizada.
- `date_from`, `date_to`: fechas ISO, rango inclusivo.
- `min_amount`, `max_amount`: decimales finitos no negativos, rango inclusivo.
- `sort_by`: `transaction_date`, `amount`, `bank`, `description`, `merchant`, `transaction_type`.
- `sort_order`: `asc` o `desc`. Por defecto cronológico descendente, con la regla de hora existente y desempate estable por ID.
- `page >= 1`, `1 <= page_size <= 100`; nunca limitan el total almacenado.
- `group_by`: `day`, `week` (lunes) o `month` para analítica.
- `version`: opcional; si cambió el conjunto, devuelve 409 `DATA_CHANGED`. El frontend lo utiliza para evitar mezclar páginas de sincronizaciones distintas.

Se busca descripción, banco, comercio, referencia, cuentas enmascaradas, tarjeta enmascarada, tipo, operación y banco destino. Nunca cuerpos originales. Filtros y búsqueda se aplican **antes** de ordenar/paginar. El resumen y los gráficos consideran todas las coincidencias, no solo las filas visibles.

## Recuperación completa y confiabilidad

Hay tres paginaciones diferentes:

1. Gmail devuelve hasta **500 identificadores por solicitud**. `get_messages_by_label(..., max_results=None)` sigue `nextPageToken` hasta terminar. Un token repetido aborta de forma controlada.
2. TransactionService procesa todos los identificadores y normaliza el resultado. Los scripts que solicitan explícitamente 50 mantienen su comportamiento. También se aceptan límites positivos superiores a 500.
3. FastAPI pagina el conjunto en memoria; Streamlit pide únicamente la página visible. Ninguna búsqueda, cambio de filtros o de página invoca Gmail.

Los 21 errores de recuperación históricos no permiten identificar una causa porque antes se descartaban los códigos HTTP. No se asume que fueran cuota. Ahora cada lectura de Gmail pasa por una política común:

- Máximo **4 intentos** (tres reintentos).
- Backoff exponencial de 1, 2 y 4 segundos más jitter.
- Reintentos para 429, 500, 502, 503, 504 y 403 solo con `rateLimitExceeded`/`userRateLimitExceeded`.
- Reintentos acotados para errores de transporte/red, con timeout de socket de 15 segundos por intento.
- Respeto de `Retry-After` numérico o fecha HTTP. Si requiere más de 60 segundos, la operación termina sin reintentar antes de tiempo; se puede sincronizar posteriormente.
- Google Auth sigue gestionando la renovación de tokens. Un error permanente de autorización o renovación interrumpe la consulta; no se repite OAuth automáticamente.
- Los contadores conservan etapa y categoría segura, por ejemplo `METADATOS:HTTP_503:SERVIDOR`.

Un bloqueo no espera: rechaza operaciones simultáneas de conexión, etiquetas o sincronización con HTTP 409. Las consultas en memoria pueden continuar durante la sincronización.

Estados: `not_synced`, `syncing`, `cancelling`, `cancelled`, `complete`, `partial`, `failed`. `dataset_state` describe los datos visibles y `last_attempt` el intento más reciente. Una sincronización con errores técnicos se marca parcial aunque haya extraído algunas transacciones. Si falla la enumeración de páginas o la autorización, no se publica un resultado truncado. Una primera sincronización parcial es visible como parcial; si ya hay un conjunto anterior, se conserva íntegro y se informa que el intento no se publicó.

Los gráficos monetarios incluyen solo extracciones OK, USD y dirección conocida. La actividad cuenta todos los movimientos filtrados. La distribución saliente es excluyente: internas, tarjeta, otras transferencias y otras operaciones. Tarjetas e internas no se suman de nuevo al total saliente.

## Privacidad y límites

- Credenciales y tokens permanecen en su ubicación existente e ignorados por Git; no se consultan en las pruebas.
- El store guarda transacciones normalizadas, estadísticas, resumen, diagnósticos seguros y metadatos de sincronización. No conserva RAW, HTML ni OTP.
- La sanitización existente sigue ocultando asuntos/remitentes inseguros. El filtro de seguridad no garantiza detectar todos los posibles correos de autenticación.
- No hay CORS abierto. Se validan hosts locales y origen/JSON en solicitudes de modificación. Las respuestas usan `Cache-Control: no-store`; los logs de acceso omiten query strings.
- Streamlit conserva solo datos de la sesión y no usa caché financiera global. Los reruns no reconectan ni sincronizan por sí solos.
- Se conservan las cuentas propias configuradas y los formatos A/B/C. No se añadieron extractores ni cuentas de terceros.
- Una sola cuenta local, un backend y un worker. Sin persistencia ni tareas distribuidas. RAM y tiempo de sincronización crecen con el volumen de la etiqueta.
- Ante un timeout del frontend, el backend puede seguir trabajando. Usar **Actualizar estado**; no iniciar consultas repetidas.

## Pruebas

```bash
source .venv/bin/activate
python -m pytest -v
python -m pip check
python -m compileall -q api services ui models processors app.py tests
```

Las pruebas usan datos sintéticos, Mock, TestClient y Streamlit AppTest. No consultan Gmail real. `TestClient` usa uvloop (incluido en `uvicorn[standard]` en Linux) porque el entorno restringido de desarrollo bloquea sockets locales de asyncio. Hay un aviso de deprecación de Starlette por su compatibilidad con httpx; no se añadió httpx2, que no es necesario para esta versión.

Se conservaron los casos previos; únicamente se actualizaron las expectativas del límite: `None` y valores superiores a 500 ahora son válidos. La validación de ceros, negativos, booleanos, textos y valores fraccionarios permanece.

Dependencias principales verificadas con Python 3.13: FastAPI 0.165.0, Uvicorn 0.55.0, Streamlit 1.68.0, Plotly 7.2.0, pandas 3.1.2, httpx 0.29.0 y Pydantic 2.14.4. `requirements.txt` conserva las dependencias anteriores y añade las faltantes. La instalación en el entorno de desarrollo se completó con wheels de la caché local debido al bloqueo DNS de PyPI.

La sincronización real con Gmail y la inspección visual en un navegador local deben validarse manualmente. El entorno de ejecución del desarrollo impide abrir puertos locales; TestClient y AppTest validan endpoints e interacciones sin servidor de red.

Referencias técnicas: [errores y reintentos de Gmail](https://developers.google.com/workspace/gmail/api/guides/handle-errors), [modelos de parámetros FastAPI](https://fastapi.tiangolo.com/tutorial/query-param-models/), [Streamlit AppTest](https://docs.streamlit.io/develop/api-reference/app-testing/st.testing.v1.apptest).

## Inventario de cambios v0.2.0

Archivos creados:

- `.streamlit/config.toml` y `app.py`.
- `api/__init__.py`, `api/main.py`, `api/dependencies.py`.
- `api/routers/__init__.py`, `api/routers/gmail.py`, `api/routers/transactions.py`.
- `api/schemas/__init__.py`, `api/schemas/transaction.py`, `api/schemas/responses.py`.
- `services/gmail_errors.py`, `services/transaction_store.py`, `services/transaction_query.py`.
- `ui/api_client.py`, `ui/styles.py`, `ui/utils.py`.
- `ui/components/__init__.py`, `header.py`, `sidebar.py`, `metrics.py`, `charts.py`, `filters.py`, `transaction_table.py`.
- `tests/__init__.py`, `tests/web_fixtures.py`, `tests/test_gmail_recovery.py`, `tests/test_transaction_store.py`, `tests/test_api.py`, `tests/test_api_client.py`, `tests/test_streamlit_app.py`.

Archivos modificados:

- `services/gmail_service.py`: recuperación por páginas y ejecución de lecturas con reintentos.
- `services/transaction_service.py`: recuperación ilimitada opcional y errores seguros con interrupción por autorización.
- `tests/test_transaction_service.py`: expectativas del límite total actualizadas a la nueva especificación.
- `requirements.txt`: dependencias web y extras de Uvicorn, conservando las anteriores.
- `README.md`: instalación, arquitectura, endpoints, ejemplos, decisiones y validación manual.

Resumen: 31 archivos creados y 5 modificados. El motor de clasificación, los modelos financieros existentes, la configuración de cuentas propias y los scripts previos se conservaron. No se crearon commits ni despliegues.

### Resultado de validación de la entrega

Validación repetida el 3 de diciembre de 2026 con el entorno virtual existente:

- `python -m pytest -v`: **166 aprobadas, 0 fallidas**, en 24,99 segundos.
- `python -m pip check`: **No broken requirements found**.
- `python -m compileall -q api services ui models processors app.py tests`: finalizó correctamente.
- Las 104 pruebas anteriores siguen cubiertas, con las expectativas de límites adaptadas; se añadieron 62 casos.
- Un aviso de deprecación de Starlette/httpx, sin fallos.
- AppTest verificó estados sin conexión, sin datos, con datos, sincronización parcial, conexión y sincronización explícitas, paginación, búsqueda, limpieza de filtros, gráficos y detalle.
- No se ejecutó una sincronización real con Gmail ni se verificó visualmente la aplicación en un navegador con puertos abiertos.


## Diagnóstico y optimización de la sincronización

La implementación anterior bloqueaba Streamlit hasta recibir la respuesta completa de un POST con timeout de 3.600 segundos. No exponía avance de la enumeración, descargas ni reintentos. Gmail procesaba secuencialmente metadatos y luego RAW para cada candidato, utilizando el timeout predeterminado del cliente (60 segundos) y hasta cuatro intentos por lectura. Tras agotar intentos se continuaba con todos los demás mensajes, acumulando esperas. No existía reutilización entre sincronizaciones.

Esto explica mecanismos capaces de producir una espera muy larga, pero no identifica la causa de un intento real concreto: no se inspeccionaron correos ni credenciales, ni fue posible consultar el backend local del usuario durante el análisis. No se atribuye el incidente a cuota sin evidencia.

Cambios implementados:

- Streamlit inicia `POST /api/v1/transactions/sync?background=true`; recibe HTTP 202 sin esperar el procesamiento. El POST sin ese parámetro conserva compatibilidad síncrona.
- Una única tarea local procesa la etiqueta. `GET /api/v1/transactions/sync/status` expone etapa, correos enumerados/procesados, resultados reutilizados, peticiones, reintentos, errores y tiempo transcurrido. No incluye identificadores ni encabezados en el progreso.
- Un fragmento Streamlit consulta el estado cada dos segundos mientras hay actividad. No inicia nuevas sincronizaciones.
- `POST /api/v1/transactions/sync/cancel` solicita cancelar. La espera de backoff se interrumpe inmediatamente; una petición ya en curso debe terminar o agotar su timeout. Cancelar conserva los datos publicados anteriormente.
- Timeout del transporte Gmail de 15 segundos por intento. El timeout de socket no es un límite absoluto de toda la operación (por ejemplo, resolución DNS y renovación de autorización tienen sus propios tiempos).
- Tres fallos consecutivos de recuperación HTTP/red después de agotar sus reintentos interrumpen la consulta. Los límites temporales de Gmail agotados interrumpen inmediatamente el resto de la consulta, en vez de repetir el mismo fallo por cada correo.
- Respuestas parciales de Gmail mediante `fields`, conservando los campos usados por el motor.
- Caché en memoria de resultados seguros por ID durante 5 minutos, hasta 10.000 entradas. Nunca almacena cuerpos ni errores técnicos; no limita el total recuperable. Se vacía al conectar Gmail. Cada sincronización vuelve a enumerar la etiqueta, de modo que mensajes nuevos o retirados se reflejan en el conjunto.
- Estadísticas precomputadas, detalle por índice de ID y caché de cuatro consultas por versión. Cambiar de página reutiliza filtro, orden y resumen; solo se copian las transacciones de esa página. Una publicación nueva invalida estas consultas.

Archivos añadidos: `services/sync_control.py`, `ui/components/sync_progress.py`, `tests/test_sync_performance.py`. Los cambios se integran en el servicio, store, endpoints y cliente existentes.

### Medición sintética local

10.000 transacciones ficticias, mediana de 5 iteraciones, sin red ni serialización HTTP:

| Operación | Camino anterior | Camino optimizado |
|---|---:|---:|
| Estadísticas | 414,261 ms | 0,013 ms |
| Página de 25 movimientos | 673,630 ms | 1,083 ms, consulta ya preparada |

Estos tiempos no predicen la latencia de Gmail ni la primera consulta con filtros nuevos. La primera sincronización completa todavía realiza lecturas secuenciales y puede tardar si hay miles de correos. No se añadieron hilos que compartan el transporte HTTP de Google. Evaluar lotes pequeños sería una optimización posterior, midiendo primero la nueva telemetría y manteniendo el filtro de seguridad antes de descargar cuerpos.

Para aplicar la actualización, cancelar el intento anterior si es posible y reiniciar backend y frontend. No iniciar varias instancias de Uvicorn. Repetir una sincronización explícita y observar la etapa y el contador; si falla, revisar el código seguro del último intento. Comparar la segunda consulta dentro de cinco minutos observando `cached` y `requests`.

Referencias para optimizaciones futuras: [lotes de Gmail](https://developers.google.com/workspace/gmail/api/guides/batch). Google recomienda lotes de hasta 50 solicitudes; cada subsolicitud sigue contando para los límites. No se añadieron lotes ni paralelismo de Gmail en esta corrección.

Validación de esta corrección: **177 pruebas aprobadas, 0 fallidas** (9,66 s), comprobación de sintaxis correcta y `pip check` sin conflictos. Se añadieron pruebas de progreso/cancelación con una tarea detenida artificialmente, API asíncrona, caché, invalidación y corte de errores repetidos. No se consultó Gmail real. Persiste el aviso de deprecación Starlette/httpx ya documentado.
