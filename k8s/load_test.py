"""Petit test de charge (répétition de démo, démonstration du HPA) : N clients en parallèle pendant D secondes.

    python k8s/load_test.py                                          # pile compose : http://localhost:8000
    python k8s/load_test.py --url http://api.retailbi.localhost --concurrency 40 --duration 120   # cluster

Par défaut, n'appelle que des routes SANS LLM (/health, /schema, /api/v1/catalog) : aucun quota consommé.
Affiche le débit, les erreurs et les latences p50/p95. Pendant ce temps : kubectl get hpa -n retailbi -w
"""

from __future__ import annotations

import argparse
import asyncio
import statistics
import time

import httpx

ROUTES = ("/health", "/schema", "/api/v1/catalog")


async def worker(client: httpx.AsyncClient, deadline: float, latencies: list[float], errors: list[str], i: int) -> None:
    n = i
    while time.perf_counter() < deadline:
        route = ROUTES[n % len(ROUTES)]
        n += 1
        t0 = time.perf_counter()
        try:
            # un identifiant de session par client simulé : l'Ingress répartit les clients entre les pods
            resp = await client.get(route, headers={"X-Session-Id": f"charge-{i}"})
            if resp.status_code >= 500:
                errors.append(f"{route} HTTP {resp.status_code}")
        except httpx.HTTPError as exc:
            errors.append(f"{route} {type(exc).__name__}")
        latencies.append((time.perf_counter() - t0) * 1000)


async def run(url: str, concurrency: int, duration: float) -> int:
    latencies: list[float] = []
    errors: list[str] = []
    limits = httpx.Limits(max_connections=concurrency)
    async with httpx.AsyncClient(base_url=url.rstrip("/"), timeout=10, limits=limits) as client:
        deadline = time.perf_counter() + duration
        await asyncio.gather(*(worker(client, deadline, latencies, errors, i) for i in range(concurrency)))
    if not latencies:
        print("Aucune requête envoyée")
        return 1
    q = statistics.quantiles(latencies, n=20) if len(latencies) > 1 else latencies * 19
    print(f"{len(latencies)} requêtes en {duration:.0f} s ({len(latencies) / duration:.0f}/s), {len(errors)} erreurs")
    print(f"latence p50 {statistics.median(latencies):.0f} ms, p95 {q[18]:.0f} ms")
    if errors:
        print("exemples d'erreurs :", ", ".join(sorted(set(errors))[:5]))
    return 0 if len(errors) <= len(latencies) * 0.01 else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="Test de charge sans LLM.")
    parser.add_argument("--url", default="http://localhost:8000")
    parser.add_argument("--concurrency", type=int, default=20)
    parser.add_argument("--duration", type=float, default=30)
    args = parser.parse_args()
    return asyncio.run(run(args.url, args.concurrency, args.duration))


if __name__ == "__main__":
    raise SystemExit(main())
