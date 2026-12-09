# Trackeo de tiempo en Plane tbs

Registro de tiempo propio para el Plane Community autoalojado de thebrandstudio® (`panel.thebrandstudio.mx`).

- **Repositorio:** `github.com/thebrandstudio/plane-tiempo` (privado)
- **Servicio:** `tiempo` en el proyecto `plane` de Easypanel
- **Estado:** en producción desde el 9 de diciembre de 2026
- **Plane:** Community Edition v1.4.2 (fijada con `APP_RELEASE`)

---

## 1. Qué es y para qué sirve

Plane Community no incluye registro de tiempo: los *worklogs* son una función de la edición Pro. Esta solución lo agrega sin modificar Plane y sin n8n, con un servicio propio que vive en el mismo VPS.

**El objetivo es cotizar mejor:** saber cuántas horas lleva realmente cada proyecto, módulo y etapa del proceso de desarrollo. No es una herramienta para medir la productividad individual. Así se le explica al equipo, porque si lo perciben como control registran "bonito" y los datos dejan de servir.

---

## 2. Arquitectura

```
Navegador (Plane)
      │
Traefik (Easypanel, SSL)
      │
      ├── panel.thebrandstudio.mx ──► gateway (nginx, dentro del compose "plane")
      │                                  ├── /          → proxy:80 (Plane sin cambios)
      │                                  │                 + inserta el cargador del widget en el HTML
      │                                  └── /tiempo/   → plane_tiempo:8000
      │
      └── hooks.thebrandstudio.mx ──► tiempo:8000 (solo /tiempo/webhook, para los webhooks de Plane)

tiempo (FastAPI + SQLite, App en Easypanel desde GitHub)
      ├── volumen plane_tiempo_tiempo-data → /data/tiempo.db
      ├── API pública de Plane (API key de desarrollo@bstt.mx)
      ├── API interna de Plane (sesión de la persona, como respaldo)
      └── SMTP (mismos datos que Plane) → correos
```

### Piezas

| Pieza | Dónde | Qué hace |
|---|---|---|
| **gateway** | Servicio `gateway` dentro del compose `plane` (nginx 1.27) | Recibe el dominio de Plane, inserta un pequeño cargador en las páginas HTML y enruta `/tiempo/` al servicio |
| **tiempo** | App `tiempo` en el proyecto `plane` de Easypanel | API, widget, páginas de registros y reporte, correos y webhook |
| **Volumen** | `plane_tiempo_tiempo-data` montado en `/data` | Base de datos SQLite con todos los registros |
| **Cuenta técnica** | `desarrollo@bstt.mx` (alias de Google Workspace) | Dueña de la API key. Admin del workspace y miembro de los proyectos. Remitente de los correos |
| **Webhook** | Plane → `https://hooks.thebrandstudio.mx/tiempo/webhook` | Avisa cuando se crea un proyecto |

### Decisiones de diseño

- **No se modifica Plane.** Un fork obligaría a reaplicar cambios en cada actualización y a publicar el código por la AGPL. El gateway solo agrega un `<script>`.
- **Datos fuera de Plane.** SQLite en un volumen propio: una actualización de Plane nunca toca los registros.
- **Identidad por la sesión de Plane.** El servicio pregunta a Plane quién es el dueño de la cookie (`/api/users/me/`). No hay contraseñas ni tokens por persona.
- **API key de una cuenta técnica**, no la de una persona, para no depender de que alguien sea miembro de todos los proyectos.
- **Respaldo con la sesión del usuario.** Si la cuenta técnica no ve un proyecto, el elemento se identifica con la sesión de quien usa el widget, y cada registro guarda una copia de los nombres (proyecto, módulos y etiquetas).

---

## 3. Cómo se usa

### En la ventana de cada tarea o subtarea

Junto a **Adjuntar** aparecen:

- **▶ Iniciar tiempo:** inicia el timer en esa tarea. Si había otro corriendo, lo detiene. Cada persona tiene un solo timer a la vez.
- **⏸ 00:12:34** (en rojo): el timer está corriendo en esta tarea; al hacer clic se detiene.
- **+**: registro manual (horas o minutos, fecha y nota) para tiempo que no se cronometró.

El widget toma la **clave propia** de la tarea abierta: la última clave que aparece antes de la fila de botones. La del padre aparece antes, y el campo "Padre" y las subtareas aparecen después, así que no se confunden.

### Píldora flotante (abajo a la derecha)

Muestra el timer activo mientras navegas por Plane. Si la tarea abierta no se pudo reconocer, muestra **"⚠ Elemento no reconocido"**. También sirve de respaldo si Plane cambia su interfaz y el botón no se puede insertar en la tarea.

### Páginas

| Página | Quién | Qué hace |
|---|---|---|
| `/tiempo/` | Cada persona | Mis registros de la semana: corregir duración y nota, o borrar |
| `/tiempo/reporte` | Solo `ADMIN_EMAILS` | Horas por proyecto, módulo, persona, etiqueta o elemento (uno o dos niveles), por rango de fechas, con descarga CSV |

Un registro cuyo elemento tiene varios módulos o etiquetas cuenta en cada uno; por eso la suma de las filas puede superar el total, y el reporte lo advierte.

---

## 4. Correos

Todos usan la plantilla de marca (encabezado negro thebrandstudio®, caja de datos y botón de acción), en HTML compatible con Gmail y Outlook. Remitente: **Registro de tiempo `<desarrollo@bstt.mx>`**.

| Correo | Quién lo recibe | Cuándo |
|---|---|---|
| Timer olvidado | La persona del timer | El timer lleva más de 5 h, o sigue corriendo después de las 18:30 con 30+ min. Una vez por timer |
| Timer detenido | La persona del timer | A las 19:00, todos los días: se detienen los timers iniciados antes de esa hora y se cierran a las 19:00. La nota indica "detenido automáticamente" |
| Día sin registro | Cada correo en `TEAM_EMAILS` con 0 h ese día | Lunes a viernes a las 17:30, excepto `HOLIDAYS` |
| Resumen semanal | `REPORT_EMAILS` (uno o varios, separados por coma) | Lunes a las 08:30, con las horas de lunes a domingo anteriores |
| Proyecto nuevo / sin acceso | `ADMIN_EMAILS` y, si se conoce, quien creó el proyecto | Cuando se crea un proyecto y no se pudo agregar la cuenta técnica, o cuando se registra tiempo en un proyecto donde no está |

El resumen semanal incluye horas por persona: quien esté en `REPORT_EMAILS` ve cuánto registró cada integrante.

**Vista previa** (solo administradores, con sesión en Plane): `/tiempo/api/email-preview/1` a `/5`. Para enviarte las cinco muestras, desde la consola del navegador en Plane:

```js
fetch("/tiempo/api/test-email/samples", {method: "POST", credentials: "same-origin"}).then(r => r.json()).then(console.log)
```

---

## 5. Configuración

### Variables de entorno (Easypanel → plane → tiempo → Environment)

```bash
PLANE_URL=https://panel.thebrandstudio.mx
PLANE_WORKSPACE=thebrandstudio
PLANE_API_KEY=            # de desarrollo@bstt.mx (Perfil → Personal Access Tokens), sin vencimiento
BOT_EMAIL=desarrollo@bstt.mx
BOT_ROLE=15               # 15 = Member
WEBHOOK_SECRET=           # el que muestra Plane al crear el webhook

ADMIN_EMAILS=allan@bstt.mx
TEAM_EMAILS=allan@bstt.mx,diego@bstt.mx,rodrigo@bstt.mx,jorge@bstt.mx
REPORT_EMAILS=allan@bstt.mx

SMTP_HOST=                # mismos datos que god-mode → Email
SMTP_PORT=587
SMTP_USER=
SMTP_PASSWORD=
SMTP_FROM=Registro de tiempo <desarrollo@bstt.mx>
SMTP_SECURITY=starttls    # 587 → starttls · 465 → ssl
LOGO_URL=                 # opcional: PNG cuadrado público para el encabezado de los correos

TZ_NAME=America/Mexico_City
NOTIFY_FORGOTTEN=true
NOTIFY_DAY=true
NOTIFY_WEEKLY=true
FORGOTTEN_MAX_HOURS=5
FORGOTTEN_LATE_TIME=18:30
AUTO_STOP_TIME=19:00
DAY_END_TIME=17:30
WEEKLY_TIME=08:30
HOLIDAYS=2026-12-25,2027-01-01,2027-02-01,2027-03-15

PLANE_BG_INTERVAL=4       # segundos entre peticiones de la precarga
PLANE_WARM_EVERY=1800     # segundos entre precargas
```

Los valores de horario corresponden a la jornada de 9:00 a 18:00, de lunes a viernes. La API key y la contraseña SMTP se escriben solo en Easypanel y se guardan en Passbolt; nunca van en el repo ni en el chat.

### Servicio `tiempo` en Easypanel

- **Source:** GitHub `thebrandstudio/plane-tiempo`, rama `main`
- **Build:** Dockerfile
- **Mounts:** Volume `tiempo-data` → `/data` (**imprescindible**)
- **Domains:** `hooks.thebrandstudio.mx`, ruta externa `/tiempo/webhook` → puerto 8000, ruta destino `/tiempo/webhook`

### Gateway en el compose de Plane

En **Source** del compose `plane`, el servicio `gateway` va junto a los demás y la sección `configs` al final (ver `deploy/compose-gateway.yml` del repo). En **Domains**, `panel.thebrandstudio.mx` apunta a `gateway`, puerto 80. El dominio automático `plane-plane.0zjskd.easypanel.host` se queda en `proxy` como acceso de respaldo sin gateway.

Puntos clave del gateway:

- El cargador que inserta **se borra a sí mismo** antes de que React arranque y carga el widget después. Si React ve una etiqueta ajena en `<head>`, descarta la página (errores #418/#423) y el widget aparece solo a veces.
- Solo las páginas HTML se piden sin comprimir; JS, CSS y la API siguen comprimidos.
- Reenvía WebSockets (edición en vivo de las Pages) y acepta subidas de hasta 100 MB.

### Webhook en Plane

Workspace settings → Webhooks → `https://hooks.thebrandstudio.mx/tiempo/webhook`, solo el evento **Projects**. Plane no acepta webhooks hacia su propio dominio (`panel.`), por eso se usa `hooks.`.

---

## 6. Operación

### Verificaciones

```bash
# El gateway inserta el cargador nuevo (deben salir las dos líneas)
curl -s https://panel.thebrandstudio.mx/ | grep -o 'tiempo/widget.js\|currentScript' | sort -u
```
```bash
# El servicio responde
curl -s https://panel.thebrandstudio.mx/tiempo/health
```
```bash
# El volumen está montado (no debe decir null)
docker service inspect plane_tiempo --format '{{json .Spec.TaskTemplate.ContainerSpec.Mounts}}'
```
```bash
# Cuántos registros hay
docker exec $(docker ps -q -f name=plane_tiempo) python -c "import sqlite3;print(sqlite3.connect('/data/tiempo.db').execute('select count(*) from entries').fetchone()[0])"
```

### Respaldos

Programado en el crontab del VPS: todos los días a las 23:00, en `/root/respaldos-tiempo/`, con las últimas 30 copias.

```bash
crontab -l | grep tiempo
```

Respaldo manual:

```bash
docker run --rm -v plane_tiempo_tiempo-data:/data -v /root/respaldos-tiempo:/out alpine sh -c 'cp /data/tiempo.db /out/tiempo-$(date +%F).db'
```

Los respaldos viven en el mismo VPS. Pendiente: copiarlos fuera del servidor.

### Cambios al gateway

Docker Compose **no recrea** el gateway cuando cambia su configuración. Después de editar `gateway_conf` y desplegar:

```bash
docker compose -f /etc/easypanel/projects/plane/plane/code/docker-compose.yml -f /etc/easypanel/projects/plane/plane/code/docker-compose.override.yml -p plane_plane up -d --force-recreate --no-deps gateway
```

Luego verifica con el `curl` de arriba.

### Proyectos nuevos

Al crear un proyecto, el webhook intenta agregar a `desarrollo@bstt.mx`. En Plane 1.4.2 no se puede automáticamente (la API responde 403), así que llega un correo con el enlace a Miembros: agrégalo como **Member**. Mientras tanto el timer funciona igual, con el respaldo de la sesión.

Al arrancar, los logs del servicio listan los proyectos donde falta la cuenta técnica: "La cuenta de la API key no es miembro de: …".

### Actualizar Plane

1. Revisa las notas de la versión nueva.
2. Haz un respaldo de la base de datos de Plane.
3. Cambia `APP_RELEASE` en el Environment del compose a la versión nueva.
4. Despliega **fuera del horario de trabajo**.
5. Verifica que el botón siga apareciendo en las tareas.

**Nunca bajes de versión.** Para saber cuál corre: `curl -s https://panel.thebrandstudio.mx/api/instances/ | grep -o '"current_version":"[^"]*"'`.

### Lo que nunca hay que hacer

- **Destroy Service** en `tiempo`: puede borrar el volumen.
- `docker volume prune` o `docker system prune --volumes`: borran volúmenes.
- Cambiar el nombre o la ruta del Mount: el servicio empezaría con una base vacía.
- Usar `minio/minio:latest` en el compose: ya no se puede descargar. La imagen correcta es `alpine/minio:RELEASE.2025-10-15T17-29-55Z`.

---

## 7. Lecciones de la puesta en marcha

| Qué pasó | Causa | Qué quedó |
|---|---|---|
| El despliegue del compose falló al descargar MinIO | `minio/minio:latest` dejó de publicarse en Docker Hub | Imagen fijada a `alpine/minio:RELEASE.2025-10-15T17-29-55Z` |
| Las tareas no cargaban (errores 500) | `APP_RELEASE=v1.2.1` era un **downgrade**: la base ya estaba en 1.4.2 | Regreso a 1.4.2, comprobando que los IDs de las imágenes `stable` y `v1.4.2` coincidieran, y versión fijada |
| El VPS se congeló | Varios despliegues seguidos, 3.8 GB de RAM y **sin swap** | Reinicio, swap recomendado, `GUNICORN_WORKERS` en 1, despliegues fuera de horario |
| Plane se saturaba al abrir subtareas | Cada tarea fuera de la caché provocaba descargar el proyecto completo, con una API de un solo worker | Se pide solo esa tarea; la precarga es lenta (cada 30 min, 4 s entre peticiones) |
| El botón no aparecía o desaparecía | El `<script>` inyectado provocaba que React descartara la página (#418/#423) | Cargador que se borra a sí mismo y widget que se vuelve a montar |
| No detectaba la tarea abierta | Plane 1.4.2 no cambia la URL al abrir la vista lateral | Se lee la clave desde la ventana de la tarea |
| El registro manual se cerraba al hacer clic | Plane cerraba su vista lateral al detectar un clic afuera | El widget no deja pasar sus clics y el formulario recuerda su tarea |
| Se perdieron registros al desplegar | El servicio **no tenía volumen** montado | Volumen `tiempo-data`, verificación del montaje y respaldo diario |
| El gateway seguía con la configuración vieja | Compose no recrea contenedores cuando cambia un `configs` | Paso obligatorio de `--force-recreate` |
| Plane rechazó el webhook | Plane bloquea webhooks hacia su propio dominio | Subdominio `hooks.thebrandstudio.mx` |
| La API key no podía agregarse a proyectos | Plane responde 403 al agregar miembros desde la API | Correo con enlace directo a Miembros |

---

## 8. Límites conocidos

- **Depende de cómo Plane dibuja la ventana de la tarea.** Si una actualización la cambia, el botón dentro de la tarea puede dejar de aparecer; la píldora flotante sigue funcionando. Se ajusta en `findAnchor()` y `readDom()` de `app/static/widget.js`.
- **El respaldo con la sesión usa la API interna de Plane**, que puede cambiar entre versiones. Solo afecta a los proyectos donde no está la cuenta técnica.
- **La copia de nombres no se actualiza sola.** Si una tarea cambia de módulo, los registros viejos de proyectos sin acceso de la cuenta técnica conservan el módulo anterior.
- **Las horas de las subtareas no se suman a la tarea padre** en el reporte. Por módulo sí quedan completas.
- **Las vacaciones no se descuentan solas** del aviso de día sin registro: hay que quitar temporalmente a la persona de `TEAM_EMAILS`.
- **El timer detenido a las 19:00 se cierra a esa hora**, no a la hora real en que la persona dejó de trabajar; hay que corregirlo en Mis registros.

## 9. Pendientes

- Agregar swap de 2 GB al VPS.
- Agregar a `desarrollo@bstt.mx` en los proyectos donde falte (Vittali, CIFUNHI y los que se decidan).
- Copiar los respaldos fuera del VPS.
- Logo real en los correos (`LOGO_URL`).
- Avisar al equipo cómo se usa, y que es para cotizar mejor.
- Evaluar subir `GUNICORN_WORKERS` a 2 cuando haya swap.

---

## Código

| Archivo | Contenido |
|---|---|
| `app/main.py` | Rutas de la API, páginas, vistas previas de correo y webhook |
| `app/auth.py` | Identidad por sesión de Plane y protección CSRF |
| `app/plane.py` | Cliente de la API de Plane, caché, precarga y respaldo con sesión |
| `app/db.py` | SQLite: usuarios, registros y paro automático |
| `app/reports.py` | Agregación del reporte y CSV |
| `app/notify.py` | Programador y reglas de los correos |
| `app/emails.py` | Plantillas de correo con la marca |
| `app/webhooks.py` | Webhook de proyectos nuevos |
| `app/static/widget.js` | Widget: botón en la tarea y píldora flotante |
| `app/static/registros.html` / `reporte.html` | Mis registros y reporte del equipo |
| `deploy/compose-gateway.yml` | Bloques del gateway para el compose de Plane |
| `tests/test_app.py` | Pruebas con Plane simulado |
