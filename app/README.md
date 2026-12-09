# FinTrack (`app/`) — Arquitectura Incremental

Reconstrucción modular por fases de FinTrack, diseñada bajo pruebas paso a paso por consola.

## Principio permanente de arquitectura

> **Desarrollar para un banco, diseñar para múltiples bancos.**

### Reglas permanentes

- El usuario selecciona la etiqueta de Gmail y el banco asociado (`BankLabelMapping`, identificado por `label_id`).
- Las opciones de bancos se generan dinámicamente desde `BankRegistry`.
- `GmailService` y `EmailCleaner` permanecen independientes de cualquier lógica bancaria.
- Cada banco cuenta con su propio módulo independiente (`banks/<banco>.py`) para validación, clasificación, limpieza específica y parsing.
- La limpieza genérica y la limpieza específica de cada banco son responsabilidades separadas.
- Incorporar un nuevo banco consiste en crear su módulo y registrarlo en `BankRegistry`, sin alterar el flujo general.
- Un mismo banco puede asociarse a múltiples etiquetas de Gmail.
- Se conserva `original_content` para etapas posteriores.
- `snippet` se usa únicamente como vista previa.
- Se utiliza `email_id` como identificador único del mensaje, nunca `thread_id`.
- La fecha del correo se mantiene diferenciada de la fecha real de la transacción.
- No se anticipan funcionalidades de fases posteriores.

## Estructura por capas

- `config/`: Configuración general (credenciales OAuth, rutas, zona horaria).
- `services/`:
  - `gmail_service.py`: Acceso de solo lectura a Gmail API (agnóstico de bancos).
  - `bank_service.py`: Coordinador genérico de etiqueta + banco seleccionado (`BankFlowService`).
- `models/`:
  - `email_message.py`: Contrato estándar de correo (`EmailMessage`, `EmailAttachment`).
  - `bank.py`: Contratos bancarios (`BankConfig`, `BankLabelMapping`, `BankValidationResult`, `NotificationClassification`, `SpecificCleaningResult`).
  - `transaction.py`: Modelo común de movimientos (`BankTransaction`, `ParseResult`, `ProcessingSummary`, `BatchRunResult`).
- `processors/`:
  - `email_decoder.py`: Decodificación universal (Base64 URL-safe, MIME anidado, charsets, adjuntos e imágenes embebidas).
  - `email_cleaner.py`: Limpieza y normalización genérica conservadora.
  - `email_pipeline.py`: Pipeline `EmailDecoder` → `EmailCleaner` → `EmailMessage`.
- `banks/`:
  - `base.py`: Contrato común `BankModule` (soporta selección de limpiadores y parsers por tipo de notificación).
  - `registry.py`: Registro centralizado `BankRegistry`.
  - `pichincha/`: Paquete independiente de Banco Pichincha (`module.py`, `cleaner.py`, `parsers/transfer_parser.py`).
- `main.py`: Punto de entrada principal por consola (operable con Gmail en vivo o archivos RAW locales sin conexión).
- `tests/`: Pruebas paso a paso ejecutables por consola y pruebas unitarias sintéticas.
- `exports/`: Respaldos locales y exportaciones TXT/JSON/CSV (ignorado por Git).

## Uso principal por consola

Desde la carpeta `app/`:

```bash
python main.py
```

### Notas sobre exportaciones financieras
- Cada ejecución genera un conjunto identificable por `run_id`: `exports/transactions_<banco>_<etiqueta>_<label_id>_<run_id>.{json,csv,txt}`.
- **JSON** es la representación estructurada de referencia (precisión exacta `Decimal` como texto).
- **CSV** aplica sanitización contra fórmulas maliciosas en hojas de cálculo; algunos programas como Excel/Calc pueden reformatear automáticamente cadenas numéricas (cuentas o referencias).
- No se exportan `raw_html`, cédulas ni datos personales innecesarios en los reportes financieros.

## Fases completadas

- **Fase 1**: Conexión OAuth de solo lectura y exploración de etiquetas y mensajes de Gmail.
- **Fase 2 y 2.5**: Obtención RAW, decodificación universal, limpieza genérica refinada y contrato `EmailMessage`.
- **Fase 3**: Registro modular de bancos, asociación etiqueta–banco (`BankLabelMapping`), validación del banco seleccionado y clasificación inicial de notificaciones (Banco Pichincha — transferencias enviadas).
- **Fase 4.1 y 4.2**: Análisis estructural de plantillas HTML y limpieza específica de transferencias enviadas de Banco Pichincha (`SpecificCleaningResult`).
- **Fase 4.3 y 4.4**: Modelo común `BankTransaction` (`Decimal` + `StrEnum`), contrato `ParseResult` y `PichinchaTransferParser`.
- **Fase 4.5 y 4.6**: Validación por lotes (`ProcessingSummary`, `BatchRunResult`), punto de entrada `main.py` (en vivo o sin conexión con RAW local) y exportaciones financieras JSON/CSV/TXT. *(Sin base de datos todavía; SQLite está previsto como capa de persistencia independiente para la Fase 5.)*
