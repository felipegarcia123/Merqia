# Compre Fácil

MVP de punto de venta y análisis comercial con Next.js, FastAPI y PostgreSQL.
La aplicación presenta un único supermercado con **datos de demostración**:
7.676 productos con sus códigos de barras y un escenario comercial simulado
de 60 días, del 12 de octubre al 10 de diciembre de 2026. La base histórica
original y sus respaldos permanecen separados.

## Ejecución local

En Windows, con Docker Desktop y Tailscale ya configurados:

```powershell
& .\scripts\start-original-local.ps1 -NoBrowser
```

La web se abre en `http://localhost:3001`. Para publicar cambios locales use
`-Rebuild`. La API y las bases no publican puertos. No ejecute `docker compose
down -v` ni regenere el catálogo. El laboratorio de `3003` queda detenido.

## Indicadores de referencia

El escenario validado contiene 6.495 tickets en 60 fechas consecutivas,
COP $147.726.066 de ventas brutas, COP $147.481.966 de ventas netas y
COP $36.459.863 de utilidad bruta. Los 60 cierres de caja tienen diferencia
cero. El inventario inicial es supuesto, por lo que capital, cobertura y
reposición son indicadores de demostración, no evidencia de existencias reales.

## Despliegue

`vercel.json` define un frontend Next.js público y un backend FastAPI privado
mediante Vercel Services. El backend usa una base Neon exclusiva de demostración,
con conexión PostgreSQL cifrada y `NullPool`. La sesión web se firma con una
clave del servidor y el contexto del chat se persiste en Neon. El acceso por
código, el token interno del backend y el límite diario de consultas de IA se
exigen en el despliegue público. No se habilita el acceso automático de localhost.

Antes de publicar, hay que cargar en Neon una copia depurada del escenario,
aplicar `demo/mvp_neon_sessions.sql` y configurar en Vercel las variables
`DATABASE_URL`, `MVP_API_TOKEN`, `MVP_PUBLIC_DEPLOYMENT=true`,
`MVP_SINGLE_STORE_ENABLED=true`, `NEXT_PUBLIC_MVP_SINGLE_STORE_ENABLED=true`,
`DEMO_ACCESS_ENABLED=true`, `BUSINESS_AI_UI_ACCESS_CODE`,
`BUSINESS_AI_SESSION_SECRET`, `COMMERCIAL_HORIZON_ENABLED=true`,
`HORIZON_AGENT_REAL_ENABLED=true` y `BUSINESS_AGENT_OPENAI_API_KEY`.
Las credenciales sólo se guardan como secretos de entorno. No exporte
`demo/.runtime`, la base histórica original ni respaldos.

## Validación

`demo/mvp_daily_reports.py` concilia los 60 informes; `demo/insight001_contract.py`
comprueba el motor comercial; `demo/mvp_llm_evaluate.py` ejecuta las 10
preguntas autorizadas con límite de costo; `apps/web/scripts/mvp-final-ui.mjs`
comprueba escritorio y móvil sin crear transacciones.
