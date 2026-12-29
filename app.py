import asyncio
import logging
import threading
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

import db
from collector import AccessBlocked, CollectionError, collect, validate_url

log = logging.getLogger("review-tracker")


def worker(stop):
    while not stop.is_set():
        try:
            store = db.claim()
            if not store:
                stop.wait(2)
                continue
            try:
                result = collect(store["url"])
            except AccessBlocked as e:
                db.finish(store, error=str(e), blocked=True)
            except CollectionError as e:
                db.finish(store, error=str(e))
            except Exception:
                log.exception("Collector failed: store_id=%s", store["id"])
                db.finish(
                    store, error="Browser atau jaringan gagal. Lihat log aplikasi."
                )
            else:
                db.finish(store, result=result)
        except Exception:
            log.exception("Scheduler failure")
            stop.wait(5)


@asynccontextmanager
async def lifespan(app):
    db.init()
    stop = threading.Event()
    thread = threading.Thread(target=worker, args=(stop,), daemon=True)
    thread.start()
    try:
        yield
    finally:
        stop.set()
        await asyncio.to_thread(thread.join, 60)


app = FastAPI(title="Review Tracker", lifespan=lifespan)
ROOT = Path(__file__).parent
app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")


@app.get("/", include_in_schema=False)
def index():
    return FileResponse(ROOT / "static/index.html")


class StoreInput(BaseModel):
    name: str = Field(min_length=1, max_length=150)
    url: str = Field(max_length=2048)
    interval_minutes: int = Field(ge=5, le=43200)

    @field_validator("name")
    @classmethod
    def clean_name(cls, v):
        if not v.strip():
            raise ValueError("Nama wajib diisi.")
        return v.strip()

    @field_validator("url")
    @classmethod
    def clean_url(cls, v):
        return validate_url(v)


class Enabled(BaseModel):
    enabled: bool


def get_store(c, i):
    r = c.execute("SELECT * FROM stores WHERE id=?", (i,)).fetchone()
    if not r:
        raise HTTPException(404, "Toko tidak ditemukan.")
    return r


@app.get("/api/activity")
def activity():
    with db.db() as c:
        hours = c.execute(
            """SELECT finished_at / 3600 AS hour, COUNT(*) AS total
                             FROM runs WHERE finished_at >= ? AND status='success'
                             GROUP BY hour""",
            (db.now() - 8 * 86400,),
        )
        recent = c.execute("""SELECT s.name, r.store_id, r.status, r.finished_at
                              FROM runs r JOIN stores s ON s.id=r.store_id
                              ORDER BY r.id DESC LIMIT 20""")
        return {"hours": [dict(r) for r in hours], "recent": [dict(r) for r in recent]}


@app.get("/api/stores")
def stores():
    return db.summaries()


@app.post("/api/stores", status_code=201)
def create(s: StoreInput):
    with db.db() as c:
        cursor = c.execute(
            "INSERT INTO stores(name,url,interval_minutes,created_at,next_run) VALUES(?,?,?,?,?)",
            (s.name, s.url, s.interval_minutes, db.now(), db.now()),
        )
        return {"id": cursor.lastrowid}


@app.get("/api/stores/{i}")
def details(i: int):
    with db.db() as c:
        get_store(c, i)
        return {
            "snapshots": [
                dict(r)
                for r in c.execute(
                    "SELECT * FROM snapshots WHERE store_id=? ORDER BY captured_at,id",
                    (i,),
                )
            ],
            "runs": [
                dict(r)
                for r in c.execute(
                    "SELECT * FROM runs WHERE store_id=? ORDER BY id DESC LIMIT 30",
                    (i,),
                )
            ],
        }


@app.put("/api/stores/{i}")
def edit(i: int, s: StoreInput):
    with db.db() as c:
        c.execute("BEGIN IMMEDIATE")
        row = get_store(c, i)
        # A different Maps location must be a new store, or old analytics would be invalid.
        if (
            row["url"] != s.url
            and c.execute(
                "SELECT 1 FROM snapshots WHERE store_id=? LIMIT 1", (i,)
            ).fetchone()
        ):
            raise HTTPException(
                409,
                "URL tidak dapat diubah setelah data terkumpul. Buat toko baru untuk lokasi lain.",
            )
        if row["status"] == "running":
            raise HTTPException(409, "Tunggu sync selesai sebelum mengedit.")
        c.execute(
            "UPDATE stores SET name=?,url=?,interval_minutes=?,next_run=?,revision=revision+1 WHERE id=?",
            (s.name, s.url, s.interval_minutes, db.now() + s.interval_minutes * 60, i),
        )
    return {"ok": True}


@app.patch("/api/stores/{i}/enabled")
def enabled(i: int, s: Enabled):
    with db.db() as c:
        c.execute("BEGIN IMMEDIATE")
        row = get_store(c, i)
        earliest = max(db.now(), (row["last_attempt"] or 0) + 300)
        c.execute(
            "UPDATE stores SET enabled=?,next_run=?,forced=CASE WHEN ?=0 THEN 0 ELSE forced END WHERE id=?",
            (int(s.enabled), earliest, int(s.enabled), i),
        )
    return {"ok": True}


@app.post("/api/stores/{i}/sync")
def sync(i: int):
    with db.db() as c:
        c.execute("BEGIN IMMEDIATE")
        row = get_store(c, i)
        if row["status"] == "running" or row["forced"]:
            raise HTTPException(409, "Sync sudah berjalan atau dalam antrean.")
        if row["last_attempt"] and db.now() - row["last_attempt"] < 300:
            raise HTTPException(
                429, "Tunggu minimal 5 menit dari percobaan sebelumnya."
            )
        if row["status"] == "blocked" and not row["enabled"]:
            raise HTTPException(
                409, "Periksa pembatasan akses sebelum melanjutkan automation."
            )
        c.execute("UPDATE stores SET forced=1 WHERE id=?", (i,))
    return {"queued": True}


@app.delete("/api/stores/{i}")
def delete(i: int):
    with db.db() as c:
        get_store(c, i)
        c.execute("DELETE FROM stores WHERE id=?", (i,))
    return {"ok": True}
