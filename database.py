import sqlite3
from contextlib import contextmanager
from pathlib import Path

# База лежит рядом с этим файлом, независимо от папки запуска
DB_PATH = Path(__file__).parent / "users.db"


@contextmanager
def get_connection():
    """Открывает соединение, сам делает commit/rollback и закрывает его."""
    connection = sqlite3.connect(DB_PATH)
    try:
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def create_table():
    with get_connection() as connection:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                age INTEGER NOT NULL
            )
        """)


def save_user(user_id: int, name: str, age: int):
    """Создаёт пользователя или обновляет, если он уже есть."""
    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO users (user_id, name, age)
            VALUES (?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE
            SET name = excluded.name, age = excluded.age
            """,
            (user_id, name, age),
        )


def get_user(user_id: int):
    """Возвращает (user_id, name, age) или None."""
    with get_connection() as connection:
        return connection.execute(
            "SELECT user_id, name, age FROM users WHERE user_id = ?",
            (user_id,),
        ).fetchone()


def get_all_users():
    """Возвращает список (user_id, name, age)."""
    with get_connection() as connection:
        return connection.execute(
            "SELECT user_id, name, age FROM users ORDER BY name"
        ).fetchall()


def update_user(user_id: int, name: str, age: int):
    with get_connection() as connection:
        connection.execute(
            "UPDATE users SET name = ?, age = ? WHERE user_id = ?",
            (name, age, user_id),
        )


def count_users() -> int:
    with get_connection() as connection:
        return connection.execute("SELECT COUNT(*) FROM users").fetchone()[0]


def delete_user(user_id: int) -> bool:
    """Удаляет пользователя. True, если такой был."""
    with get_connection() as connection:
        cursor = connection.execute(
            "DELETE FROM users WHERE user_id = ?", (user_id,)
        )
        return cursor.rowcount > 0


# Запускается только командой `python database.py`, не при импорте из бота
if __name__ == "__main__":
    create_table()
    print(f"База данных готова: {DB_PATH}")