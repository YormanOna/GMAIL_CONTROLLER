# Notas de Seguridad y Arquitectura — API Local (Fase 7.1)

## 1. Endurecimiento de red y acceso local
- **Enlace exclusivo a loopback (`127.0.0.1`):** `app/api/main.py` inicia Uvicorn en `127.0.0.1:8000` (nunca `0.0.0.0`).
- **Hosts confiables (`TrustedHostMiddleware`):** únicamente admite `localhost` y `127.0.0.1` por defecto.
- **CORS estricto (`CORSMiddleware`):** restringido a orígenes exactos configurados (`http://localhost:5173`, `http://127.0.0.1:5173`), sin comodines `"*"`.
- **Autorización local de escritura (`X-Local-Token`):** todas las rutas `POST` y `DELETE` validan en tiempo constante (`hmac.compare_digest`) el encabezado `X-Local-Token`, generado con `secrets.token_urlsafe(32)` y persistido en `app/data/.local_api_token` con permisos `0o600` (excluido de Git vía `data/`).
  - **En desarrollo (`Vite dev server`):** el proxy de Vite (`/api -> http://127.0.0.1:8000`) lee `app/data/.local_api_token` en Node.js al arrancar e inyecta `X-Local-Token` en el servidor proxy únicamente para peticiones locales de desarrollo; el navegador y el bundle JS nunca reciben ni embeben el token.
  - **En modo estático de producción local (decisión acordada para fases posteriores):** cuando FastAPI sirva el build estático `front/dist` desde el mismo origen (`http://127.0.0.1:8000`), emitirá al abrir la SPA una cookie `HttpOnly; SameSite=Strict` (`Path=/`) validada en escrituras junto con la verificación de `Origin` exacto, manteniendo la ausencia total de tokens secretos en JavaScript.

## 2. OAuth con Google sin bloqueo HTTP
- `GET /api/auth/status` inspecciona `credentials.json` y `token.json` (`0o600`), ejecuta refresh silencioso si expiró el access token y nunca invoca `run_local_server`.
- `GET /api/auth/start` genera URL OAuth con parámetro `state` anti-CSRF y PKCE (`S256`) hacia `/api/auth/callback` (o delega en hilo secundario si la configuración OAuth no admite callback web).

## 3. Datos financieros y privacidad
- Los códigos OTP se redactan antes de guardar (`emails.snippet`) y sus cuerpos nunca se insertan en `email_bodies`.
- Los mensajes de error en `sync_jobs`, `sync_checkpoints` y respuestas JSON pasan por `TextSanitizer`.
- `sanitized_clean_content` se entrega como texto plano y debe renderizarse como texto en React (nunca con `dangerouslySetInnerHTML`).
- **Almacenamiento SQLite en reposo:** `app/data/fintrack.db` contiene registros financieros locales en texto claro protegidos por permisos del sistema operativo y `.gitignore`. Si se requiere cifrado en reposo adicional, evaluar `SQLCipher` (por ejemplo vía `sqlcipher3`) en una iteración posterior manteniendo la capa `SQLiteDatabase`.

## 4. Descarga por lotes (`Batch HTTP` de Gmail)
- `GmailService.get_messages_raw_batch` agrupa hasta 50 solicitudes `messages.get(format="raw")` mediante `new_batch_http_request` y reintenta de forma individual con `_execute_with_retry` cualquier ID que falle transitoriamente (`429`/`5xx`).
