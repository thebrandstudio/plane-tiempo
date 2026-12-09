# plane-tiempo

Registro de tiempo para el Plane Community autoalojado de thebrandstudio® (`panel.thebrandstudio.mx`).
Sirve para saber cuánto tardan las tareas y cotizar mejor; no es una herramienta de vigilancia.

- **Widget ▶/⏸ dentro de Plane**: aparece abajo a la derecha. Detecta el elemento abierto por la URL
  (vista completa, peek o `/browse/CLAVE-123`). Un timer por persona: iniciar otro detiene el anterior.
- **Registro manual** (+) para tiempo que no se cronometró.
- **Mis registros** en `/tiempo/`: corregir duración, nota o borrar (cada quien solo los suyos).
- **Reporte del equipo** en `/tiempo/reporte` (solo `ADMIN_EMAILS`): por proyecto, módulo, persona,
  etiqueta o elemento, en uno o dos niveles, con descarga de CSV.
- **Correos**: timer olvidado, día sin registro y resumen semanal (lunes).

No modifica Plane. Un nginx (`gateway`) delante del proxy de Plane inyecta una línea `<script>` y enruta
`/tiempo/` a este servicio. Los datos viven en SQLite, fuera de la base de Plane.

```
Traefik (Easypanel)
   └── gateway (nginx, dentro del compose "plane")
          ├── /          → proxy:80 (Plane sin cambios) + inyecta /tiempo/widget.js
          └── /tiempo/   → plane_tiempo:8000 (este servicio, App en Easypanel)
                              └── volumen /data/tiempo.db
```

## Despliegue

### 1. Subir el código al repo

Desde la carpeta del proyecto en tu equipo:

```bash
git init
git add .
git commit -m "plane-tiempo: versión inicial"
git branch -M main
git remote add origin https://github.com/thebrandstudio/plane-tiempo.git
git push -u origin main
```

### 2. Crear el servicio `tiempo` en Easypanel

En el proyecto **plane** → **+ Service** → **App**, nombre exacto: **`tiempo`**
(el gateway lo busca como `plane_tiempo`).

- **Source**: GitHub → `thebrandstudio/plane-tiempo`, rama `main`. Si Easypanel no ve el repo, agrega un
  token *fine-grained* (solo ese repo, *Contents: Read-only*) en Easypanel → Settings → GitHub.
- **Build**: Dockerfile (`Dockerfile` en la raíz).
- **Environment**: copia `.env.example` y llena los valores. `PLANE_API_KEY` y `SMTP_PASSWORD` se escriben
  solo aquí.
- **Mounts**: Volume, nombre `tiempo-data`, ruta `/data`. Sin esto, los registros se pierden en cada despliegue.
  Compruébalo después de desplegar: `docker service inspect plane_tiempo --format '{{json .Spec.TaskTemplate.ContainerSpec.Mounts}}'`
  debe mostrar `"Target":"/data"` (no `null`).
- **Domains**: ninguno. El servicio solo se usa a través del gateway.
- **Deploy**.

La API key de Plane debe ser de un administrador, idealmente miembro de **todos** los proyectos. Si esa cuenta no
está en un proyecto, el registro sigue funcionando: el elemento se identifica con la sesión de quien usa el widget
(API interna de Plane) y cada registro guarda el nombre del proyecto, sus módulos y etiquetas, que el reporte usa
como respaldo. La primera vez que pase en un proyecto, llega un correo a `ADMIN_EMAILS` para agregarse.

### 3. Agregar el gateway al compose de Plane

En **plane** (compose) → **Source**, pega los bloques de `deploy/compose-gateway.yml`:

- `gateway:` dentro de `services:` (junto a `proxy`, `web`, `api`, etc.).
- `configs:` al final del archivo, al nivel de `services:`.

Guarda y despliega. Hasta aquí Plane sigue funcionando igual: el dominio todavía apunta a `proxy`.

### 4. Cambiar el dominio al gateway

En **plane** → **Domains**, edita `panel.thebrandstudio.mx`: servicio **`gateway`**, puerto **80**.
Hazlo en un horario de poco uso. Es lo único que cambia lo que ve el equipo.

### 5. Webhook para proyectos nuevos

Para que la cuenta técnica (`BOT_EMAIL`, dueña de la API key) no se quede fuera de los proyectos que se creen después:

- En Plane → **Workspace settings → Webhooks → Agregar webhook**.
- **URL**: `https://panel.thebrandstudio.mx/tiempo/webhook`.
- **Eventos**: solo **Project** (Proyectos).
- Copia el **secreto** que muestra Plane y pégalo en Easypanel → tiempo → Environment → `WEBHOOK_SECRET`. Vuelve a desplegar.

Al crearse un proyecto, el servicio intenta agregar a la cuenta técnica. Si Plane no lo permite, llega un correo a
`ADMIN_EMAILS` y a quien creó el proyecto con el enlace a Miembros. En los Logs del servicio queda el resultado
(`Agregar miembro al proyecto … → HTTP …`).

### 6. Verificar

```bash
curl -s https://panel.thebrandstudio.mx/ | grep -c "tiempo/widget.js"
```

Debe devolver `1`.

```bash
curl -s https://panel.thebrandstudio.mx/tiempo/health
```

Debe devolver `{"ok":true}`.

Después, en el navegador:

1. Entra a Plane y abre un elemento. Debe aparecer el botón **▶ Iniciar** abajo a la derecha.
2. Prueba subir un adjunto. Si falla, revisa `client_max_body_size` en el gateway.
3. Abre una Page y confirma que la edición en vivo funciona (WebSockets).
4. Prueba el SMTP desde la consola del navegador, estando en Plane con sesión de administrador:

```js
fetch("/tiempo/api/test-email", {method: "POST", credentials: "same-origin"}).then(r => r.json()).then(console.log)
```

### Revertir

En **plane** → **Domains**, regresa `panel.thebrandstudio.mx` al servicio `proxy`, puerto 80. Plane queda
exactamente como antes. Los registros de horas no se tocan.

## Operación

- **Respaldo**: el volumen `tiempo-data` contiene todo (`tiempo.db`). Desde el host:

```bash
docker run --rm -v plane_tiempo_tiempo-data:/data -v "$PWD":/out alpine sh -c "cp /data/tiempo.db /out/tiempo-$(date +%F).db"
```

  Revisa el nombre real del volumen con `docker volume ls | grep tiempo`.
- **Cambios al gateway**: Docker Compose no recrea el contenedor cuando cambia el contenido de un `configs`.
  Después de modificar `gateway_conf` en el compose y desplegar, recrea el gateway y verifica:

```bash
docker compose -f /etc/easypanel/projects/plane/plane/code/docker-compose.yml -f /etc/easypanel/projects/plane/plane/code/docker-compose.override.yml -p plane_plane up -d --force-recreate --no-deps gateway
```
```bash
curl -s https://panel.thebrandstudio.mx/ | grep -o 'tiempo/widget.js\|currentScript' | sort -u
```

  Deben salir `currentScript` y `tiempo/widget.js`. Si solo sale `tiempo/widget.js`, el gateway sigue con el cargador
  viejo, que provoca los errores #418/#423 de React y hace que el botón aparezca solo a veces.
- **Actualizar Plane**: si reemplazas el compose completo (por ejemplo, reaplicando la plantilla), vuelve a
  pegar los bloques marcados `thebrandstudio® tiempo`. Conviene fijar versiones de las imágenes de Plane en
  lugar de `:stable` para que nada cambie sin que lo decidas.
- **Si una actualización de Plane cambia sus URLs**, el widget puede dejar de detectar el elemento abierto.
  Plane sigue funcionando; se ajusta `readUrl()` en `app/static/widget.js`.
- **SMTP**: usa los mismos datos que Plane (god-mode → Email). Si cambias el SMTP en Plane, actualízalo aquí también.
- **Rendimiento**: si la API de Plane corre con `GUNICORN_WORKERS: 1`, atiende una petición a la vez. La precarga
  de este servicio deja `PLANE_BG_INTERVAL` (4 s) entre peticiones y se repite cada `PLANE_WARM_EVERY` (30 min).
  Subir `GUNICORN_WORKERS` a 2–3 en el compose de Plane mejora la velocidad para todo el equipo si el VPS tiene RAM.
- **Logs**: Easypanel → plane → tiempo → Logs. Los correos enviados y los errores quedan registrados ahí.

## Reglas de los correos

| Aviso | Quién lo recibe | Cuándo |
|---|---|---|
| Timer olvidado | La persona del timer | Lleva más de `FORGOTTEN_MAX_HOURS` (5 h), o sigue corriendo después de `FORGOTTEN_LATE_TIME` (18:30) con 30+ min. Una vez por timer. |
| Timer detenido automáticamente | La persona del timer | A las `AUTO_STOP_TIME` (19:00), todos los días: detiene los timers iniciados antes de esa hora, los cierra a las 19:00 y marca la nota. Los iniciados después de las 19:00 no se tocan hasta el corte del día siguiente. |
| Día sin registro | Cada correo en `TEAM_EMAILS` con 0 h ese día | Lunes a viernes a las `DAY_END_TIME` (17:30), excepto `HOLIDAYS`. |
| Resumen semanal | `REPORT_EMAILS` | Lunes a las `WEEKLY_TIME` (08:30), con las horas de lunes a domingo anteriores. |

Cada aviso se apaga con `NOTIFY_FORGOTTEN`, `NOTIFY_DAY` o `NOTIFY_WEEKLY` en `false`. El paro automático se
desactiva dejando `AUTO_STOP_TIME` vacío.

## Plantillas de correo

Los cinco correos usan la plantilla de marca de `app/emails.py`: timer olvidado, timer detenido, día sin
registro, resumen semanal y proyecto nuevo. Para revisarlas (solo `ADMIN_EMAILS`):

- En el navegador, con sesión en Plane: `/tiempo/api/email-preview/1` a `/tiempo/api/email-preview/5`.
- En tu bandeja: desde la consola del navegador, estando en Plane:

```js
fetch("/tiempo/api/test-email/samples", {method: "POST", credentials: "same-origin"}).then(r => r.json()).then(console.log)
```

Para usar el logo real en el encabezado, pon en `LOGO_URL` la URL pública de un PNG cuadrado (Gmail bloquea SVG).

## Seguridad

- El usuario se identifica con su sesión de Plane: el servicio consulta `/api/users/me/` con la cookie del navegador.
  No hay contraseñas ni tokens por persona.
- Las escrituras solo se aceptan desde el propio dominio de Plane (verificación de `Origin`).
- Cada persona solo ve y edita sus registros; el reporte global requiere estar en `ADMIN_EMAILS`.
- El script inyectado es código de este repo. No agregues scripts de terceros al gateway: correrían con la
  sesión de cada usuario.

## Desarrollo local

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt pytest
pytest -q
```
