"""Deterministic, read-only planning for overdue auto jobs in the active profile.

All persisted schedule strings are UTC minutes; display and capacity are IST.
Only applying a revalidated preview writes rows. No external API calls here.
"""
from collections import Counter, defaultdict
from datetime import datetime, time, timedelta, timezone
import hashlib
import json
from smart import IST

PLATFORMS = ("YouTube", "Facebook")
PENDING = {"Pending", "Due - API not connected"}
FAILED = {"Needs review", "Failed"}
ACTIVE = PENDING | {"Uploading", "Submitted to Facebook", "Published", "Uploaded public", "Uploaded private"}
SLOTS = (time(6, 30), time(17, 30))


def utc_minute(value):
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M").replace(tzinfo=timezone.utc)
    except (ValueError, TypeError):
        return None


def stamp(value):
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M")


def display(value):
    return value.astimezone(IST).strftime("%Y-%m-%d %H:%M")


def key(row):
    return row.get("platform"), row.get("file")


def plan_overdue(rows, now, include_checked_legacy=False):
    """Return moves and exclusions; future jobs and remote history are never moved."""
    now = now.astimezone(timezone.utc)
    rows = sorted(rows, key=lambda r: (r.get("scheduled") or "", r["id"]))
    moves, skipped, holds = [], [], []
    candidates = []
    peers = defaultdict(list)
    for r in rows:
        if r.get("file"):
            peers[key(r)].append(r)

    def item(r, reason=None):
        scheduled = utc_minute(r.get("scheduled"))
        entry = {"id": r["id"], "title": r.get("title") or "Untitled video",
                 "platform": r.get("platform"), "old": display(scheduled) if scheduled else "Invalid date",
                 "status": r.get("status"), "file": r.get("file"),
                 "stage": r.get("publish_stage"), "youtube_id": r.get("youtube_id"),
                 "facebook_id": r.get("facebook_id"), "auto": bool(r.get("auto_enabled")),
                 "kids": r.get("kids"), "attempts": r.get("attempts"), "error": r.get("error")}
        if reason:
            entry["reason"] = reason
        return entry

    def exclude(r, reason, hold=False):
        entry = item(r, reason)
        if hold and r["status"] in PENDING and r.get("auto_enabled"):
            holds.append(entry)
        else:
            skipped.append(entry)

    # Only overdue entries within scope. Explicit manual-only pending rows and
    # all future entries remain as they were, including future failed entries.
    for r in rows:
        if r.get("platform") not in PLATFORMS or r.get("status") not in PENDING | FAILED:
            continue
        when = utc_minute(r.get("scheduled"))
        if when is None:
            exclude(r, "Invalid schedule; edit manually")
            continue
        if when > now:
            continue
        if r["status"] in PENDING and not r.get("auto_enabled"):
            exclude(r, "Manual-only job; automatic publishing was not enabled")
            continue
        if r.get("file_cleaned") or not (r.get("file") or "").startswith("videos/"):
            exclude(r, "Source file was cleaned or is not in R2", hold=True)
            continue
        if r.get("youtube_id") or (r.get("facebook_id") and not (
                r["platform"] == "Facebook" and r["status"] in FAILED and r.get("publish_stage") == "verified_failed")):
            exclude(r, "Remote video ID exists; check platform status first", hold=True)
            continue
        if r["platform"] == "YouTube" and r.get("kids") is None:
            exclude(r, "YouTube audience is missing; set it before retrying", hold=True)
            continue
        stage = r.get("publish_stage")
        if r["status"] in FAILED:
            safe = stage == "preflight" and not r.get("facebook_id") and not str(r.get("error") or "").startswith("Interrupted upload")
            verified = r["platform"] == "Facebook" and stage == "verified_failed" and bool(r.get("facebook_id"))
            legacy_checked = include_checked_legacy and not stage and not r.get("facebook_id")
            if not (safe or verified or legacy_checked):
                exclude(r, "Publication outcome uncertain; inspect destination and use Recover failed")
                continue
        elif stage not in (None, "", "preflight"):
            exclude(r, "Previous upload outcome unclear; inspect destination", hold=True)
            continue
        candidates.append(r)

    candidate_ids = {r["id"] for r in candidates}
    selected_keys = set()
    selected = []
    for r in candidates:
        # A matching existing job outside this batch is a potential duplicate.
        # Across platforms the same source is expected and remains allowed.
        same = [p for p in peers[key(r)] if p["id"] != r["id"]]
        if any(p["id"] not in candidate_ids for p in same) or key(r) in selected_keys:
            exclude(r, "Same source already has another job on this platform; review before retry", hold=True)
            continue
        selected_keys.add(key(r))
        selected.append(r)

    selected_ids = {r["id"] for r in selected}
    held_ids = {h["id"] for h in holds}
    capacity = Counter()
    occupied = set()
    windows = set()
    pending_future = 0
    today = now.astimezone(IST).date()

    def reserve(platform, moment):
        local = moment.astimezone(IST)
        capacity[(platform, local.date())] += 1
        occupied.add((platform, stamp(moment)))
        if local.hour in (6, 17):
            windows.add((platform, local.date(), local.hour))

    # Existing schedule takes priority. In addition to scheduled occurrences,
    # reserve actual today's starts of uploaded/processing rows when available.
    for r in rows:
        p = r.get("platform")
        if p not in PLATFORMS or r["id"] in selected_ids | held_ids:
            continue
        scheduled = utc_minute(r.get("scheduled"))
        status = r.get("status")
        if scheduled is not None and scheduled > now and status in PENDING | FAILED | {"Uploading"}:
            reserve(p, scheduled)
            pending_future += 1
        elif status in ACTIVE and scheduled is not None and scheduled.astimezone(IST).date() == today:
            reserve(p, scheduled)
        if status in ACTIVE and status not in PENDING:
            started = r.get("started_at")
            if isinstance(started, datetime) and started.tzinfo is not None and started.astimezone(IST).date() == today:
                if scheduled is None or scheduled.astimezone(IST).date() != today:
                    reserve(p, started)
                else:
                    # Same job counts once toward daily capacity, but both
                    # actual-start and scheduled minutes/windows are occupied.
                    local = started.astimezone(IST)
                    occupied.add((p, stamp(started)))
                    if local.hour in (6, 17):
                        windows.add((p, today, local.hour))

    # Fixed local posting times make preview/revalidation deterministic.
    # At least five minutes ahead prevents applying a slot already due.
    earliest = now + timedelta(minutes=5)
    for p in PLATFORMS:
        queue = [r for r in selected if r["platform"] == p]
        day = today
        i = 0
        while i < len(queue):
            for slot in SLOTS:
                if i >= len(queue) or capacity[(p, day)] >= 2:
                    break
                moment = datetime.combine(day, slot, IST).astimezone(timezone.utc)
                if moment < earliest or (p, stamp(moment)) in occupied or (p, day, slot.hour) in windows:
                    continue
                r = queue[i]
                e = item(r)
                e.update({"scheduled": stamp(moment), "new": display(moment)})
                moves.append(e)
                reserve(p, moment)
                i += 1
            day += timedelta(days=1)

    moves.sort(key=lambda e: (e["scheduled"], e["platform"], e["id"]))
    return {"moves": moves, "skipped": skipped, "holds": holds,
            "future_preserved": pending_future, "legacy_checked": bool(include_checked_legacy)}


def fingerprint(plan):
    """Detect changed rows/options, status, remote IDs, scheduled slots, etc."""
    return hashlib.sha256(json.dumps(plan, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()
