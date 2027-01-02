# Altas de vendedores en Faro CRM

Guía operativa para retomar el trabajo sin volver a investigar el despliegue. No guardar contraseñas, claves JWT, URLs con contraseña ni el contenido de los archivos `.env` en este documento, en Git o en el chat.

## Cómo funciona

- El administrador ingresa a su CRM de siempre. Su cartera permanece en la base principal. Puede cambiar al espacio de un vendedor desde el selector superior y editar los datos de ese espacio.
- Cada vendedor tiene un usuario y contraseña propios y una base PostgreSQL separada. Ve y edita su propio espacio. No puede abrir el espacio del administrador ni el de otros vendedores mediante los endpoints normales.
- En Prospección, el vendedor crea sus propios canales desde cero y puede editar sus nombres conservando la actividad y los objetivos. Si ya tenía actividad con canales predeterminados, se conserva y se muestra con nombres genéricos que también puede editar. Los canales del administrador no cambian. Los canales nuevos se guardan en la base del vendedor sin migrar el esquema; internamente se registran en `prospecting_goal` con día `-1`, reservado para esa configuración y excluido de los objetivos e informes ordinarios.
- La pestaña **Ventas · conversaciones** permite a los vendedores autorizados alternar entre su biblioteca y la compartida del administrador. La compartida es de solo lectura; no entrega el estado de los clientes. Contiene nombres de clientes y negocios, fechas, canal de adquisición y el texto de las conversaciones. El texto puede incluir información personal. No expone fichas, pagos ni credenciales a través de esa biblioteca.
- El acceso compartido se limita por email. Por defecto está habilitado `aureliano@crm.com`. La variable opcional `CRM_SHARED_SALES_EMAILS` contiene una lista de emails separados por comas y reemplaza la lista predeterminada; si se configura, incluir Aureliano explícitamente para conservar su acceso. Una cadena vacía deshabilita la biblioteca compartida para todos.
- Las bases están separadas, pero el servicio usa las credenciales configuradas para conectarse a ellas; la separación de acceso entre usuarios la aplica la aplicación. No otorgar acceso directo a PostgreSQL a los vendedores.
- **Leads compartidos** utiliza una tabla nueva `shared_contact` en la base principal `crm_catalogo_web`, común al administrador y a todos los vendedores activos. Las fichas y las bases individuales siguen separadas. Por eso es esencial respaldar la base principal; los leads no se duplican en cada base de vendedor. Solo se registra que se contactó una cuenta o nombre, no se importan automáticamente los clientes de las carteras.
- La importación de leads admite `.xlsx` y `.csv` con `CUENTA` en la primera fila; se elige Instagram o Facebook por archivo y, si hay varias hojas, se elige una a la vez. Se omiten filas vacías y de un carácter, y se pueden indicar otros marcadores en la vista previa. Los parecidos se muestran para revisión al buscar; no se consideran automáticamente la misma persona. La dependencia `openpyxl` debe instalarse en el entorno del VPS con `venv/bin/python -m pip install -r requirements.txt` antes de arrancar la versión que contiene el importador. Probar y respaldar antes de actualizar.
- Es una solución razonable para pocos vendedores. Cada alta requiere una base y configuración y hay que respaldar **todas** las bases. Las migraciones futuras deben contemplar las bases de los vendedores: el arranque actual solo actualiza automáticamente el esquema de la base principal. Verificar compatibilidad de todas las bases antes de actualizar. No asumir que escala sin cambios a cientos de vendedores.

## Instalación conocida (enero de 2027)

- VPS: `/var/www/catalogo/crm`; frontend: `/var/www/catalogo/crm/frontend`; backend: `/var/www/catalogo/crm/backend`.
- Servicio: `crm.service`; Gunicorn en `127.0.0.1:8020`, usuario del servicio `root`; `EnvironmentFile=/var/www/catalogo/crm/backend/.env`.
- PostgreSQL 16 local; base principal `crm_catalogo_web`, usuario de aplicación `crm_user`. `crm_user` no tiene `CREATEDB`. El usuario de sistema `postgres` puede administrar bases.
- Cuenta de vendedor: `aureliano@crm.com`; base separada `crm_aureliano`. Su contraseña no está documentada.
- Respaldos anteriores: `/root/crm-backup-6E6LGM` contiene `crm.dump`, copia del `.env` y la configuración preparada; `/root/crm-backup-final-OBXIDe` contiene un respaldo posterior. Una prueba de restauración creó `crm_verificacion_20270102004524` y contó 75 clientes. Son referencias históricas, no reemplazan un respaldo actualizado. No borrar la base de verificación ni los respaldos sin comprobar antes si todavía se necesitan.
- El código se sube desde la computadora por Git push; en el VPS se hace `git pull`. El build se ejecuta en `frontend` con `GENERATE_SOURCEMAP=false npm run build` y se reinicia con `systemctl restart crm.service`. El usuario prefiere instrucciones cortas y paso a paso; explicar claramente cualquier paso que cree o modifique algo.

## Antes de cualquier alta

1. Identificar el email, nombre y un nombre de base nuevo, por ejemplo `crm_juan`. No reutilizar `crm_catalogo_web`, `crm_aureliano`, ni una base de verificación u otra base existente. No pedir la contraseña en el chat; el usuario la ingresará oculta en el VPS.
2. Confirmar si el nuevo vendedor también debe acceder a las conversaciones compartidas; no suponer que todos pueden verlas. Explicar qué información comparten los textos.
3. Verificar por lectura la instalación si cambió: `systemctl show crm.service -p WorkingDirectory -p User -p EnvironmentFiles -p ExecStart --no-pager`. No imprimir `Environment` ni el contenido de `.env`, porque pueden contener secretos.
4. Realizar respaldo actualizado de la base principal **y de cada base de vendedor existente**, más una copia privada del `.env`. El alta agrega un usuario a la base principal. Si se detiene el servicio para un respaldo final consistente, avisar que habrá una interrupción y reiniciarlo al terminar o si hay que abortar.

Ejemplo de respaldo de las bases conocidas; agregar al bucle cualquier base de vendedor nueva:

```bash
CRM_BACKUP_DIR="$(mktemp -d /root/crm-backup-XXXXXX)"
export CRM_BACKUP_DIR
CRM_BACKUP_OK=1
for CRM_DB in crm_catalogo_web crm_aureliano; do
  runuser -u postgres -- pg_dump -Fc -d "$CRM_DB" > "$CRM_BACKUP_DIR/$CRM_DB.dump" || { CRM_BACKUP_OK=0; break; }
  pg_restore -l "$CRM_BACKUP_DIR/$CRM_DB.dump" > /dev/null || { CRM_BACKUP_OK=0; break; }
done
if [ "$CRM_BACKUP_OK" = 1 ] && cp -p /var/www/catalogo/crm/backend/.env "$CRM_BACKUP_DIR/backend.env"; then
  echo "Respaldos creados en: $CRM_BACKUP_DIR"
else
  echo "ERROR: respaldo incompleto. No continuar."
fi
```

Si un comando falla, detenerse. `pg_restore -l` solo comprueba que se lea el índice, no es una prueba completa de restauración. Para comprobar recuperación, restaurar en una base de prueba **nueva y separada**, nunca sobre una base existente:

```bash
CRM_VERIFY_DB="crm_verificacion_$(date +%Y%m%d%H%M%S)"
if runuser -u postgres -- createdb "$CRM_VERIFY_DB" \
  && runuser -u postgres -- pg_restore --exit-on-error --no-owner --no-acl \
    -d "$CRM_VERIFY_DB" < "$CRM_BACKUP_DIR/crm_catalogo_web.dump"; then
  runuser -u postgres -- psql -X -d "$CRM_VERIFY_DB" \
    -c "SELECT COUNT(*) AS clientes_restaurados FROM client;"
else
  echo "ERROR: no continuar; revisar la restauración de prueba."
fi
```

Una restauración de prueba crea una base adicional; avisar antes al usuario y no borrarla sin autorización. Mantener respaldos y secretos fuera de Git y de carpetas públicas.

## Alta de otro vendedor

Estos pasos modifican el VPS y deben ejecutarse únicamente cuando el usuario lo solicite. Antes de ejecutarlos, comprobar que el código actualizado ya está desplegado, que hay respaldos recientes y que el email no existe. Confirmar los valores de ejemplo con el usuario.

1. Crear una base vacía de nombre único con el administrador de PostgreSQL, sin dar a `crm_user` permiso para crear bases:

   ```bash
   runuser -u postgres -- createdb --owner=crm_user crm_juan
   runuser -u postgres -- psql -X -d postgres \
     -c "SELECT datname FROM pg_database WHERE datname = 'crm_juan';"
   ```

   Sustituir `crm_juan` por el nombre acordado. `createdb` falla si ya existe; no borrarla ni reutilizarla. Antes de inicializar, verificar que esté vacía y que la aplicación se conecte como `crm_user`.

2. En `/var/www/catalogo/crm/backend/.env`, **agregar la entrada al objeto JSON existente** de `CRM_SELLER_DATABASES`. La clave es el email en minúsculas y el valor es una URL PostgreSQL igual a la principal salvo el nombre de la nueva base. Conservar la entrada de Aureliano; no sobrescribir el objeto con un solo vendedor. Las URLs contienen contraseñas: nunca imprimirlas, pegarlas en el chat ni incorporarlas a Git. Preparar y validar una copia privada antes de reemplazar el `.env` activo; conservar propietario y permisos. No usar `source .env` a ciegas, ya que el formato de systemd/python-dotenv no necesariamente es shell seguro.

   Para generar una URL sin escribir la contraseña a mano, el proyecto usa `sqlalchemy.engine.make_url` sobre `SQLALCHEMY_DATABASE_URI`, luego `url.set(database="crm_juan").render_as_string(hide_password=False)`. Leer el JSON anterior con `dotenv_values`, añadir la nueva clave y guardarlo con `json.dumps` dentro de comillas simples, comprobando que el resultado no contenga comillas simples ni saltos de línea. Verificar primero si `systemctl show crm.service -p Environment --value` define alguna variable que prevalezca sobre `.env`; no imprimir su valor. Si existe `CRM_SELLER_DATABASES` como `Environment=` del servicio, actualizar esa fuente de forma apropiada en lugar de suponer que `.env` prevalece.

   Para la instalación conocida, el siguiente bloque prepara una copia con una entrada adicional y verifica la conexión sin mostrar credenciales. Usar la misma terminal del respaldo para conservar `CRM_BACKUP_DIR`; reemplazar los valores de ejemplo. Si detecta una configuración distinta o no puede verificarla, se detiene sin cambiar el `.env` activo:

   ```bash
   cd /var/www/catalogo/crm/backend
   export CRM_NEW_EMAIL='juan@crm.com'
   export CRM_NEW_DB='crm_juan'

   venv/bin/python - <<'PY'
   import json, os, re, shlex, subprocess
   from pathlib import Path
   from dotenv import dotenv_values
   from sqlalchemy import create_engine, text
   from sqlalchemy.engine import make_url

   try:
       email = os.environ['CRM_NEW_EMAIL'].strip().lower()
       database = os.environ['CRM_NEW_DB'].strip()
       backup = Path(os.environ['CRM_BACKUP_DIR'])
       if not re.fullmatch(r'crm_[a-z0-9_]{1,40}', database) or '@' not in email:
           raise ValueError('email o base inválidos')
       source = Path('.env')
       if source.read_bytes() != (backup / 'backend.env').read_bytes():
           raise ValueError('el .env cambió desde el respaldo')
       config = dotenv_values(source)
       raw = subprocess.check_output(['systemctl', 'show', 'crm.service', '-p', 'Environment', '--value'], text=True).strip()
       service = dict(item.split('=', 1) for item in shlex.split(raw) if '=' in item)
       if 'CRM_SELLER_DATABASES' in service:
           raise ValueError('el servicio define vendedores fuera del .env')
       stores = json.loads(config.get('CRM_SELLER_DATABASES') or '{}')
       if not isinstance(stores, dict) or email in {key.lower() for key in stores}:
           raise ValueError('email duplicado o configuración inválida')
       main = make_url(service.get('SQLALCHEMY_DATABASE_URI') or config['SQLALCHEMY_DATABASE_URI'])
       if not main.drivername.startswith('postgresql') or main.database != 'crm_catalogo_web':
           raise ValueError('base principal inesperada')
       if database == main.database or any(make_url(uri).database == database for uri in stores.values()):
           raise ValueError('base ya utilizada')
       seller = main.set(database=database)
       with create_engine(seller, connect_args={'connect_timeout': 5}).connect() as connection:
           dbname, dbuser, count = connection.execute(text("SELECT current_database(), current_user, (SELECT count(*) FROM pg_catalog.pg_tables WHERE schemaname = 'public')")).one()
       if dbname != database or dbuser != 'crm_user' or count != 0:
           raise ValueError('base nueva no vacía o usuario incorrecto')
       stores[email] = seller.render_as_string(hide_password=False)
       value = json.dumps(stores)
       if "'" in value or '\n' in value:
           raise ValueError('se requiere otro formato')
       contents = source.read_text()
       pattern = r'(?m)^[ \t]*(?:export[ \t]+)?CRM_SELLER_DATABASES[ \t]*=.*$'
       matches = list(re.finditer(pattern, contents))
       if len(matches) != 1:
           raise ValueError('se esperaba una sola línea de vendedores')
       replacement = "CRM_SELLER_DATABASES='" + value + "'"
       contents = contents[:matches[0].start()] + replacement + contents[matches[0].end():]
       candidate = backup / ('backend-' + database + '.env')
       fd = os.open(candidate, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
       with os.fdopen(fd, 'w') as file:
           file.write(contents)
       if json.loads(dotenv_values(candidate)['CRM_SELLER_DATABASES']) != stores:
           raise ValueError('la copia no pasó la verificación')
       print('Copia preparada y validada:', candidate)
       print('El .env activo no fue modificado.')
   except Exception:
       raise SystemExit('No se pudo preparar la copia. Revisar la configuración sin mostrar secretos.')
   PY
   ```

   Antes de aplicar, comparar otra vez `.env` con `$CRM_BACKUP_DIR/backend.env` para no perder cambios simultáneos. Solo si coincide y la copia pasó las comprobaciones, copiar el archivo preparado al `.env` activo; `cp` puede pedir confirmación. Mantener la copia respaldada para volver a la configuración anterior si hay un problema. No ejecutar el comando de alta antes de aplicar la configuración validada.

   Si se autoriza la biblioteca compartida, actualizar `CRM_SHARED_SALES_EMAILS` sin quitar los vendedores previamente autorizados; si se establece esta variable debe incluir `aureliano@crm.com` para mantener su acceso. No incluirla para habilitar a todos automáticamente.

3. Ejecutar el comando de alta con la misma configuración efectiva que usa el servicio. El comando inicializa **solo una base de vendedor vacía**, copia las plantillas generales y crea el usuario en la base principal. Al arrancar Flask también se ejecutan las comprobaciones y migraciones habituales de la base principal. Solicita la contraseña dos veces de forma oculta; no ponerla como argumento ni en el chat.

   ```bash
   cd /var/www/catalogo/crm/backend
   export CRM_NEW_NAME='Juan'
   venv/bin/python - <<'PY'
   import os, shlex, subprocess, sys
   from dotenv import dotenv_values

   env = os.environ.copy()
   env.update({key: value for key, value in dotenv_values('.env').items() if value is not None})
   raw = subprocess.check_output(['systemctl', 'show', 'crm.service', '-p', 'Environment', '--value'], text=True).strip()
   env.update(item.split('=', 1) for item in shlex.split(raw) if '=' in item)
   os.execve(sys.executable, [sys.executable, '-m', 'flask', '--app', 'app.run', 'create-seller',
             '--email', os.environ['CRM_NEW_EMAIL'], '--name', os.environ['CRM_NEW_NAME']], env)
   PY
   ```

   Sustituir nombre y conservar `CRM_NEW_EMAIL` del paso anterior. El envoltorio carga `.env` y aplica después las variables `Environment=` del servicio sin imprimirlas. No continuar si no se puede asegurar que apunta a la base principal y a la base nueva correctas. Si falla porque la base de vendedor no está vacía, no borrar tablas ni volver a intentarlo a ciegas.

4. Reiniciar el servicio con `systemctl restart crm.service` y comprobar `systemctl is-active crm.service`. Un alta que solo modifica configuración/usuarios no necesita build de frontend ni recarga de Nginx. Si también se desplegó código de frontend, hacer antes `GENERATE_SOURCEMAP=false npm run build` desde `frontend`.
5. Probar en el navegador: el administrador ve su cartera por defecto y puede seleccionar el vendedor; el vendedor entra con su email y contraseña, arranca sin clientes y no puede acceder a los datos de otros. Si se autorizó la biblioteca compartida, verificar que aparece en solo lectura, que no muestra estados, y que el vendedor conserva su biblioteca propia. Verificar también que otro vendedor sin autorización no acceda a ella. No comunicar contraseñas por el chat.

## Ante un error

Detener los cambios, anotar el mensaje sin copiar secretos y diagnosticar antes de repetir. Si el servicio quedó detenido, priorizar restaurar la disponibilidad con la configuración anterior respaldada y el código compatible; comprobar que el servicio esté activo. No restaurar una base sobre otra ni borrar bases sin identificar exactamente el objetivo y obtener aprobación. Los respaldos de la fecha anterior pueden no contener datos agregados desde entonces.
