from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from ...db.session import get_db, get_read_db
from ...repositories.url_repository import URLRepository
from ...services.analytics_service import AnalyticsService, analytics_buffer
from ...services.auth_service import AuthService
from ...services.url_service import URLService


def get_repository(db: AsyncSession = Depends(get_db)) -> URLRepository:
    return URLRepository(db)


def get_read_repository(db: AsyncSession = Depends(get_read_db)) -> URLRepository:
    return URLRepository(db)


def get_auth_service(repo: URLRepository = Depends(get_repository)) -> AuthService:
    return AuthService(repo)


def get_url_service(repo: URLRepository = Depends(get_repository)) -> URLService:
    return URLService(repo, analytics_buffer)


def get_url_read_service(repo: URLRepository = Depends(get_read_repository)) -> URLService:
    return URLService(repo, analytics_buffer)


def get_analytics_service(repo: URLRepository = Depends(get_read_repository)) -> AnalyticsService:
    return AnalyticsService(repo, analytics_buffer)
