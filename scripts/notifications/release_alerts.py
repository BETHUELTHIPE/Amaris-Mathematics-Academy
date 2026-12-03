"""Credential-safe Amaris Lighthouse email notifications.

Invoked by trusted default-branch GitHub Actions only. No student, payment,
SMTP credential, or PR-controlled file content is included in emails.
"""
from __future__ import annotations

import argparse
import json
import os
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import getaddresses
from html import escape
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen


REPOSITORY = "BETHUELTHIPE/Amaris-Mathematics-Academy"


def required_configured() -> bool:
    missing = [
        key for key in (
            "AMARIS_NOTIFY_SMTP_USER",
            "AMARIS_NOTIFY_SMTP_APP_PASSWORD",
            "AMARIS_NOTIFY_TO",
        ) if not os.environ.get(key, "").strip()
    ]
    if missing:
        print("SETUP REQUIRED: add protected GitHub environment secrets: " + ", ".join(missing))
        return False
    return True


def recipients(raw: str) -> list[str]:
    result = []
    for _name, address in getaddresses([raw]):
        address = address.strip()
        if not address or "\n" in address or "\r" in address:
            continue
        if "@" not in address or address.startswith("@") or address.endswith("@"):
            raise ValueError("Invalid notification recipient format")
        if address not in result:
            result.append(address)
    if not result:
        raise ValueError("No valid notification recipients")
    return result


def clean(value: object, length: int = 150) -> str:
    return " ".join(str(value or "").split())[:length]


def letterhead_parts(subject: str, body: str) -> tuple[str, str]:
    name = "Amaris Mathematics Academy"
    tagline = "MATHEMATICS · LEARNING · PROGRESS"
    director = "Managing Director: Bethuel Moukangwe"
    contacts = "071 415 6665 · bethuelmoukangwe8@gmail.com"
    address = "27 Tshivhase Street, Atteridgeville, Pretoria, Gauteng, 0008"
    website = "https://amaris-mathematics-academy.bethuelthipe.chatgpt.site"
    logo = (
        "https://raw.githubusercontent.com/BETHUELTHIPE/Amaris-Mathematics-Academy/"
        "e1bdde2ef46b5a2f6b9834c6ccf526d04ab35ff3/frontend/public/brand/amaris-academy-icon-192.png"
    )
    text = "\n".join([name, tagline, director, contacts, address, website, "", body, "", name, contacts])
    html = (
        '<!doctype html><html lang="en"><meta charset="utf-8"><body style="font-family:Arial,sans-serif;color:#263852">'
        '<table role="presentation" style="width:100%;max-width:660px;margin:auto;border:1px solid #dce4ef">'
        '<tr><td style="padding:20px;border-top:7px solid #ffcc66">'
        f'<img src="{logo}" alt="{name} logo" width="64" height="64">'
        f"<h1>{name}</h1><p>{tagline}</p><p>{director}</p></td></tr>"
        f'<tr><td style="padding:12px 20px;background:#f6f8fc">{contacts}<br>{address}<br>'
        f'<a href="{website}">{website}</a></td></tr>'
        f'<tr><td style="padding:20px"><h2>{escape(subject)}</h2><div style="line-height:1.7">'
        f'{escape(body).replace(chr(10), "<br>")}</div></td></tr>'
        f'<tr><td style="padding:16px 20px;border-top:2px solid #ffcc66">{name}<br>{contacts}</td></tr>'
        "</table></body></html>"
    )
    return text, html


def send_notification(subject: str, body: str, *, dry_run: bool = False) -> None:
    subject = clean(subject, 180)
    if dry_run:
        print("DRY RUN:", subject)
        print(body)
        return
    user = os.environ["AMARIS_NOTIFY_SMTP_USER"].strip()
    password = os.environ["AMARIS_NOTIFY_SMTP_APP_PASSWORD"].replace(" ", "").strip()
    if not password:
        raise ValueError("Empty SMTP app password")
    to = recipients(os.environ["AMARIS_NOTIFY_TO"])
    if "\r" in user or "\n" in user:
        raise ValueError("Invalid SMTP username")
    mail = EmailMessage()
    mail["From"] = user
    mail["To"] = ", ".join(to)
    mail["Subject"] = subject
    text, html = letterhead_parts(subject, body)
    mail.set_content(text)
    mail.add_alternative(html, subtype="html")
    # GMail STARTTLS. No insecure plaintext fallback.
    with smtplib.SMTP("smtp.gmail.com", 587, timeout=25) as smtp:
        smtp.ehlo()
        smtp.starttls(context=ssl.create_default_context())
        smtp.ehlo()
        smtp.login(user, password)
        smtp.send_message(mail)
    print("PASS: sent email notification for", subject)


def api_json(url: str, token: str) -> object:
    request = Request(
        url,
        headers={
            "Authorization": "Bearer " + token,
            "Accept": "application/vnd.github+json" if "api.github.com" in url else "application/json",
            "User-Agent": "Amaris-release-notifier/1.0",
        },
    )
    with urlopen(request, timeout=25) as response:
        return json.load(response)


def lighthouse_summary(event: dict, github_token: str, *, fetch=api_json) -> tuple[str, str]:
    run = event.get("workflow_run") or {}
    run_id = int(run.get("id", 0))
    if not run_id:
        raise ValueError("Missing workflow_run ID")
    workflow = clean(run.get("name", "Lighthouse"), 100)
    steps = []
    for page in range(1, 6):
        jobs = fetch(
            f"https://api.github.com/repos/{REPOSITORY}/actions/runs/{run_id}/jobs?"
            + urlencode({"per_page": 100, "page": page}), github_token
        ).get("jobs", [])
        for job in jobs:
            for step in job.get("steps") or []:
                if "lighthouse" in str(step.get("name", "")).lower():
                    steps.append({"name": step.get("name"), "conclusion": step.get("conclusion"),
                                  "job": job.get("name")})
        if len(jobs) < 100:
            break
    values = {s["conclusion"] for s in steps}
    if "failure" in values or "timed_out" in values:
        status = "FAILED"
    elif "cancelled" in values:
        status = "CANCELLED"
    elif "success" in values and not (values & {"failure", "cancelled"}):
        status = "PASSED"
    else:
        status = "NOT RUN"

    pipeline = clean(run.get("conclusion", "unknown")).upper()
    branch = clean(run.get("head_branch", "unknown"))
    sha = clean(run.get("head_sha", ""))[:12]
    url = clean(run.get("html_url", ""), 280)
    outcome = ", ".join(clean(s["name"], 70) + ": " + clean(s["conclusion"]) for s in steps) or "Lighthouse step was not executed"
    subject = f"Amaris Lighthouse {status} | {workflow}"
    body = (
        f"Amaris Mathematics Academy — Lighthouse test result\n\n"
        f"Lighthouse: {status}\n"
        f"Workflow: {workflow}\n"
        f"Overall CI workflow: {pipeline}\n"
        f"Branch: {branch}\n"
        f"Commit: {sha}\n"
        f"Step results: {outcome}\n\n"
        f"Open CI run and test logs: {url}\n\n"
        "Lighthouse CI is a laboratory performance/accessibility test, not real-user p75 LCP/INP/CLS.\n"
    )
    return subject, body


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("lighthouse", "test"))
    parser.add_argument("--event", type=Path)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    if os.environ.get("GITHUB_REPOSITORY") not in (None, REPOSITORY):
        raise RuntimeError("Unexpected GitHub repository; refusing email notifications")
    if not args.dry_run and not required_configured():
        return
    if args.mode == "test":
        send_notification("Amaris notifications TEST PASSED",
                          "This confirms GitHub Actions can send protected Amaris Lighthouse emails.\n",
                          dry_run=args.dry_run)
        return
    if args.mode == "lighthouse":
        if args.event is None:
            raise ValueError("--event must point to GitHub's workflow_run payload")
        event = json.loads(args.event.read_text())
        run = event.get("workflow_run") or {}
        if run.get("status") != "completed":
            print("SKIP: workflow_run is not completed")
            return
        subject, body = lighthouse_summary(event, os.environ.get("GITHUB_TOKEN", ""))
        send_notification(subject, body, dry_run=args.dry_run)


if __name__ == "__main__":
    main()
