from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from .. import crud, models, schemas
from ..core.security import create_access_token, hash_password, verify_password
from ..database import get_db
from ..dependencies import get_current_user
from ..services.rate_limit import rate_limiter

router = APIRouter(prefix="/api/auth", tags=["auth"])


def _token_response(user: models.User) -> schemas.Token:
    access_token, expires_in = create_access_token(user.email)
    return schemas.Token(access_token=access_token, expires_in=expires_in, user=schemas.UserOut.model_validate(user))


@router.post("/register", response_model=schemas.Token, status_code=status.HTTP_201_CREATED)
async def register_user(
    payload: schemas.UserCreate,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> schemas.Token:
    await rate_limiter.check("register", request)

    existing_user = await crud.get_user_by_email(db, payload.email)
    if existing_user is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="An account with this email already exists")

    try:
        user = await crud.create_user(db, email=payload.email, hashed_password=hash_password(payload.password))
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="An account with this email already exists") from exc

    return _token_response(user)


@router.post("/login", response_model=schemas.Token)
async def login_user(
    request: Request,
    form_data: OAuth2PasswordRequestForm = Depends(),
    db: AsyncSession = Depends(get_db),
) -> schemas.Token:
    await rate_limiter.check("login", request)

    user = await crud.get_user_by_email(db, form_data.username)
    if user is None or not verify_password(form_data.password, user.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )

    return _token_response(user)


@router.get("/me", response_model=schemas.UserOut)
async def read_current_user(current_user: models.User = Depends(get_current_user)) -> models.User:
    return current_user
