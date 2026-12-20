#!/usr/bin/env python3
"""Clear day-record photos older than 10 days.

Runs as the demo account (the same login the reset uses) and calls api_maintenance,
which clears only photos older than 10 days and is itself limited to one run an hour.
Notes, attendance, children and payments are never touched.
"""
import json
import sys
import urllib.request

SB_URL = "https://gygaoajfprcwsrpuienq.supabase.co"
SB_KEY = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJpc3MiOiJzdXBhYmFzZSIsInJlZiI6Imd5Z2FvYWpmcHJjd3NycHVpZW5xIiwicm9sZSI6ImFub24iLCJpYXQiOjE3OTc3MDkzNTksImV4cCI6MjExMzI4NTM1OX0.Io7cPMK4D0Q8JJ2vWv9RvVQbGd58W4qT8oQbkWxqyzs"


def rpc(fn, args):
    req = urllib.request.Request(
        SB_URL + "/rest/v1/rpc/" + fn,
        data=json.dumps(args).encode(),
        headers={"apikey": SB_KEY, "Authorization": "Bearer " + SB_KEY, "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read().decode() or "null")


def main():
    login = rpc("api_login", {"p_username": "demo", "p_password": "demo"})
    if not login or not login.get("ok"):
        print("login failed:", login)
        return 1
    out = rpc("api_maintenance", {"p_token": login["token"]})
    print("photo retention:", out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
