"""Accès MySQL : pool de connexions, transactions et création du schéma."""

import logging
import time
from collections.abc import Iterator
from contextlib import contextmanager
from functools import lru_cache
from typing import Any

import mysql.connector
from mysql.connector.pooling import MySQLConnectionPool

from config import get_settings

logger = logging.getLogger(__name__)

SCHEMA = (
    """
    CREATE TABLE IF NOT EXISTS users (
        id INT AUTO_INCREMENT PRIMARY KEY,
        email VARCHAR(191) NOT NULL UNIQUE,
        name VARCHAR(255) NOT NULL,
        hashed_password VARCHAR(255) NOT NULL,
        disabled BOOLEAN DEFAULT FALSE
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS conversations (
        id INT AUTO_INCREMENT PRIMARY KEY,
        title VARCHAR(255),
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
        user_email VARCHAR(255),
        status VARCHAR(20) DEFAULT 'en_cours',
        session_id CHAR(36) NULL UNIQUE,
        state JSON NULL,
        updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
        INDEX idx_conversations_user (user_email)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS messages (
        id INT AUTO_INCREMENT PRIMARY KEY,
        conversation_id INT,
        text TEXT,
        is_user BOOLEAN,
        timestamp DATETIME DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE CASCADE
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS commandes (
        id INT AUTO_INCREMENT PRIMARY KEY,
        nom VARCHAR(50) NOT NULL,
        type_viande VARCHAR(50),
        legumes TEXT,
        sauces TEXT,
        taille VARCHAR(20),
        table_numero INT,
        quantite INT NOT NULL DEFAULT 1,
        prix_total INT NULL,
        note VARCHAR(500) NULL,
        conversation_id INT,
        user_email VARCHAR(255) NOT NULL,
        created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE SET NULL,
        FOREIGN KEY (user_email) REFERENCES users(email) ON DELETE CASCADE ON UPDATE CASCADE
    )
    """,
)

# Migration des bases créées par une version antérieure.
ADDED_COLUMNS = (
    ("commandes", "created_at", "DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP"),
    ("commandes", "quantite", "INT NOT NULL DEFAULT 1"),
    ("commandes", "prix_total", "INT NULL"),
    ("commandes", "note", "VARCHAR(500) NULL"),
    ("conversations", "session_id", "CHAR(36) NULL UNIQUE"),
    ("conversations", "state", "JSON NULL"),
    (
        "conversations",
        "updated_at",
        "DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP",
    ),
)


@lru_cache
def _pool() -> MySQLConnectionPool:
    s = get_settings()
    return MySQLConnectionPool(
        pool_name="chatrestaurant",
        pool_size=10,
        host=s.db_host,
        port=s.db_port,
        user=s.db_user,
        password=s.db_password.get_secret_value(),
        database=s.db_name,
        charset="utf8mb4",
        time_zone="+00:00",
        connection_timeout=5,
    )


@contextmanager
def db_cursor() -> Iterator[Any]:
    """Curseur dictionnaire dans une transaction : commit si tout va bien, sinon rollback."""
    conn = _pool().get_connection()
    try:
        cursor = conn.cursor(dictionary=True)
        try:
            yield cursor
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            cursor.close()
    finally:
        conn.close()


def database_ready() -> bool:
    try:
        with db_cursor() as cursor:
            cursor.execute("SELECT 1 AS ok")
            cursor.fetchone()
        return True
    except mysql.connector.Error:
        return False


def init_db(attempts: int = 15, delay: float = 2) -> None:
    """Crée le schéma, en attendant que MySQL soit prêt au démarrage."""
    for attempt in range(1, attempts + 1):
        try:
            with db_cursor() as cursor:
                for statement in SCHEMA:
                    cursor.execute(statement)
                for table, column, definition in ADDED_COLUMNS:
                    _add_missing_column(cursor, table, column, definition)
                cursor.execute(
                    "UPDATE conversations SET session_id = UUID() WHERE session_id IS NULL"
                )
            return
        except mysql.connector.Error as exc:
            logger.warning("database_not_ready", extra={"attempt": attempt, "errno": exc.errno})
            if attempt == attempts:
                raise
            time.sleep(delay)


def _add_missing_column(cursor: Any, table: str, column: str, definition: str) -> None:
    cursor.execute(
        """
        SELECT COUNT(*) AS n FROM information_schema.columns
        WHERE table_schema = DATABASE() AND table_name = %s AND column_name = %s
        """,
        (table, column),
    )
    if cursor.fetchone()["n"] == 0:
        # Identifiants issus de la constante ADDED_COLUMNS, jamais d'une saisie.
        cursor.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


def delete_expired_sessions(ttl_hours: int) -> int:
    """Efface les conversations inactives sans commande. Les commandes sont conservées."""
    with db_cursor() as cursor:
        cursor.execute(
            "DELETE FROM conversations WHERE status = 'en_cours' "
            "AND updated_at < NOW() - INTERVAL %s HOUR",
            (ttl_hours,),
        )
        return cursor.rowcount
