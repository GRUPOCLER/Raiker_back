# Raiker - Solicitud de descuentos (backend)

FastAPI + SQLAlchemy async + PostgreSQL. Flujo: sucursal solicita -> gerente autoriza o rechaza -> encargado de zona aplica.

## Variables de entorno (Railway)
- `DATABASE_URL` (plugin Postgres de Railway)
- `JWT_SECRET` (cadena larga y fija; sin ella las sesiones se pierden al reiniciar)
- `ADMIN_PASSWORD` (crea el primer administrador si no hay usuarios) y opcional `ADMIN_USER` (default `admin`)
- `CORS_ORIGINS` (URL del front, separadas por coma; default `*`)

## Arranque local
`pip install -r requirements.txt && uvicorn app.main:app --reload`

Al iniciar crea tablas, las 47 sucursales y el catalogo (`data/catalogo.json`, generado con `scripts/build_catalog.py`).

## Reglas
- Folio SDE-0001 consecutivo (contador atomico en BD). Nadie valida lo que capturo.
- Rechazada no se edita: se crea una nueva ligada (`previa_id`).
- Autorizada vence al terminar el dia (America/Mexico_City) -> `vencida`.
- Margenes: descuento maximo % general/grupo/familia (familia > grupo > general). Si el monto excede, el gerente debe confirmar.
- Precios de lista: `POST /api/admin/precios/importar` (xlsx/csv con SKU y Precio).
