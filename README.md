# Faro CRM

CRM para organizar clientes, altas, renovaciones, pagos, métricas y acciones de retención. El acceso requiere una cuenta de usuario.

## Espacios para vendedores

La cuenta administradora usa la base principal de siempre. Cada vendedor usa una base separada y vacía; el administrador puede elegirla en el selector superior y editarla. No se copian ni reasignan los clientes existentes. Las credenciales de ingreso siguen en la base principal. Es necesario respaldar tanto esa base como las bases de los vendedores y conservar `JWT_SECRET_KEY`.

La biblioteca compartida de conversaciones del administrador es de solo lectura y está habilitada para `aureliano@crm.com`. Incluye los nombres de clientes y negocios, fechas, canal de adquisición y el contenido de las conversaciones; el texto puede contener otros datos personales. No incluye el estado de los clientes ni habilita acceso a fichas, credenciales o pagos. Para cambiar las cuentas autorizadas, configurá `CRM_SHARED_SALES_EMAILS` con emails separados por comas en el entorno del servicio; una cadena vacía deshabilita el acceso.

### Probar localmente

1. Hacé una copia de respaldo de tu base antes de probar. Para probar datos reales, trabajá con una copia local de la base del VPS, nunca con la conexión del VPS. La clave `JWT_SECRET_KEY` debe ser la misma si querés comprobar credenciales cifradas de clientes.
2. Con el backend detenido, agregá en `backend/.env` una base separada para el email del vendedor (el archivo SQLite se creará en `backend/instance/`):

   ```dotenv
   CRM_SELLER_DATABASES='{"aureliano@example.com":"sqlite:///aureliano.db"}'
   ```

   Reemplazá el email por el que vaya a usar. No uses la ruta de tu base actual. Esta configuración debe estar disponible tanto al iniciar el servidor como al ejecutar el comando siguiente.
3. Desde `backend`, usando las mismas variables de base y secreto que el servidor, ejecutá el siguiente comando. Si usás `runback` con la configuración local predeterminada y el secreto no está definido en `.env`, antes ejecutá `export SQLALCHEMY_DATABASE_URI=sqlite:///crm.db` y `export JWT_SECRET_KEY="$(<instance/.jwt-secret)"` en esa terminal:

   ```bash
   .venv/bin/python -m flask --app app.run create-seller
   ```

   Ingresá el mismo email, el nombre y la contraseña solicitada sin mostrarla. El comando crea las tablas solo si la base del vendedor está vacía y copia únicamente las plantillas de acciones. No escribas la contraseña en archivos ni en el comando.
4. Reiniciá el backend. Entrá con tu cuenta: debés ver tus datos y poder seleccionar Aureliano. Ingresá con la cuenta de prueba: debe comenzar vacía. Cargá un cliente y comprobá que ambos puedan verlo en el espacio de Aureliano y que él no pueda ver tu cartera. Probá también agenda, pagos y exportaciones.

Para producción, creá una base PostgreSQL **nueva y vacía** para el vendedor y configurá su URL en `CRM_SELLER_DATABASES` en el entorno del servicio y del comando. Conservá `SQLALCHEMY_DATABASE_URI` y `JWT_SECRET_KEY` actuales. El comando no crea la base PostgreSQL en el servidor. No uses bases en memoria. Aplicá los cambios solo después de probar una copia y verificar que los respaldos se pueden restaurar.

Cada base de vendedor tiene su propio esquema: futuras migraciones de la aplicación también deben aplicarse a esas bases; el arranque actual solo actualiza automáticamente el esquema de la base principal. Antes de actualizar una instalación con vendedores, verificá la compatibilidad de todas las bases.

## Inicio rápido

En dos terminales, desde cualquier carpeta:

```bash
runback
runfront
```

`runback` crea el entorno Python, instala dependencias, inicializa SQLite y carga datos ficticios la primera vez. `runfront` instala las dependencias npm la primera vez. En la computadora abre `http://localhost:5173`. En un celular conectado a la misma red Wi-Fi, abre `http://IP-DE-LA-PC:5173`.

No hace falta activar `.venv`: `runback` usa directamente el Python del entorno virtual y mantiene Flask activo en esa terminal hasta presionar `Ctrl+C`.

La aplicación solicita iniciar sesión al abrir. Si la base local todavía no tiene un administrador, crealo desde la raíz del proyecto (la contraseña se solicita de forma oculta):

```bash
./createadmin
```

## Estructura

- `backend/app/__init__.py`: application factory y exportación de `db`.
- `backend/app/run.py`: punto de entrada para Gunicorn.
- `backend/models.py`: clientes, acciones, pagos, métricas, notas y plantillas.
- `backend/routes.py`: API REST y exportación CSV.
- `backend/seed.py`: datos de demostración y cronograma de retención.
- `frontend/src/App.jsx`: experiencia completa del CRM.
- `frontend/src/index.css`: sistema visual responsive.

## Verificación

```bash
cd backend && .venv/bin/pytest -q
cd frontend && npm run lint && npm run build
```

La base local se guarda en `backend/instance/crm.db`. Para reiniciar los datos, elimina ese archivo y ejecuta `./runback` nuevamente.

## Seguridad

Las credenciales de clientes se guardan con cifrado autenticado y se consultan mediante un endpoint separado, únicamente al abrir la pestaña correspondiente. No se incluyen en el detalle general ni en la exportación CSV. La clave se deriva de `JWT_SECRET_KEY`: conservá `backend/instance/.jwt-secret`, porque reemplazarla impide descifrar las credenciales existentes.
