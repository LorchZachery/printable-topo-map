"""HTTP fetching with an on-disk cache. Raises NetworkError when a download fails."""
import http.client
import os
import shutil
import time
import urllib.error
import urllib.request

USER_AGENT = "printable-topo-map/1.0 (+https://github.com/LorchZachery/printable-topo-map)"


class NetworkError(RuntimeError):
    pass


class NotFound(NetworkError):
    pass


class CorruptDataError(RuntimeError):
    """A downloaded or cached file could not be decoded even after a fresh download."""


def default_cache_dir():
    env = os.environ.get("PRINTABLE_TOPO_CACHE")
    if env:
        return env
    base = os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache")
    return os.path.join(base, "printable-topo-map")


def http_get(url, timeout=30, retries=2):
    """Download bytes. Separated so tests can replace it."""
    last = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT,
                                                       "Accept-Encoding": "identity"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                data = r.read()
                expected = r.headers.get("Content-Length")
                if expected is not None and expected.isdigit() and int(expected) != len(data):
                    raise http.client.IncompleteRead(data, int(expected) - len(data))
                return data
        except urllib.error.HTTPError as e:
            if e.code == 404:
                raise NotFound("404 Not Found: %s" % url)
            last = e
            if e.code < 500 and e.code != 429:
                break
        except (urllib.error.URLError, OSError, http.client.HTTPException, ValueError) as e:
            last = e  # includes truncated bodies (IncompleteRead) and malformed responses
        if attempt < retries:
            time.sleep(1.0 + attempt)
    raise NetworkError("could not download %s (%s)" % (url, last))


class CachedFetcher:
    """fetch(url, cache_relpath) -> bytes, reading the cache first."""

    def __init__(self, cache_dir=None, getter=None, offline=False):
        self.cache_dir = cache_dir or default_cache_dir()
        self.getter = getter or http_get
        self.offline = offline
        self.downloaded = 0
        self.from_cache = 0

    def path(self, rel):
        return os.path.join(self.cache_dir, rel)

    def discard(self, rel):
        try:
            os.remove(self.path(rel))
        except OSError:
            pass

    def fetch(self, url, rel, max_age=None, refresh=False):
        """Return bytes for url, from the cache unless refresh=True (then always download)."""
        p = self.path(rel)
        if refresh and self.offline:
            raise NetworkError("offline mode and the cached copy of %s is unusable" % url)
        if not refresh and os.path.isfile(p) and (max_age is None or time.time() - os.path.getmtime(p) < max_age
                                  or self.offline):
            with open(p, "rb") as f:
                self.from_cache += 1
                return f.read()
        if self.offline:
            raise NetworkError("offline mode and not in cache: %s" % url)
        try:
            data = self.getter(url)
        except NetworkError:
            if os.path.isfile(p) and not refresh:  # stale cache beats nothing
                with open(p, "rb") as f:
                    return f.read()
            raise
        self.downloaded += 1
        try:
            os.makedirs(os.path.dirname(p), exist_ok=True)
            tmp = p + ".part%d" % os.getpid()
            with open(tmp, "wb") as f:
                f.write(data)
            os.replace(tmp, p)
        except OSError:
            pass  # a read-only cache is not fatal
        return data


def cache_size(cache_dir):
    """(files, bytes) in the cache directory."""
    files = total = 0
    for root, _, names in os.walk(cache_dir):
        for n in names:
            try:
                total += os.path.getsize(os.path.join(root, n))
                files += 1
            except OSError:
                pass
    return files, total


def clear_cache(cache_dir):
    """Delete the tile cache. Only removes the folders this tool creates."""
    files = total = 0
    for sub in ("terrarium", "openfreemap", "attribution"):
        f, t = cache_size(os.path.join(cache_dir, sub))
        files, total = files + f, total + t
        shutil.rmtree(os.path.join(cache_dir, sub), ignore_errors=True)
    try:
        os.rmdir(cache_dir)
    except OSError:
        pass
    return files, total
