"""KG / pgvector sanity checks using POSTGRES_DSN (see db/connection.py)."""

from __future__ import annotations

import argparse
import sys


def main() -> int:
    from db.connection import get_conn

    p = argparse.ArgumentParser(description="Verify kg_nodes/kg_edges counts and optional vector probe")
    p.add_argument("--repo-id", default=None, help="Filter counts to this repo_id")
    p.add_argument("--commit-hash", default=None, help="Filter counts to this commit_hash (use with --repo-id)")
    p.add_argument("--vector-probe-k", type=int, default=0, help="If >0, run one similarity query and print top-k rows")
    args = p.parse_args()

    conn = get_conn()
    try:
        with conn:
            with conn.cursor() as cur:
                cur.execute("SELECT COUNT(*) FROM kg_nodes")
                total_nodes = cur.fetchone()[0]
                cur.execute("SELECT COUNT(*) FROM kg_edges")
                total_edges = cur.fetchone()[0]
                cur.execute("SELECT COUNT(*) FROM kg_nodes WHERE embedding IS NOT NULL")
                with_emb = cur.fetchone()[0]
                print(f"kg_nodes total: {total_nodes}")
                print(f"kg_edges total: {total_edges}")
                print(f"kg_nodes embedding IS NOT NULL: {with_emb}")

                if args.repo_id:
                    cur.execute(
                        "SELECT COUNT(*) FROM kg_nodes WHERE repo_id=%s",
                        (args.repo_id,),
                    )
                    rn = cur.fetchone()[0]
                    cur.execute(
                        "SELECT COUNT(*) FROM kg_edges WHERE repo_id=%s",
                        (args.repo_id,),
                    )
                    re_ = cur.fetchone()[0]
                    cur.execute(
                        "SELECT COUNT(*) FROM kg_nodes WHERE repo_id=%s AND embedding IS NOT NULL",
                        (args.repo_id,),
                    )
                    rwe = cur.fetchone()[0]
                    print(f"scoped repo_id={args.repo_id!r} nodes: {rn} edges: {re_} with embedding: {rwe}")
                    if args.commit_hash:
                        cur.execute(
                            "SELECT COUNT(*) FROM kg_nodes WHERE repo_id=%s AND commit_hash=%s",
                            (args.repo_id, args.commit_hash),
                        )
                        cn = cur.fetchone()[0]
                        cur.execute(
                            "SELECT COUNT(*) FROM kg_edges WHERE repo_id=%s AND commit_hash=%s",
                            (args.repo_id, args.commit_hash),
                        )
                        ce = cur.fetchone()[0]
                        print(
                            f"scoped repo_id={args.repo_id!r} commit_hash={args.commit_hash!r} nodes: {cn} edges: {ce}"
                        )

                k = int(args.vector_probe_k or 0)
                if k > 0:
                    cur.execute(
                        """
                        SELECT id, fqn, file_path, embedding <=> embedding AS dist
                        FROM kg_nodes
                        WHERE embedding IS NOT NULL
                        LIMIT 1
                        """
                    )
                    ref = cur.fetchone()
                    if not ref:
                        print("vector probe: no rows with embedding; skip")
                    else:
                        ref_id = ref[0]
                        cur.execute(
                            """
                            SELECT id, type, name, fqn, file_path,
                                   embedding <=> (SELECT embedding FROM kg_nodes WHERE id=%s) AS dist
                            FROM kg_nodes
                            WHERE embedding IS NOT NULL AND id <> %s
                            ORDER BY embedding <=> (SELECT embedding FROM kg_nodes WHERE id=%s)
                            LIMIT %s
                            """,
                            (ref_id, ref_id, ref_id, k),
                        )
                        print(f"vector probe top-{k} by cosine distance from node id={ref_id}:")
                        for row in cur.fetchall():
                            print(f"  id={row[0]} type={row[1]} name={row[2]} fqn={row[3]} file={row[4]} dist={row[5]}")
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
