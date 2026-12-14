# SPDX-License-Identifier: AGPL-3.0-only
"""Process-wide pacing for public artwork queries, including their redirects."""

import time
import threading
import math
from email.utils import parsedate_to_datetime
from contextlib import contextmanager
from contextvars import ContextVar, copy_context
from concurrent.futures import ThreadPoolExecutor as Executor
from functools import wraps
import requests

AGENT = "huoranxuanyuan/ZBook/1.0.1 (https://github.com/huoranxuanyuan/ZBook)"
_active = ContextVar("artwork", default=None)
_lock = threading.Lock()
_sites = {}
_next = 0.0


class Paused(ValueError):
    pass


class ThreadPoolExecutor(Executor):
    def submit(self, fn, /, *args, **kwargs):
        return super().submit(copy_context().run, fn, *args, **kwargs)


@contextmanager
def scope(cancel=None):
    token = _active.set((cancel, {}, {}))
    try:
        yield _active.get()[1]
    finally:
        _active.reset(token)


def guarded(fn):
    @wraps(fn)
    def call(*a, **kw):
        if _active.get() is not None:
            return fn(*a, **kw)
        with scope():
            return fn(*a, **kw)

    return call


def memo(key, load):
    if not batch():
        return load()
    cache = _active.get()[2]
    if key not in cache:
        cache[key] = load()
    return cache[key]


def batch():
    return bool(_active.get() and _active.get()[0] is not None)


def retry_seconds(value):
    try:
        if value and value.strip().isdecimal():
            return int(value.strip())
        if value:
            return max(0, math.ceil(parsedate_to_datetime(value).timestamp() - time.time()))
    except ValueError, OverflowError, TypeError, OSError:
        pass
    return 0


class Site:
    def __init__(self, host):
        self.host = host
        self.lock = threading.Lock()
        self.next = 0.0
        self.until = 0.0
        self.errors = 0

    def pause(self, seconds):
        self.until = max(self.until, time.monotonic() + seconds)
        self.errors = 0
        self.check()

    def check(self):
        remain = math.ceil(self.until - time.monotonic())
        if remain > 0:
            msg = f"{self.host} 暂停访问，{remain} 秒后可重试"
            _active.get()[1][self.host] = msg
            raise Paused(msg)

    def inspect(self, response, body=None):
        if body is None:
            status = response.status_code
            wait = retry_seconds(response.headers.get("Retry-After", ""))
            if (
                status in (403, 429)
                or response.headers.get("cf-mitigated") == "challenge"
                or (status == 503 and wait)
            ):
                self.pause(max(wait, 900 if status == 403 else 300))
        else:
            if not response.headers.get("Content-Type", "").lower().startswith("image/"):
                sample = body[:16384].lower()
                if any(
                    mark in sample
                    for mark in (
                        b"cf-chl-",
                        b"/cdn-cgi/challenge-platform",
                        b"<title>just a moment",
                        b"<title>captcha",
                        b"your ip address has been temporarily banned",
                        b"excessive pageloads",
                        b"unusual traffic from your computer",
                        b"too many requests",
                        "访问过于频繁".encode(),
                        "安全验证</title>".encode(),
                    )
                ):
                    self.pause(900)
            self.errors = 0


def _site(host):
    host = host.lower().rstrip(".")
    for root in (
        "e-hentai.org",
        "ehgt.org",
        "jikan.moe",
        "mangadex.org",
        "bgm.tv",
        "bangumi.tv",
        "google.com",
        "baidu.com",
        "bing.com",
    ):
        if host == root or host.endswith("." + root):
            host = (
                "EH"
                if root in ("ehgt.org", "e-hentai.org")
                else "bgm.tv" if root == "bangumi.tv" else root
            )
            break
    with _lock:
        if host not in _sites:
            _sites[host] = Site(host)
        return _sites[host]


def paused(host):
    return _site(host).until > time.monotonic()


def _reserve(site, cancel):
    global _next
    while True:
        if cancel is not None and cancel.is_set():
            raise Paused("搜索已停止")
        site.check()
        with _lock:
            now = time.monotonic()
            wait = max(_next, site.next) - now
            if wait <= 0:
                site.next = now + (5 if site.host == "EH" else 2.5)
                _next = now + 0.25
                return
        if cancel is not None:
            cancel.wait(wait)
        else:
            time.sleep(wait)


@contextmanager
def request(host):
    state = _active.get()
    if state is None:
        yield None
        return
    cancel = state[0]
    site = _site(host)
    while not site.lock.acquire(timeout=0.1):
        if cancel is not None and cancel.is_set():
            raise Paused("搜索已停止")
    try:
        _reserve(site, cancel)
        try:
            yield site
        except requests.RequestException as exc:
            if exc.response is None or exc.response.status_code >= 500:
                site.errors += 1
                if site.errors >= 3:
                    site.pause(300)
            raise
    finally:
        site.lock.release()
