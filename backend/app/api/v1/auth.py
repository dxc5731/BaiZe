from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db
from app.core.security import create_access_token, hash_password, verify_password
from app.models.base import User
from app.schemas.auth import LoginRequest, RegisterRequest, TokenResponse, UserOut
from app.schemas.common import ApiResponse

router = APIRouter()


@router.post("/register", response_model=ApiResponse[TokenResponse])
async def register(payload: RegisterRequest, db: AsyncSession = Depends(get_db)):
    existing = await db.scalar(select(User).where(User.phone == payload.phone))
    if existing:
        raise HTTPException(status_code=409, detail="手机号已注册")
    user = User(phone=payload.phone, password_hash=hash_password(payload.password), nickname=payload.nickname)
    db.add(user)
    await db.commit()
    await db.refresh(user)
    return ApiResponse(data=TokenResponse(token=create_access_token(user.id), user=UserOut.model_validate(user)))


@router.post("/login", response_model=ApiResponse[TokenResponse])
async def login(payload: LoginRequest, db: AsyncSession = Depends(get_db)):
    user = await db.scalar(select(User).where(User.phone == payload.phone, User.deleted_at.is_(None)))
    if user is None or not verify_password(payload.password, user.password_hash):
        raise HTTPException(status_code=401, detail="手机号或密码错误")
    return ApiResponse(data=TokenResponse(token=create_access_token(user.id), user=UserOut.model_validate(user)))
