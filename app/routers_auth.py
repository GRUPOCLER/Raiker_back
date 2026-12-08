from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from .database import get_db
from .models import Usuario, Sucursal
from .seguridad import check_pw, hash_pw, crear_token, usuario_actual

router = APIRouter(prefix="/api/auth", tags=["auth"])


class LoginIn(BaseModel):
    usuario: str
    password: str


class CambioIn(BaseModel):
    actual: str
    nueva: str


def perfil(u: Usuario, suc: str | None):
    return {"id": u.id, "usuario": u.usuario, "nombre": u.nombre, "rol": u.rol, "sucursal_id": u.sucursal_id,
            "sucursal": suc, "zona_id": u.zona_id, "debe_cambiar": u.debe_cambiar}


@router.post("/login")
async def login(d: LoginIn, db: AsyncSession = Depends(get_db)):
    u = (await db.execute(select(Usuario).where(Usuario.usuario == d.usuario.strip().lower()))).scalar_one_or_none()
    if not u or not u.activo or not check_pw(d.password, u.password_hash):
        raise HTTPException(401, "Usuario o contraseña incorrectos")
    s = await db.get(Sucursal, u.sucursal_id) if u.sucursal_id else None
    return {"token": crear_token(u.id), "usuario": perfil(u, s.nombre if s else None)}


@router.get("/yo")
async def yo(u: Usuario = Depends(usuario_actual), db: AsyncSession = Depends(get_db)):
    s = await db.get(Sucursal, u.sucursal_id) if u.sucursal_id else None
    return perfil(u, s.nombre if s else None)


@router.post("/cambiar-password")
async def cambiar(d: CambioIn, u: Usuario = Depends(usuario_actual), db: AsyncSession = Depends(get_db)):
    if not check_pw(d.actual, u.password_hash):
        raise HTTPException(400, "La contraseña actual no coincide")
    if len(d.nueva) < 8:
        raise HTTPException(400, "La contraseña nueva debe tener al menos 8 caracteres")
    u.password_hash = hash_pw(d.nueva)
    u.debe_cambiar = False
    await db.commit()
    return {"ok": True}
