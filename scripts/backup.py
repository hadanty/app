#!/usr/bin/env python3
"""Write a restorable SQL backup of the Hadanty database.

Schema comes from the database catalogs (via the Supabase management API), data comes
from the REST endpoints using the service key, and the two are written as one plain SQL
file that can be replayed into an empty database.

Env:
  SUPABASE_PAT          management API token (read the catalogs)
  SUPABASE_SERVICE_KEY  service role key (read every row, RLS bypassed)
  SUPABASE_URL          defaults to the Hadanty project
  BACKUP_OUT            output path, defaults to backups/hadanty-YYYY-MM-DD.sql
"""
import datetime
import json
import os
import sys
import urllib.request

REF = "gygaoajfprcwsrpuienq"
URL = os.environ.get("SUPABASE_URL", "https://%s.supabase.co" % REF)
PAT = os.environ.get("SUPABASE_PAT", "")
SVC = os.environ.get("SUPABASE_SERVICE_KEY", "")
OUT = os.environ.get("BACKUP_OUT", "")

TABLES = ["nurseries", "app_users", "children", "child_fees", "payments",
          "attendance", "attendance_days", "day_records", "sessions",
          "login_attempts", "maintenance"]


def mgmt(sql):
    req = urllib.request.Request(
        "https://api.supabase.com/v1/projects/%s/database/query" % REF,
        data=json.dumps({"query": sql}).encode(),
        headers={"Authorization": "Bearer " + PAT, "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=90) as r:
        return json.loads(r.read().decode() or "[]")


def rest(table):
    out, step, offset = [], 1000, 0
    while True:
        req = urllib.request.Request(
            "%s/rest/v1/%s?select=*&limit=%d&offset=%d" % (URL, table, step, offset),
            headers={"apikey": SVC, "Authorization": "Bearer " + SVC},
        )
        with urllib.request.urlopen(req, timeout=90) as r:
            rows = json.loads(r.read().decode() or "[]")
        out.extend(rows)
        if len(rows) < step:
            return out
        offset += step


def lit(v):
    if v is None:
        return "null"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return str(v)
    if isinstance(v, (dict, list)):
        v = json.dumps(v, ensure_ascii=False)
    s = str(v)
    if s.startswith("data:") and len(s) > 200:
        s = s  # photos are stored as data URLs and must be kept verbatim
    return "'" + s.replace("'", "''") + "'"


def schema_sql():
    tables = [r["table_name"] for r in mgmt(
        "select table_name from information_schema.tables where table_schema='public' and table_type='BASE TABLE' order by 1")]
    cols = mgmt("""select table_name, ordinal_position, column_name, data_type, udt_name,
                          character_maximum_length, is_nullable, column_default
                   from information_schema.columns where table_schema='public'
                   order by table_name, ordinal_position""")
    out = []
    by_table = {}
    for c in cols:
        by_table.setdefault(c["table_name"], []).append(c)
    for t in tables:
        lines = []
        for c in by_table.get(t, []):
            typ = c["udt_name"]
            if typ == "int4": typ = "integer"
            elif typ == "int8": typ = "bigint"
            elif typ == "bool": typ = "boolean"
            elif typ == "timestamptz": typ = "timestamptz"
            elif typ == "varchar": typ = "text"
            elif typ == "uuid": typ = "uuid"
            elif typ == "date": typ = "date"
            elif typ == "jsonb": typ = "jsonb"
            line = "  %s %s" % (c["column_name"], typ)
            if c["column_default"]:
                line += " default %s" % c["column_default"]
            if c["is_nullable"] == "NO":
                line += " not null"
            lines.append(line)
        out.append("create table if not exists public.%s (\n%s\n);" % (t, ",\n".join(lines)))
    cons = mgmt("""select conrelid::regclass::text as tbl, conname, pg_get_constraintdef(oid) as def
                   from pg_constraint where connamespace='public'::regnamespace
                   and contype in ('p','f','u','c') order by 1,2""")
    for c in cons:
        out.append("alter table %s add constraint %s %s;" % (c["tbl"], c["conname"], c["def"]))
    idx = mgmt("select indexname, indexdef from pg_indexes where schemaname='public' order by 1")
    for i in idx:
        if i["indexname"].endswith("_pkey"):
            continue
        out.append(i["indexdef"] + ";")
    rls = mgmt("select relname, relrowsecurity from pg_class where relnamespace='public'::regnamespace and relkind='r' order by 1")
    for r in rls:
        if r["relrowsecurity"]:
            out.append("alter table public.%s enable row level security;" % r["relname"])
    pol = mgmt("""select tablename, policyname, cmd, qual, with_check from pg_policies
                  where schemaname='public' order by 1,2""")
    for p in pol:
        sql = "create policy %s on public.%s for %s" % (p["policyname"], p["tablename"], p["cmd"].lower())
        if p["qual"]:
            sql += " using (%s)" % p["qual"]
        if p["with_check"]:
            sql += " with check (%s)" % p["with_check"]
        out.append(sql + ";")
    fns = mgmt("""select p.oid::regprocedure::text as sig, pg_get_functiondef(p.oid) as def
                  from pg_proc p join pg_namespace n on n.oid=p.pronamespace
                  where n.nspname='public' order by 1""")
    for f in fns:
        out.append(f["def"].rstrip() + ";")
    grants = mgmt("""select p.oid::regprocedure::text as sig,
                            coalesce(array_to_string(p.proacl,','),'') as acl
                     from pg_proc p join pg_namespace n on n.oid=p.pronamespace
                     where n.nspname='public' order by 1""")
    for g in grants:
        if "anon=X" in g["acl"] or "=X/" in g["acl"]:
            out.append("grant execute on function %s to anon, authenticated;" % g["sig"])
    trg = mgmt("""select tgname, relname, pg_get_triggerdef(t.oid) as def
                  from pg_trigger t join pg_class c on c.oid=t.tgrelid
                  join pg_namespace n on n.oid=c.relnamespace
                  where n.nspname='public' and not t.tgisinternal order by 1""")
    for t in trg:
        out.append(t["def"] + ";")
    return out


def main():
    if not SVC:
        print("SUPABASE_SERVICE_KEY missing")
        return 1
    today = datetime.datetime.utcnow().date().isoformat()
    out = OUT or "backups/hadanty-%s.sql" % today
    os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
    w = []
    w.append("-- Hadanty (حضانتي) full backup — %s UTC" % datetime.datetime.utcnow().strftime("%Y-%m-%d %H:%M"))
    w.append("-- Project %s. Schema from the catalogs, data from the REST endpoints." % REF)
    w.append("--")
    w.append("-- RESTORE into an empty database:")
    w.append("--   1. create a fresh Supabase project (or any Postgres 15+ with the pgcrypto and")
    w.append("--      pg_trgm extensions available) and connect as the owner role.")
    w.append("--   2. psql \"$NEW_DB_URL\" -v ON_ERROR_STOP=1 -f hadanty-<date>.sql")
    w.append("--   3. the file creates the schema, the functions, the triggers, the RLS policies")
    w.append("--      and then loads every row inside one transaction.")
    w.append("--   4. point the app at the new project by replacing the project URL and anon key.")
    w.append("-- Rows are inserted parents-first so foreign keys hold; the whole load is one")
    w.append("-- transaction, so a failure leaves the target database empty rather than half-filled.")
    w.append("")
    w.append("begin;")
    w.append("set session_replication_role = 'replica';  -- may be refused on managed Postgres; the insert order below already satisfies the keys")
    w.append("")
    try:
        w.extend(schema_sql())
    except Exception as e:
        w.append("-- schema section unavailable: %s" % e)
    w.append("")
    w.append("-- ---------------------------------------------------------------------------")
    w.append("-- DATA")
    w.append("-- ---------------------------------------------------------------------------")
    counts = {}
    for t in TABLES:
        rows = rest(t)
        counts[t] = len(rows)
        if not rows:
            continue
        cols = list(rows[0].keys())
        collist = ", ".join(cols)
        for r in rows:
            vals = ", ".join(lit(r.get(c)) for c in cols)
            w.append("insert into public.%s (%s) values (%s) on conflict do nothing;" % (t, collist, vals))
    w.append("commit;")
    w.append("")
    w.append("-- row counts at backup time: " + json.dumps(counts, sort_keys=True))
    with open(out, "w", encoding="utf-8") as f:
        f.write("\n".join(w) + "\n")
    print("wrote", out, "rows:", json.dumps(counts, sort_keys=True))
    push(out, today)
    return 0


REPO = os.environ.get("BACKUP_REPO", "hadanty/backups")
GH = os.environ.get("BACKUP_REPO_TOKEN", "")
KEEP = 14


def gh(path, method="GET", data=None):
    req = urllib.request.Request(
        "https://api.github.com" + path, method=method,
        data=json.dumps(data).encode() if data else None,
        headers={"Authorization": "Bearer " + GH, "Accept": "application/vnd.github+json",
                 "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=90) as r:
        body = r.read().decode()
        return json.loads(body) if body else {}


def push(local, day):
    """Upload today's file to the private backup repo and prune anything past 14 days."""
    if not GH:
        print("BACKUP_REPO_TOKEN not set — backup written locally only at", local)
        return
    import base64
    name = "backups/hadanty-%s.sql" % day
    with open(local, "rb") as f:
        content = base64.b64encode(f.read()).decode()
    existing = None
    try:
        existing = gh("/repos/%s/contents/%s" % (REPO, name))
    except Exception:
        existing = None
    body = {"message": "backup " + day, "content": content}
    if existing and existing.get("sha"):
        body["sha"] = existing["sha"]
    gh("/repos/%s/contents/%s" % (REPO, name), "PUT", body)
    print("uploaded", name, "to", REPO)
    files = gh("/repos/%s/contents/backups" % REPO)
    names = sorted([f["name"] for f in files if f["name"].endswith(".sql")])
    for old in names[:-KEEP]:
        try:
            meta = gh("/repos/%s/contents/backups/%s" % (REPO, old))
            gh("/repos/%s/contents/backups/%s" % (REPO, old), "DELETE",
               {"message": "prune " + old, "sha": meta["sha"]})
            print("pruned", old)
        except Exception as e:
            print("could not prune", old, e)
    print("kept", min(len(names), KEEP), "of", len(names), "backups")


if __name__ == "__main__":
    sys.exit(main())
