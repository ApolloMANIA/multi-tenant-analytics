from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import (
    create_access_token,
    hash_password,
    lookup_user_row,
    verify_password,
)
from app.database import get_db
from app.deps import AdminUser, CurrentUser, RLSSession
from app.models import Tenant, User
from app.schemas import LoginRequest, RegisterRequest, TenantOut, Token, UserOut

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/login", response_model=Token)
def login(body: LoginRequest, db: Session = Depends(get_db)) -> Token:
    row = lookup_user_row(db, body.email)
    if not row or not verify_password(body.password, row["hashed_password"]):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials")

    token = create_access_token(
        {
            "sub": str(row["id"]),
            "tenant_id": str(row["tenant_id"]),
            "role": str(row["role"]),
            "is_platform_admin": bool(row["is_platform_admin"]),
            "email": row["email"],
            "full_name": row["full_name"],
        }
    )
    return Token(access_token=token)


@router.post("/register", response_model=UserOut, status_code=status.HTTP_201_CREATED)
def register(body: RegisterRequest, payload: AdminUser, db: RLSSession) -> UserOut:
    """Admins add users to their own tenant; platform admins can name another one."""
    tenant_id = UUID(payload.tenant_id)
    if body.tenant_slug:
        # RLS hides other tenants from everyone but platform admins.
        tenant = db.execute(select(Tenant).where(Tenant.slug == body.tenant_slug)).scalar_one_or_none()
        if tenant is None:
            raise HTTPException(status_code=404, detail="Tenant not found")
        tenant_id = tenant.id

    if lookup_user_row(db, body.email):
        raise HTTPException(status_code=409, detail="Email already registered")

    user = User(
        tenant_id=tenant_id,
        email=body.email.lower(),
        full_name=body.full_name,
        hashed_password=hash_password(body.password),
        role=body.role,
        is_platform_admin=False,
    )
    db.add(user)
    db.flush()
    db.refresh(user)
    return UserOut.model_validate(user)


@router.get("/me", response_model=UserOut)
def me(payload: CurrentUser, db: RLSSession) -> UserOut:
    user = db.get(User, UUID(payload.sub))
    if user is None:
        raise HTTPException(status_code=404, detail="User not found")
    return UserOut.model_validate(user)


@router.get("/tenants", response_model=list[TenantOut])
def list_tenants(
    db: RLSSession,
    payload: AdminUser,
) -> list[TenantOut]:
    rows = db.execute(select(Tenant).order_by(Tenant.name)).scalars().all()
    return [TenantOut.model_validate(t) for t in rows]
