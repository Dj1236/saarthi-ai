"""Concurrency soak (PR 2.7): 20 mixed uploads with the queue cap enforced. SYNTHETIC."""

from __future__ import annotations

import threading
import time
from typing import Any

from fastapi.testclient import TestClient

from app.config import Limits, Settings
from app.main import create_app
from app.orchestration.states import TERMINAL
from tests import filegen

BAD_CODES = {"worker_crashed", "processing_timeout", "internal_error", "parser_error"}


def files() -> list[tuple[str, bytes, str]]:
    out = []
    for i in range(5):
        out.append((f"t{i}.txt", f"Synthetic note {i}\n\nSecond paragraph.".encode(), "text/plain"))
        out.append(
            (f"d{i}.docx", filegen.raw_docx(f"<w:p><w:r><w:t>Doc {i}</w:t></w:r></w:p>"), "x")
        )
        out.append(
            (f"p{i}.pdf", filegen.make_pdf([{"paragraphs": [[f"Native PDF {i} text"]]}]), "x")
        )
        out.append((f"i{i}.png", filegen.image(size=(64, 32), seed=i), "image/png"))
    return out


def test_soak_twenty_mixed_uploads_with_queue_cap(migrated: Settings) -> None:
    limits = Limits(
        worker_concurrency=2, ocr_threads_per_job=1, max_queued_jobs=10, max_concurrent_uploads=4
    )
    settings = migrated.model_copy(update={"worker_enabled": False, "limits": limits})
    with TestClient(create_app(settings), raise_server_exceptions=False) as client:
        results: dict[str, Any] = {}
        batch = files()

        def send(chunk: list[tuple[str, bytes, str]]) -> None:
            for name, data, mime in chunk:
                results[name] = client.post("/api/documents", files={"file": (name, data, mime)})

        threads = [threading.Thread(target=send, args=(batch[i::4],)) for i in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        codes = sorted(r.status_code for r in results.values())
        assert codes == [201] * 10 + [503] * 10  # queue cap; 4 senders never exceed upload cap
        assert all(
            r.json()["error"]["code"] == "queue_full"
            for r in results.values()
            if r.status_code == 503
        )

        client.app.state.worker.start()  # type: ignore[attr-defined]
        rejected = [f for f in batch if results[f[0]].status_code == 503]
        run_ids = [r.json()["run"]["id"] for r in results.values() if r.status_code == 201]
        runs = wait(client, run_ids)
        for name, data, mime in rejected:  # capacity is back once the queue drains
            r = client.post("/api/documents", files={"file": (name, data, mime)})
            assert r.status_code == 201, r.text
            run_ids.append(r.json()["run"]["id"])
        runs = wait(client, run_ids)
        assert len(runs) == 20
        assert not [r for r in runs if r["error_code"] in BAD_CODES]
        stats = client.get("/api/stats").json()
        assert stats is not None
    assert list((migrated.data_dir / "tmp").iterdir()) == []


def wait(client: TestClient, run_ids: list[str]) -> list[dict[str, Any]]:
    end = time.monotonic() + 120
    while time.monotonic() < end:
        runs = [client.get(f"/api/runs/{rid}").json() for rid in run_ids]
        if all(r["status"] in TERMINAL for r in runs):
            return runs
        time.sleep(0.2)
    raise AssertionError("soak runs did not finish")
