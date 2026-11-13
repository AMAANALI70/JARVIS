from ..config import settings
from .store import Store

store = Store(settings.db_path)
