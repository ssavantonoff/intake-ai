from app import models  # noqa: F401  # Регистрирует модели в Base.metadata.
from app.config import Settings
from app.database import Base, create_database


def main() -> None:
    engine, _ = create_database(Settings().database_url)
    try:
        Base.metadata.create_all(engine)
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
