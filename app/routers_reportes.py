"""Reportes de ventas por nivel: director general, director comercial, supervisor de tiendas y gerente de tienda.
Todo sale de las lineas de venta cargadas (precio total, sin IVA) + maestro de almacenes + presupuesto mensual."""
from calendar import monthrange
from collections import defaultdict
from datetime import date
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession
from .database import get_db
from .models import Usuario, Almacen, VentaLinea, Presupuesto, Sucursal
from .seguridad import usuario_actual
from .routers_ventas import norm

router = APIRouter(prefix="/api/reportes", tags=["reportes"])

NIVELES = {"director_general": "Director general", "director_comercial": "Director comercial", "supervisor": "Supervisor de tiendas", "gerente": "Gerente de tienda"}
VER = {"admin", "consulta", "director_general", "director_comercial", "supervisor", "gerente", "sucursal"}


def mx(n):
    return "${:,.0f}".format(n or 0)


def pc(n):
    return "{:.0f}%".format(n) if n is not None else "s/d"


def canal_de(a: Almacen | None):
    if a is None:
        return "sin_maestro"
    t = norm(a.tipo)
    if t == "sucursal":
        return "sucursal"
    if "e-commerce" in t:
        return "ecommerce"
    return "otros"


@router.get("")
async def reporte(mes: str = "", nivel: str = "", supervisor: str = "", sucursal: str = "",
                  u: Usuario = Depends(usuario_actual), db: AsyncSession = Depends(get_db)):
    if u.rol not in VER:
        raise HTTPException(403, "No tienes acceso a los reportes")
    # ---- nivel y alcance ----
    if u.rol in ("admin", "consulta"):
        niv = nivel if nivel in NIVELES else "director_general"
    elif u.rol == "sucursal":
        niv = "gerente"
    else:
        niv = u.rol
    maestro = {a.codigo: a for a in (await db.execute(select(Almacen))).scalars()}
    sup_fijo = suc_fija = None
    if u.rol == "supervisor":
        sup_fijo = norm(u.nombre)
    elif u.rol in ("gerente", "sucursal"):
        s = await db.get(Sucursal, u.sucursal_id) if u.sucursal_id else None
        suc_fija = norm(s.nombre) if s else "__ninguna__"
    elif u.rol in ("admin", "consulta"):
        if niv == "supervisor" and supervisor:
            sup_fijo = norm(supervisor)
        if niv == "gerente" and sucursal:
            suc_fija = norm(sucursal)

    def en_alcance(a):
        if suc_fija:
            return a is not None and norm(a.nombre) == suc_fija
        if sup_fijo:
            return a is not None and norm(a.supervisor) == sup_fijo
        return True
    ver_red = not suc_fija and not sup_fijo  # director / admin ven tambien e-commerce y otros almacenes

    # ---- periodo ----
    ult = (await db.execute(select(func.max(VentaLinea.fecha)))).scalar_one()
    if not ult:
        return {"vacio": True, "nivel": niv, "nivel_nombre": NIVELES[niv], "relato": ["Aún no hay ventas cargadas. Sube el reporte de SAP en Administración → Ventas (carga)."]}
    mm = func.date_trunc("month", VentaLinea.fecha).label("m")
    meses = [m.date().isoformat()[:7] if hasattr(m, "date") else m.isoformat()[:7] for (m,) in (await db.execute(select(mm).group_by(mm).order_by(mm.desc()))).all()]
    try:
        y, m = (int(x) for x in (mes or ult.isoformat()[:7]).split("-"))
        d0 = date(y, m, 1)
    except ValueError:
        raise HTTPException(400, "Mes invalido (usa AAAA-MM)")
    d1 = date(y, m, monthrange(y, m)[1])
    lineas = (await db.execute(
        select(VentaLinea.fecha, VentaLinea.almacen, VentaLinea.serie, VentaLinea.doc_entry, VentaLinea.vendedor, VentaLinea.cod_articulo,
               VentaLinea.descripcion, VentaLinea.tipo_producto, VentaLinea.grupo, VentaLinea.cantidad, VentaLinea.precio_total)
        .where(VentaLinea.fecha >= d0, VentaLinea.fecha <= d1))).all()
    hasta = max((l.fecha for l in lineas), default=d0)
    dias_mes, dia_corte = d1.day, hasta.day
    esperado = dia_corte / dias_mes

    docs, suc, vend, cat, grp, prod, dia = defaultdict(float), {}, {}, defaultdict(float), defaultdict(float), {}, defaultdict(float)
    canal_tot = defaultdict(float)
    sin_maestro = set()
    for l in lineas:
        a = maestro.get(l.almacen)
        canal = canal_de(a)
        if canal == "sin_maestro":
            sin_maestro.add(l.almacen)
        t = float(l.precio_total)
        canal_tot[canal] += t if (ver_red or en_alcance(a)) else 0
        if not en_alcance(a) or (not ver_red and canal != "sucursal"):
            continue
        k = a.nombre if a and a.nombre else l.almacen
        s = suc.setdefault(k, {"sucursal": k, "supervisor": a.supervisor if a else None, "clasificacion": a.clasificacion if a else None, "canal": canal, "neto": 0.0, "docs": defaultdict(float)})
        s["neto"] += t
        s["docs"][(l.serie, l.doc_entry)] += t
        dia[l.fecha.isoformat()] += t
        cat[l.tipo_producto or "Sin tipo"] += t
        grp[l.grupo or "Sin grupo"] += t
        p = prod.setdefault(l.cod_articulo, {"sku": l.cod_articulo, "descripcion": l.descripcion, "neto": 0.0, "cantidad": 0.0})
        p["neto"] += t
        p["cantidad"] += float(l.cantidad)
        if l.vendedor:
            v = vend.setdefault(l.vendedor, {"vendedor": l.vendedor, "neto": 0.0, "docs": defaultdict(float)})
            v["neto"] += t
            v["docs"][(l.serie, l.doc_entry, k)] += t

    pres = {norm(s): float(x) for s, x in (await db.execute(select(Presupuesto.sucursal, Presupuesto.monto).where(Presupuesto.mes == d0))).all()}
    tickets = lambda docs_: sum(1 for x in docs_.values() if x > 0)
    filas = []
    for s in suc.values():
        tk = tickets(s["docs"])
        pr = pres.get(norm(s["sucursal"])) if s["canal"] == "sucursal" else None
        filas.append({"sucursal": s["sucursal"], "supervisor": s["supervisor"], "clasificacion": s["clasificacion"], "canal": s["canal"], "neto": round(s["neto"], 2),
                      "tickets": tk, "ticket_prom": round(s["neto"] / tk, 2) if tk else None, "presupuesto": pr,
                      "avance": round(s["neto"] / pr * 100, 1) if pr else None,
                      "vs_esperado": round(s["neto"] / (pr * esperado) * 100, 1) if pr else None})
    filas.sort(key=lambda f: -f["neto"])
    tiendas = [f for f in filas if f["canal"] == "sucursal"]
    # tiendas del alcance sin ventas cargadas (para saber que falta subir o que no vendieron)
    en_filas = {norm(f["sucursal"]) for f in filas}
    sin_venta = sorted(a.nombre for a in maestro.values() if canal_de(a) == "sucursal" and norm(a.estatus) not in ("inactiva",) and en_alcance(a)
                       and norm(a.nombre) not in en_filas and "cerrada" not in norm(a.tipo))
    neto_t = sum(f["neto"] for f in tiendas)
    pres_t = sum(f["presupuesto"] for f in tiendas if f["presupuesto"])
    neto_con_pres = sum(f["neto"] for f in tiendas if f["presupuesto"])
    tk_t = sum(f["tickets"] for f in tiendas)
    kp = {"neto": round(neto_t, 2), "tickets": tk_t, "ticket_prom": round(neto_t / tk_t, 2) if tk_t else None, "presupuesto": round(pres_t, 2) or None,
          "avance": round(neto_con_pres / pres_t * 100, 1) if pres_t else None,
          "vs_esperado": round(neto_con_pres / (pres_t * esperado) * 100, 1) if pres_t else None,
          "tiendas_con_venta": len(tiendas), "dias_cargados": len({l.fecha for l in lineas})}
    sups = defaultdict(lambda: {"neto": 0.0, "pres": 0.0, "pres_neto": 0.0, "tiendas": 0, "tickets": 0})
    for f in tiendas:
        s = sups[f["supervisor"] or "Sin supervisor"]
        s["neto"] += f["neto"]; s["tiendas"] += 1; s["tickets"] += f["tickets"]
        if f["presupuesto"]:
            s["pres"] += f["presupuesto"]; s["pres_neto"] += f["neto"]
    supervisores = sorted(({"supervisor": k, "neto": round(v["neto"], 2), "tiendas": v["tiendas"], "tickets": v["tickets"], "presupuesto": round(v["pres"], 2) or None,
                            "avance": round(v["pres_neto"] / v["pres"] * 100, 1) if v["pres"] else None,
                            "vs_esperado": round(v["pres_neto"] / (v["pres"] * esperado) * 100, 1) if v["pres"] else None} for k, v in sups.items()), key=lambda x: -x["neto"])
    vendedores = sorted(({"vendedor": v["vendedor"], "neto": round(v["neto"], 2), "tickets": tickets(v["docs"])} for v in vend.values()), key=lambda x: -x["neto"])[:15]
    top_prod = sorted(({**p, "neto": round(p["neto"], 2), "cantidad": round(p["cantidad"], 2)} for p in prod.values()), key=lambda x: -x["neto"])[:10]
    categorias = sorted(({"nombre": k, "neto": round(v, 2)} for k, v in cat.items()), key=lambda x: -x["neto"])
    grupos = sorted(({"nombre": k, "neto": round(v, 2)} for k, v in grp.items()), key=lambda x: -x["neto"])[:8]
    dias = [{"fecha": k, "neto": round(v, 2)} for k, v in sorted(dia.items())]

    # ---- relato (reglas, no IA: siempre explica de donde sale cada frase) ----
    R = []
    corte = f"{hasta.day} de {['enero','febrero','marzo','abril','mayo','junio','julio','agosto','septiembre','octubre','noviembre','diciembre'][m-1]}"
    alcance_txt = {"gerente": "tu tienda", "supervisor": "tu zona"}.get(niv, "la red")
    if not tiendas:
        R.append("No hay ventas de tiendas cargadas en este periodo para el alcance seleccionado.")
    else:
        R.append(f"Con {kp['dias_cargados']} día(s) de venta cargados (corte al {corte}), {alcance_txt} {'llevas' if False else 'lleva'} {mx(neto_t)} de venta neta en {len(tiendas)} tienda(s), con {tk_t} tickets y ticket promedio de {mx(kp['ticket_prom'])}.")
        if kp["avance"] is not None:
            tono = "por encima" if kp["vs_esperado"] >= 100 else "por debajo"
            R.append(f"Presupuesto del mes: {mx(pres_t)}. Avance {pc(kp['avance'])}; a un ritmo lineal de {pc(esperado*100)} del mes se esperaría llevar {mx(pres_t*esperado)}, así que {"vas" if niv == "gerente" else "va"} {tono} de lo esperado ({pc(kp['vs_esperado'])}).")
        top = tiendas[0]
        if neto_t > 0 and niv in ("director_general", "director_comercial", "supervisor"):
            R.append(f"La tienda con más venta es {top['sucursal']} con {mx(top['neto'])} ({pc(top['neto']/neto_t*100)} del total).")
            con = [f for f in tiendas if f["vs_esperado"] is not None]
            if con:
                bajo = sorted(con, key=lambda f: f["vs_esperado"])[:3]
                R.append("Más rezagadas contra lo esperado: " + "; ".join(f"{f['sucursal']} ({pc(f['vs_esperado'])})" for f in bajo) + ".")
        if niv in ("director_general", "director_comercial") and supervisores:
            cs = [s for s in supervisores if s["vs_esperado"] is not None]
            if cs:
                mejor, peor = max(cs, key=lambda s: s["vs_esperado"]), min(cs, key=lambda s: s["vs_esperado"])
                R.append(f"Por supervisor, {mejor['supervisor']} va mejor ({pc(mejor['vs_esperado'])} de lo esperado) y {peor['supervisor']} más abajo ({pc(peor['vs_esperado'])}).")
        if niv == "gerente":
            if vendedores:
                R.append(f"Tu mejor vendedor del periodo es {vendedores[0]['vendedor']} con {mx(vendedores[0]['neto'])}.")
        if categorias and sum(c['neto'] for c in categorias) > 0:
            c0 = categorias[0]
            R.append(f"Por tipo de producto, {c0['nombre']} concentra {pc(c0['neto']/sum(c['neto'] for c in categorias)*100)} de la venta.")
        if top_prod and niv in ("director_comercial", "supervisor", "gerente"):
            R.append(f"Producto más vendido por importe: {top_prod[0]['descripcion']} ({mx(top_prod[0]['neto'])}).")
    if ver_red:
        ec, ot = canal_tot.get("ecommerce", 0), canal_tot.get("otros", 0)
        if ec:
            R.append(f"Plataformas digitales (almacenes e-commerce): {mx(ec)} en el periodo, {pc(ec/(neto_t+ec)*100) if neto_t+ec else 's/d'} de la venta total.")
        if ot:
            R.append(f"Otros almacenes (ventas empresariales, aduana, etc.): {mx(ot)}; no cuentan para tiendas.")
    if sin_venta and ver_red:
        R.append(f"{len(sin_venta)} tienda(s) activas sin venta cargada en el periodo: {', '.join(sin_venta[:8])}{'…' if len(sin_venta) > 8 else ''}. Revisa si falta subir su información.")
    avisos = []
    if sin_maestro:
        avisos.append("Almacenes sin maestro (no clasificados): " + ", ".join(sorted(sin_maestro)))
    avisos.append("Aún no hay comparativo contra el año anterior ni margen: faltan el historial 2025 y los costos por SKU.")
    return {"vacio": False, "nivel": niv, "nivel_nombre": NIVELES[niv], "mes": f"{y}-{m:02d}", "meses": meses, "corte": hasta.isoformat(), "esperado_pct": round(esperado * 100, 1),
            "kpis": kp, "relato": R, "tiendas": filas if ver_red else tiendas, "supervisores": supervisores if niv in ("director_general", "director_comercial") else [],
            "vendedores": vendedores if niv in ("supervisor", "gerente") else [], "productos": top_prod, "categorias": categorias, "grupos": grupos, "dias": dias,
            "canales": {k: round(v, 2) for k, v in canal_tot.items()} if ver_red else {}, "avisos": avisos,
            "opciones": {"supervisores": sorted({a.supervisor for a in maestro.values() if a.supervisor}), "sucursales": sorted(a.nombre for a in maestro.values() if canal_de(a) == "sucursal" and a.nombre)} if u.rol in ("admin", "consulta") else None}
