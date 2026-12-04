import sys
import warnings
from getpass import GetPassWarning, getpass
from sqlite3 import SQLITE_CONSTRAINT_UNIQUE

from pydantic import TypeAdapter, ValidationError
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from app.config import Settings
from app.database import create_database
from app.repositories.users import UserRepository
from app.schemas.auth import Username
from app.security import hash_password


def main() -> int:
    try:
        username = TypeAdapter(Username).validate_python(input("Имя пользователя: "))
        with warnings.catch_warnings():
            warnings.simplefilter("error", GetPassWarning)
            password = getpass("Пароль: ")
            confirmation = getpass("Подтвердите пароль: ")
    except ValidationError:
        print("Имя пользователя должно содержать от 1 до 100 символов.", file=sys.stderr)
        return 1
    except (EOFError, KeyboardInterrupt, GetPassWarning):
        print("Требуется интерактивный ввод пароля без отображения символов.", file=sys.stderr)
        return 1

    if password != confirmation:
        print("Пароли не совпадают.", file=sys.stderr)
        return 1

    try:
        password_hash = hash_password(password)
    except ValueError:
        print("Введите корректный пароль длиной от 12 до 128 символов.", file=sys.stderr)
        return 1

    engine, session_factory = create_database(Settings().database_url)
    try:
        with session_factory.begin() as session:
            UserRepository(session).create(username=username, password_hash=password_hash)
    except IntegrityError as error:
        if getattr(error.orig, "sqlite_errorcode", None) == SQLITE_CONSTRAINT_UNIQUE:
            print("Сотрудник с таким именем уже существует.", file=sys.stderr)
        else:
            print("Не удалось сохранить сотрудника.", file=sys.stderr)
        return 1
    except SQLAlchemyError:
        print(
            "Не удалось сохранить сотрудника. Проверьте подключение и инициализацию базы.",
            file=sys.stderr,
        )
        return 1
    finally:
        engine.dispose()

    print("Сотрудник создан.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
