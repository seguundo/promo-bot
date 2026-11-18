"""Banco SQLite: usuários, alertas, configurações, histórico de preços e avisos enviados."""
from __future__ import annotations

import json
import secrets
import sqlite3
import time

from parsing import AlertSpec


class Storage:
    def __init__(self, path: str = "promobot.db"):
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(
            """
            CREATE TABLE IF NOT EXISTS alerts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                terms TEXT NOT NULL,
                max_price REAL,
                excludes TEXT NOT NULL DEFAULT '[]',
                created REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS sent (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts REAL NOT NULL,
                kind TEXT NOT NULL,
                chat TEXT,
                price REAL,
                text TEXT
            );
            -- histórico de preços de tudo que passa pelos grupos
            CREATE TABLE IF NOT EXISTS offers (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts REAL NOT NULL,
                chat_id INTEGER,
                msg_id INTEGER,
                head TEXT NOT NULL,
                tokens TEXT NOT NULL,
                title TEXT NOT NULL,
                price REAL NOT NULL,
                discount REAL,
                UNIQUE (chat_id, msg_id)
            );
            CREATE INDEX IF NOT EXISTS offers_head ON offers (head, ts);
            CREATE INDEX IF NOT EXISTS offers_chat ON offers (chat_id, ts);
            -- quantas mensagens cada grupo manda e quantas têm preço
            CREATE TABLE IF NOT EXISTS chats (
                chat_id INTEGER PRIMARY KEY,
                title TEXT,
                total INTEGER NOT NULL DEFAULT 0,
                priced INTEGER NOT NULL DEFAULT 0
            );
            -- mensagens já vistas (sobrevive a reinícios)
            CREATE TABLE IF NOT EXISTS seen (
                hash TEXT PRIMARY KEY,
                ts REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS muted (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                tokens TEXT NOT NULL,
                title TEXT,
                until REAL NOT NULL
            );
            -- amigos que usam o bot
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                name TEXT,
                added REAL NOT NULL
            );
            """
        )
        # colunas que versões antigas não tinham
        self._add_columns("alerts", {"min_price": "REAL", "user_id": "INTEGER"})
        self._add_columns("sent", {"chat_id": "INTEGER", "tokens": "TEXT", "title": "TEXT", "reason": "TEXT",
                                   "user_id": "INTEGER", "queued": "INTEGER NOT NULL DEFAULT 0"})
        self._add_columns("muted", {"user_id": "INTEGER"})
        self._add_columns("offers", {"url": "TEXT", "pid": "TEXT"})
        self._add_columns("chats", {"learned": "INTEGER NOT NULL DEFAULT 0", "last_msg_id": "INTEGER"})
        self._add_columns("sent", {"src_msg_id": "INTEGER", "bot_msg_id": "INTEGER", "pid": "TEXT"})
        self.db.executescript(
            """
            CREATE INDEX IF NOT EXISTS offers_pid ON offers (pid, ts);
            CREATE INDEX IF NOT EXISTS sent_src ON sent (chat_id, src_msg_id);
            -- cupons de loja vistos (para calibrar quantos avisar por dia)
            CREATE TABLE IF NOT EXISTS coupons (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts REAL NOT NULL,
                chat_id INTEGER,
                msg_id INTEGER,
                signature TEXT NOT NULL,
                codes TEXT,
                score REAL NOT NULL,
                UNIQUE (chat_id, msg_id)
            );
            -- links curtos já abertos (link -> código do produto)
            CREATE TABLE IF NOT EXISTS links (
                url TEXT PRIMARY KEY,
                pid TEXT,
                ts REAL NOT NULL
            );
            """
        )
        # limpa histórico antigo
        self.db.execute("DELETE FROM offers WHERE ts < ?", (time.time() - 90 * 86400,))
        self.db.execute("DELETE FROM seen WHERE ts < ?", (time.time() - 3 * 86400,))
        self.db.commit()

    def _add_columns(self, table: str, cols: dict[str, str]) -> None:
        have = {r["name"] for r in self.db.execute(f"PRAGMA table_info({table})")}
        for col, kind in cols.items():
            if col not in have:
                self.db.execute(f"ALTER TABLE {table} ADD COLUMN {col} {kind}")
        self.db.commit()

    def claim_owner(self, owner_id: int) -> None:
        """Dados de antes do modo multiusuário pertencem ao dono do bot."""
        for table in ("alerts", "sent", "muted"):
            self.db.execute(f"UPDATE {table} SET user_id = ? WHERE user_id IS NULL", (owner_id,))
        self.db.commit()

    # ---- usuários (amigos) e convites
    def add_user(self, user_id: int, name: str) -> None:
        self.db.execute(
            "INSERT OR REPLACE INTO users (user_id, name, added) VALUES (?, ?, ?)", (user_id, name, time.time())
        )
        self.db.commit()

    def remove_user(self, user_id: int) -> bool:
        cur = self.db.execute("DELETE FROM users WHERE user_id = ?", (user_id,))
        self.db.execute("DELETE FROM alerts WHERE user_id = ?", (user_id,))
        self.db.execute("DELETE FROM muted WHERE user_id = ?", (user_id,))
        self.db.execute("DELETE FROM settings WHERE key LIKE ?", (f"u:{user_id}:%",))
        self.db.commit()
        return cur.rowcount > 0

    def list_users(self) -> list[sqlite3.Row]:
        return self.db.execute("SELECT * FROM users ORDER BY added").fetchall()

    def is_user(self, user_id: int) -> bool:
        return self.db.execute("SELECT 1 FROM users WHERE user_id = ?", (user_id,)).fetchone() is not None

    def new_invite(self, days: float = 7) -> str:
        code = secrets.token_urlsafe(9).replace("-", "x").replace("_", "y")
        self.set(f"convite:{code}", str(time.time() + days * 86400))
        return code

    def use_invite(self, code: str) -> bool:
        """Convite vale uma vez só e expira."""
        key = f"convite:{code}"
        until = float(self.get(key, "0"))
        self.db.execute("DELETE FROM settings WHERE key = ?", (key,))
        self.db.commit()
        return until > time.time()

    # ---- alertas
    def add_alert(self, spec: AlertSpec, user_id: int) -> int:
        cur = self.db.execute(
            "INSERT INTO alerts (terms, max_price, excludes, created, min_price, user_id) VALUES (?, ?, ?, ?, ?, ?)",
            (json.dumps(spec.terms), spec.max_price, json.dumps(spec.excludes), time.time(), spec.min_price, user_id),
        )
        self.db.commit()
        return cur.lastrowid

    def remove_alert(self, alert_id: int, user_id: int) -> bool:
        cur = self.db.execute("DELETE FROM alerts WHERE id = ? AND user_id = ?", (alert_id, user_id))
        self.db.commit()
        return cur.rowcount > 0

    def list_alerts(self, user_id: int | None = None) -> list[tuple[int, AlertSpec]]:
        if user_id is None:
            rows = self.db.execute("SELECT * FROM alerts ORDER BY id").fetchall()
        else:
            rows = self.db.execute("SELECT * FROM alerts WHERE user_id = ? ORDER BY id", (user_id,)).fetchall()
        return [
            (
                r["id"],
                AlertSpec(
                    terms=json.loads(r["terms"]),
                    max_price=r["max_price"],
                    excludes=json.loads(r["excludes"]),
                    min_price=r["min_price"],
                ),
            )
            for r in rows
        ]

    # ---- configurações
    def get(self, key: str, default: str) -> str:
        row = self.db.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else default

    def set(self, key: str, value: str) -> None:
        self.db.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )
        self.db.commit()

    # ---- avisos enviados
    def log_sent(self, kind: str, chat: str, price: float | None, text: str, chat_id: int | None = None,
                 tokens: list[str] | None = None, title: str | None = None, reason: str | None = None,
                 user_id: int | None = None, queued: bool = False, src_msg_id: int | None = None,
                 pid: str | None = None) -> int:
        cur = self.db.execute(
            "INSERT INTO sent (ts, kind, chat, price, text, chat_id, tokens, title, reason, user_id, queued, "
            "src_msg_id, pid) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (time.time(), kind, chat, price, text[:2000], chat_id, " ".join(tokens or []), title, reason,
             user_id, 1 if queued else 0, src_msg_id, pid),
        )
        self.db.commit()
        return cur.lastrowid

    def last_sent(self, user_id: int) -> sqlite3.Row | None:
        return self.db.execute(
            "SELECT * FROM sent WHERE kind != 'teste' AND user_id = ? ORDER BY id DESC LIMIT 1", (user_id,)
        ).fetchone()

    def get_sent(self, sent_id: int) -> sqlite3.Row | None:
        return self.db.execute("SELECT * FROM sent WHERE id = ?", (sent_id,)).fetchone()

    def queued_for(self, user_id: int) -> list[sqlite3.Row]:
        return self.db.execute(
            "SELECT * FROM sent WHERE user_id = ? AND queued = 1 ORDER BY ts", (user_id,)
        ).fetchall()

    def mark_delivered(self, ids: list[int]) -> None:
        self.db.executemany("UPDATE sent SET queued = 0 WHERE id = ?", [(i,) for i in ids])
        self.db.commit()

    def count_sent_since(self, seconds: float, user_id: int | None = None) -> int:
        q = "SELECT COUNT(*) AS n FROM sent WHERE ts >= ? AND kind != 'teste'"
        args: tuple = (time.time() - seconds,)
        if user_id is not None:
            q += " AND user_id = ?"
            args += (user_id,)
        return self.db.execute(q, args).fetchone()["n"]

    # ---- produtos silenciados
    def mute(self, tokens: list[str], title: str, days: float, user_id: int) -> int:
        cur = self.db.execute(
            "INSERT INTO muted (tokens, title, until, user_id) VALUES (?, ?, ?, ?)",
            (" ".join(tokens), title, time.time() + days * 86400, user_id),
        )
        self.db.commit()
        return cur.lastrowid

    def unmute(self, mute_id: int, user_id: int) -> bool:
        cur = self.db.execute("DELETE FROM muted WHERE id = ? AND user_id = ?", (mute_id, user_id))
        self.db.commit()
        return cur.rowcount > 0

    def list_muted(self, user_id: int) -> list[sqlite3.Row]:
        return self.db.execute(
            "SELECT * FROM muted WHERE until > ? AND user_id = ? ORDER BY id", (time.time(), user_id)
        ).fetchall()

    # ---- mensagens já vistas
    def seen_before(self, h: str, ttl: float) -> bool:
        """True se a mensagem já passou nas últimas `ttl` segundos; senão registra."""
        now = time.time()
        row = self.db.execute("SELECT ts FROM seen WHERE hash = ?", (h,)).fetchone()
        if row and now - row["ts"] < ttl:
            return True
        self.db.execute("INSERT OR REPLACE INTO seen (hash, ts) VALUES (?, ?)", (h, now))
        self.db.commit()
        return False

    # ---- histórico de preços
    def add_offer(self, ts: float, chat_id: int | None, msg_id: int | None, tokens: list[str],
                  title: str, price: float, discount: float | None, commit: bool = True,
                  url: str | None = None, pid: str | None = None) -> None:
        self.db.execute(
            "INSERT INTO offers (ts, chat_id, msg_id, head, tokens, title, price, discount, url, pid) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(chat_id, msg_id) DO UPDATE SET url = COALESCE(offers.url, excluded.url), "
            "pid = COALESCE(excluded.pid, offers.pid), price = excluded.price, discount = excluded.discount, "
            "title = excluded.title, tokens = excluded.tokens, head = excluded.head",
            (ts, chat_id, msg_id, " ".join(tokens[:2]), " ".join(tokens), title[:200], price, discount, url, pid),
        )
        if commit:
            self.db.commit()

    def purge_junk_titles(self, is_junk) -> int:
        """Apaga ofertas cujo "produto" é lixo (decidido por is_junk(título))."""
        bad = [t for (t,) in self.db.execute("SELECT DISTINCT title FROM offers") if is_junk(t)]
        n = 0
        for t in bad:
            n += self.db.execute("DELETE FROM offers WHERE title = ?", (t,)).rowcount
        self.db.commit()
        return n

    def purge_chats_except(self, keep_ids: set[int]) -> tuple[int, list[str]]:
        """Apaga histórico de grupos que não estão mais na lista (você saiu deles)."""
        gone = [(r["chat_id"], r["title"]) for r in self.db.execute("SELECT chat_id, title FROM chats")
                if r["chat_id"] not in keep_ids]
        n = 0
        for chat_id, _ in gone:
            n += self.db.execute("DELETE FROM offers WHERE chat_id = ?", (chat_id,)).rowcount
            self.db.execute("DELETE FROM coupons WHERE chat_id = ?", (chat_id,))
            self.db.execute("DELETE FROM chats WHERE chat_id = ?", (chat_id,))
        self.db.commit()
        return n, [t or "?" for _, t in gone]

    def offers_by_pid(self, pid: str, since_ts: float) -> list[sqlite3.Row]:
        return self.db.execute("SELECT * FROM offers WHERE pid = ? AND ts >= ? ORDER BY ts",
                               (pid, since_ts)).fetchall()

    # ---- ponto em que parou em cada grupo (para recuperar o que perdeu com o PC desligado)
    def set_watermark(self, chat_id: int, msg_id: int) -> None:
        self.db.execute(
            "UPDATE chats SET last_msg_id = MAX(COALESCE(last_msg_id, 0), ?) WHERE chat_id = ?", (msg_id, chat_id))
        self.db.commit()

    def get_watermark(self, chat_id: int) -> int | None:
        row = self.db.execute("SELECT last_msg_id FROM chats WHERE chat_id = ?", (chat_id,)).fetchone()
        return row["last_msg_id"] if row else None

    # ---- cupons e links
    def add_coupon(self, ts: float, chat_id: int | None, msg_id: int | None, signature: str,
                   codes: list[str], score: float, commit: bool = True) -> None:
        self.db.execute(
            "INSERT OR IGNORE INTO coupons (ts, chat_id, msg_id, signature, codes, score) VALUES (?, ?, ?, ?, ?, ?)",
            (ts, chat_id, msg_id, signature, " ".join(codes), score),
        )
        if commit:
            self.db.commit()

    def cached_link(self, url: str) -> tuple[bool, str | None]:
        row = self.db.execute("SELECT pid FROM links WHERE url = ?", (url,)).fetchone()
        return (True, row["pid"]) if row else (False, None)

    def cache_link(self, url: str, pid: str | None) -> None:
        self.db.execute("INSERT OR REPLACE INTO links (url, pid, ts) VALUES (?, ?, ?)", (url, pid, time.time()))
        self.db.commit()

    # ---- avisos x mensagens (para o "esgotou")
    def set_bot_msg(self, sent_id: int, bot_msg_id: int) -> None:
        self.db.execute("UPDATE sent SET bot_msg_id = ? WHERE id = ?", (bot_msg_id, sent_id))
        self.db.commit()

    def sent_for_source(self, chat_id: int, src_msg_id: int, since_ts: float) -> list[sqlite3.Row]:
        return self.db.execute(
            "SELECT * FROM sent WHERE chat_id = ? AND src_msg_id = ? AND ts >= ? AND bot_msg_id IS NOT NULL",
            (chat_id, src_msg_id, since_ts)).fetchall()

    def recent_sent_for(self, user_id: int, since_ts: float) -> list[sqlite3.Row]:
        return self.db.execute(
            "SELECT * FROM sent WHERE user_id = ? AND ts >= ? AND kind != 'teste'", (user_id, since_ts)).fetchall()

    def recent_offers(self, since_ts: float) -> list[sqlite3.Row]:
        return self.db.execute(
            "SELECT o.*, c.title AS chat FROM offers o LEFT JOIN chats c ON c.chat_id = o.chat_id "
            "WHERE o.ts >= ? ORDER BY o.ts DESC", (since_ts,)
        ).fetchall()

    def chat_discounts(self, chat_id: int) -> list[float]:
        return sorted(r["discount"] for r in self.db.execute(
            "SELECT discount FROM offers WHERE chat_id = ? AND discount IS NOT NULL ORDER BY ts DESC LIMIT 300",
            (chat_id,),
        ))

    def commit(self) -> None:
        self.db.commit()

    def similar_offers(self, tokens: list[str], since_ts: float, same) -> list[sqlite3.Row]:
        """Ofertas do mesmo produto desde `since_ts` (`same` decide se é o mesmo produto)."""
        rows = self.db.execute(
            "SELECT * FROM offers WHERE head = ? AND ts >= ? ORDER BY ts",
            (" ".join(tokens[:2]), since_ts),
        ).fetchall()
        return [r for r in rows if same(tokens, r["tokens"].split())]

    def offers_count(self) -> int:
        return self.db.execute("SELECT COUNT(*) AS n FROM offers").fetchone()["n"]

    # ---- estatísticas por grupo
    def count_chat(self, chat_id: int, title: str, total: int, priced: int) -> None:
        self.db.execute(
            "INSERT INTO chats (chat_id, title, total, priced) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(chat_id) DO UPDATE SET title = excluded.title, "
            "total = total + excluded.total, priced = priced + excluded.priced",
            (chat_id, title, total, priced),
        )
        self.db.commit()

    def set_chat_learned(self, chat_id: int, title: str, total: int, priced: int,
                         last_msg_id: int | None = None) -> None:
        """Depois de ler o histórico de um grupo: contagens passam a ser as dos últimos 30 dias."""
        self.db.execute(
            "INSERT INTO chats (chat_id, title, total, priced, learned, last_msg_id) VALUES (?, ?, ?, ?, 1, ?) "
            "ON CONFLICT(chat_id) DO UPDATE SET title = excluded.title, total = excluded.total, "
            "priced = excluded.priced, learned = 1, "
            "last_msg_id = MAX(COALESCE(chats.last_msg_id, 0), COALESCE(excluded.last_msg_id, 0))",
            (chat_id, title, total, priced, last_msg_id),
        )
        self.db.commit()

    def is_learned(self, chat_id: int) -> bool:
        row = self.db.execute("SELECT learned FROM chats WHERE chat_id = ?", (chat_id,)).fetchone()
        return bool(row and row["learned"])

    def chat_stats(self, chat_id: int) -> tuple[int, int, float | None, float | None, int]:
        """(mensagens, com preço, desconto típico, desconto do top 5%, nº de ofertas com desconto)."""
        row = self.db.execute("SELECT total, priced FROM chats WHERE chat_id = ?", (chat_id,)).fetchone()
        total, priced = (row["total"], row["priced"]) if row else (0, 0)
        ds = sorted(r["discount"] for r in self.db.execute(
            "SELECT discount FROM offers WHERE chat_id = ? AND discount IS NOT NULL ORDER BY ts DESC LIMIT 300",
            (chat_id,),
        ))
        if not ds:
            return total, priced, None, None, 0
        return total, priced, ds[len(ds) // 2], ds[min(int(len(ds) * 0.95), len(ds) - 1)], len(ds)

    def all_chats(self) -> list[sqlite3.Row]:
        return self.db.execute("SELECT * FROM chats ORDER BY total DESC").fetchall()
